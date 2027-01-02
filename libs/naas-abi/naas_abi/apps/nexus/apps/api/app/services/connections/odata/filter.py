"""``$filter``: the text of an OData expression as a tree (``port.Expression``).

What Excel and Power BI send when a step of theirs filters rows: comparisons of columns
and values, ``and``, ``or``, ``not``, and the text and date functions below. Anything else is
``NotSupported``, and a comparison of two types that do not compare ``BadQuery``: a filter
is applied whole or refused, never in part.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime

from naas_abi.apps.nexus.apps.api.app.services.connections.port import (
    BadQuery,
    Call,
    Compare,
    Expression,
    Field,
    Literal_,
    Logic,
    Not,
    NotSupported,
    Table,
)

MAX_LENGTH = 8_000
MAX_DEPTH = 100
MAX_TERMS = 300
COMPARISONS = ("eq", "ne", "gt", "ge", "lt", "le")
# name -> (what each argument is, what it answers)
FUNCTIONS: dict[str, tuple[tuple[str, ...], str]] = {
    "contains": (("string", "string"), "boolean"),
    "startswith": (("string", "string"), "boolean"),
    "endswith": (("string", "string"), "boolean"),
    "tolower": (("string",), "string"),
    "toupper": (("string",), "string"),
    "trim": (("string",), "string"),
    "length": (("string",), "number"),
    "year": (("day",), "number"),
    "month": (("day",), "number"),
    "day": (("day",), "number"),
    "hour": (("timestamp",), "number"),
    "minute": (("timestamp",), "number"),
    "second": (("timestamp",), "number"),
}
_KINDS = {
    "string": "string",
    "integer": "number",
    "bigint": "number",
    "double": "number",
    "boolean": "boolean",
    "date": "date",
    "timestamp": "timestamp",
}
_TOKEN = re.compile(
    r"""\s*(?:
    (?P<string>'(?:[^']|'')*')
  | (?P<timestamp>\d{4}-\d\d-\d\dT\d\d:\d\d(?::\d\d(?:\.\d{1,12})?)?(?:Z|[+-]\d\d:\d\d))
  | (?P<date>\d{4}-\d\d-\d\d)(?![\dT])
  | (?P<number>[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)(?![\w.-])
  | (?P<name>[A-Za-z_]\w*)
  | (?P<mark>[(),])
)""",
    re.VERBOSE | re.ASCII,
)


def parse_filter(text: str, table: Table) -> Expression:
    if len(text) > MAX_LENGTH:
        raise BadQuery("$filter is too long")
    if "\x00" in text:
        raise BadQuery("$filter holds a character that is not text")
    parser = _Parser(_tokens(text), table)
    found = parser.any_of()
    if parser.peek() is not None:
        raise NotSupported(f"$filter: {parser.peek()[1]!r} is not supported here")
    _require(found, "boolean", "$filter")
    return found


def _tokens(text: str) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    position, end = 0, len(text.rstrip())
    while position < end:
        match = _TOKEN.match(text, position)
        if match is None:
            raise NotSupported(
                f"$filter: {text[position : position + 20].strip()!r} is not supported"
            )
        kind = str(match.lastgroup)
        found.append((kind, match.group(kind)))
        position = match.end()
    return found


def kind_of(node: Expression) -> str:
    """What an expression answers: null, boolean, number, string, date or timestamp."""
    if isinstance(node, Field):
        return _KINDS[node.column.type]
    if isinstance(node, Literal_):
        return node.kind
    if isinstance(node, Call):
        return FUNCTIONS[node.name][1]
    return "boolean"


def _require(node: Expression, kind: str, where: str) -> None:
    found = kind_of(node)
    if found == kind or (kind == "day" and found in ("date", "timestamp")):
        return
    raise BadQuery(f"{where} takes a {kind}, not a {found}")


class _Parser:
    """Recursive descent, in OData's precedence: not, comparisons, and, or."""

    def __init__(self, tokens: list[tuple[str, str]], table: Table) -> None:
        self._tokens = tokens
        self._table = table
        self._at = 0
        self._depth = 0
        self._terms = 0

    def peek(self) -> tuple[str, str] | None:
        return self._tokens[self._at] if self._at < len(self._tokens) else None

    def _next(self) -> tuple[str, str]:
        token = self.peek()
        if token is None:
            raise BadQuery("$filter ends too soon")
        self._at += 1
        return token

    def _took(self, kind: str, *texts: str) -> str | None:
        token = self.peek()
        if token is not None and token[0] == kind and token[1] in texts:
            self._at += 1
            return token[1]
        return None

    def _expect(self, mark: str) -> None:
        if self._took("mark", mark) is None:
            raise BadQuery(f"$filter: {mark!r} is missing")

    @contextmanager
    def _nested(self) -> Iterator[None]:
        self._depth += 1
        if self._depth > MAX_DEPTH:
            raise BadQuery("$filter is nested too deep")
        yield
        self._depth -= 1

    def any_of(self) -> Expression:
        with self._nested():
            left = self._all_of()
            while self._took("name", "or"):
                left = self._logic("or", left, self._all_of())
        return left

    def _all_of(self) -> Expression:
        left = self._comparison()
        while self._took("name", "and"):
            left = self._logic("and", left, self._comparison())
        return left

    def _logic(self, op, left: Expression, right: Expression) -> Expression:
        self._terms += 1
        if self._terms >= MAX_TERMS:
            raise BadQuery(f"$filter has more than {MAX_TERMS} conditions")
        _require(left, "boolean", op)
        _require(right, "boolean", op)
        return Logic(op, left, right)

    def _comparison(self) -> Expression:
        left = self._value()
        op = self._took("name", *COMPARISONS)
        if op is None:
            return left
        right = self._value()
        kinds = {kind_of(left), kind_of(right)} - {"null"}
        if len(kinds) > 1:
            raise BadQuery(f"$filter: a {kind_of(left)} does not compare with a {kind_of(right)}")
        return Compare(op, left, right)  # type: ignore[arg-type]

    def _value(self) -> Expression:
        if self._took("mark", "("):
            inner = self.any_of()
            self._expect(")")
            return inner
        kind, text = self._next()
        if kind == "name":
            return self._named(text)
        if kind == "mark":
            raise BadQuery(f"$filter: {text!r} is out of place")
        return _literal(kind, text)

    def _named(self, name: str) -> Expression:
        following = self.peek()
        if name == "not":
            with self._nested():
                inner = self._value()
            _require(inner, "boolean", "not")
            return Not(inner)
        if following == ("mark", "("):
            return self._call(name)
        if name in ("true", "false"):
            return Literal_("boolean", name == "true")
        if name == "null":
            return Literal_("null", None)
        column = self._table.column(name)
        if column is None:
            raise BadQuery(f"There is no column {name!r}")
        if column.type == "json":
            raise NotSupported(f"The column {name!r} holds nested values: it cannot be filtered")
        return Field(column)

    def _call(self, name: str) -> Expression:
        if name not in FUNCTIONS:
            raise NotSupported(f"The function {name!r} is not supported")
        self._expect("(")
        wanted, _ = FUNCTIONS[name]
        args = [self.any_of()]
        while self._took("mark", ","):
            args.append(self.any_of())
        self._expect(")")
        if len(args) != len(wanted):
            raise BadQuery(f"{name} takes {len(wanted)} value(s)")
        for arg, kind in zip(args, wanted, strict=True):
            _require(arg, kind, name)
        return Call(name, tuple(args))


def _literal(kind: str, text: str) -> Literal_:
    try:
        if kind == "string":
            return Literal_("string", text[1:-1].replace("''", "'"))
        if kind == "date":
            return Literal_("date", date.fromisoformat(text))
        if kind == "timestamp":
            # At most microseconds, as a table keeps them.
            text = re.sub(r"(\.\d{6})\d+", r"\1", text).replace("Z", "+00:00")
            text = re.sub(r"\.(\d{1,5})(?=[+-])", lambda m: "." + m[1].ljust(6, "0"), text)
            return Literal_("timestamp", datetime.fromisoformat(text).astimezone(UTC))
    except (ValueError, OverflowError) as exc:
        raise BadQuery(f"$filter: {text!r} is no {kind}") from exc
    return Literal_("number", text)

"""The query options of a read: ``$select``, ``$filter``, ``$orderby``, ``$top``, ``$skip``,
``$count``, and the ``$skiptoken`` of the feed's own next page.

An option this feed does not know is ``NotSupported``, never ignored: a reader that asked
for less and was given everything would show a wrong result and not know it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from urllib.parse import quote, urlencode

from naas_abi.apps.nexus.apps.api.app.services.connections.odata.filter import parse_filter
from naas_abi.apps.nexus.apps.api.app.services.connections.port import (
    ROW,
    BadQuery,
    Expression,
    NotSupported,
    Page,
    Table,
    VersionGone,
)

_KNOWN = ("select", "filter", "orderby", "top", "skip", "count", "format", "skiptoken")
_OTHERS = ("expand", "search", "apply", "compute", "levels", "index", "schemaversion", "deltatoken")
_TOKEN = re.compile(
    r"(?P<version>\d{1,18})\.(?P<shape>[0-9a-f]{12})\.(?P<way>[ap])(?P<at>\d{1,18})\.(?P<left>\d{1,18}|-)",
    re.ASCII,
)


@dataclass(frozen=True)
class Query:
    columns: tuple[str, ...]
    # The raw options a next page repeats.
    repeated: tuple[tuple[str, str], ...] = ()
    selected: bool = False
    where: Expression | None = None
    order: tuple[tuple[str, bool], ...] = ()
    skip: int = 0
    # Rows still wanted; None for all.
    top: int | None = None
    count: bool = False
    # Where a next page starts, from its token: the version, then the last row read
    # (``after``) or, in an asked order, the position (in ``skip``).
    version: int | None = None
    after: int | None = None

    def page(self, version: int, size: int) -> Page:
        """The page, one row longer than it shows: that row says there is a next one."""
        return Page(
            version=version,
            columns=self.columns,
            limit=self.shown(size) + 1,
            where=self.where,
            order=self.order,
            after=self.after,
            skip=self.skip,
        )

    def shown(self, size: int) -> int:
        return size if self.top is None else min(size, self.top)

    def next(self, table: Table, version: int, shown: int, last_row: int) -> str | None:
        """The query string of the page after ``shown`` rows; None when ``$top`` is reached."""
        left = None if self.top is None else self.top - shown
        if left == 0:
            return None
        at = f"p{self.skip + shown}" if self.order else f"a{last_row}"
        token = f"{version}.{table.shape}.{at}.{'-' if left is None else left}"
        return urlencode([*self.repeated, ("$skiptoken", token)], quote_via=quote, safe="$,'()")


def parse_query(given: Iterable[tuple[str, str]], table: Table) -> Query:
    options = _named(given)
    if "format" in options:
        _check_format(options["format"])
    selected = options.get("select", "*").strip() != "*"
    names = (*(c.name for c in table.columns), ROW)
    if selected:
        names = tuple(dict.fromkeys(name.strip() for name in options["select"].split(",")))
        for name in names:
            _column(name, table)
    count = options.get("count", "false")
    if count not in ("true", "false"):
        raise BadQuery("$count is true or false")
    query = Query(
        columns=names,
        selected=selected,
        where=parse_filter(options["filter"], table) if "filter" in options else None,
        order=_order(options["orderby"], table) if "orderby" in options else (),
        repeated=tuple(
            (f"${name}", options[name])
            for name in ("select", "filter", "orderby")
            if name in options
        ),
        skip=_number("skip", options.get("skip", "0")),
        top=_number("top", options["top"]) if "top" in options else None,
        count=count == "true",
    )
    if "skiptoken" not in options:
        return query
    if options.keys() & {"top", "skip", "count"}:
        raise BadQuery("$skiptoken already holds $top and $skip")
    return _from_token(query, options["skiptoken"], table)


def _named(given: Iterable[tuple[str, str]]) -> dict[str, str]:
    options: dict[str, str] = {}
    for key, value in given:
        name = key.removeprefix("$")
        if key.startswith("$") and name not in _KNOWN:
            raise NotSupported(f"The option {key} is not supported")
        if key.startswith("@"):
            raise NotSupported("Parameter aliases are not supported")
        if not key.startswith("$"):
            if name.lower() in (*_KNOWN, *_OTHERS):
                raise BadQuery(f"Write ${name.lower()}, not {key}")
            continue  # an option of the caller's own, as the standard allows
        if name in options:
            raise BadQuery(f"{key} is given twice")
        options[name] = value
    return options


def _check_format(value: str) -> None:
    if value.split(";")[0].strip().lower() not in ("json", "application/json"):
        raise NotSupported("This feed answers in JSON only")


def _number(name: str, text: str) -> int:
    if not re.fullmatch(r"\d{1,18}", text, re.ASCII):
        raise BadQuery(f"${name} is a whole number, 0 or more")
    return int(text)


def _column(name: str, table: Table):
    column = table.column(name)
    if column is None:
        if "/" in name or "(" in name or "*" in name:
            raise NotSupported(f"{name!r} is not supported: name columns")
        raise BadQuery(f"There is no column {name!r}")
    return column


def _order(text: str, table: Table) -> tuple[tuple[str, bool], ...]:
    order = []
    for part in text.split(","):
        name, _, way = part.strip().partition(" ")
        way = way.strip()
        if way not in ("", "asc", "desc"):
            raise NotSupported("$orderby takes columns, each asc or desc")
        if _column(name, table).type == "json":
            raise NotSupported(f"The column {name!r} holds nested values: it cannot be sorted")
        order.append((name, way == "desc"))
    return tuple(order)


def _from_token(query: Query, token: str, table: Table) -> Query:
    match = _TOKEN.fullmatch(token)
    if match is None or (match["way"] == "p") != bool(query.order):
        raise BadQuery("This $skiptoken is not one of this feed")
    if match["shape"] != table.shape:
        # Made again with other columns: the rows of before no longer fit what was announced.
        raise VersionGone()
    at = int(match["at"])
    return replace(
        query,
        version=int(match["version"]),
        after=None if query.order else at,
        skip=at if query.order else 0,
        top=None if match["left"] == "-" else int(match["left"]),
    )

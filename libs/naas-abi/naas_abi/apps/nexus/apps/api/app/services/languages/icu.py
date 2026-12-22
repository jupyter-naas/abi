"""What a translation keeps of its English message (#2193): the rules of the web app's catalog
parity (``apps/web/src/i18n/compare.ts``), for the API to refuse a text that would break a page.

A message is ICU MessageFormat: variables (``{name}``, ``{count, number}``), plurals, selects
and tags (``<b>…</b>``). A translation keeps each variable with its type, each tag, the options
of each select, and of each plural ``other``, the ``=n`` ones and the forms its language has
(French adds ``many``, Japanese has only ``other``).

``signature`` reads a message as the web app's parser does (``@formatjs/icu-messageformat-parser``:
its apostrophe quotes, its tags). Both sides are held together by one list of cases,
``apps/web/src/i18n/compare-cases.json``, which the tests of each run. Pure: no I/O.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from babel import Locale
from babel.core import UnknownLocaleError

# A name: what stands before a space, punctuation or a symbol (Unicode's Pattern_Syntax).
_NAME = re.compile(
    r"[^\s!-/:-@\[-^`{-~\u00a1-\u00a7\u00a9\u00ab\u00ac\u00ae\u00b0\u00b1\u00b6\u00bb\u00bf"
    r"\u00d7\u00f7\u2010-\u203e\u2041-\u2053\u2055-\u205e\u2190-\u245f\u2500-\u2775"
    r"\u2794-\u2bff\u2e00-\u2e7f\u3001-\u3003\u3008-\u3020\u3030]*"
)
_OFFSET = re.compile(r"offset:\s*[+-]?\d+\s*")
_TAG_NAME = re.compile(r"[A-Za-z][-.\w\u00b7]*")
_EXACT = re.compile(r"=[+-]?\d+")
_SIMPLE_TYPES = ("number", "date", "time")
_PLURAL_TYPES = ("plural", "selectordinal")


class MessageSyntaxError(ValueError):
    """A text that is not a valid ICU message."""


@dataclass(frozen=True)
class Problem:
    """One thing a translation lost, added or changed. ``code`` and ``name`` are the web
    app's (``MessageProblem``)."""

    code: str
    name: str = ""
    expected: tuple[str, ...] = ()

    def __str__(self) -> str:
        expected = ", ".join(self.expected)
        return {
            "syntax": f"is not a valid message ({self.name})",
            "variable-missing": f"must keep the variable {{{self.name}}}",
            "variable-extra": f"has a variable the English does not: {{{self.name}}}",
            "variable-type": f"must keep {{{self.name}}} as a {expected}",
            "tag-missing": f"must keep the tag <{self.name}>",
            "tag-extra": f"has a tag the English does not: <{self.name}>",
            "options": f"must have, for {{{self.name}}}, the forms {expected}",
        }[self.code]


class _Signature:
    def __init__(self) -> None:
        self.variables: dict[str, set[str]] = {}
        self.tags: set[str] = set()
        # (select | plural, variable) -> its options.
        self.options: dict[tuple[str, str], set[str]] = {}


class _Parser:
    def __init__(self, text: str) -> None:
        self.text = text
        self.at = 0
        self.found = _Signature()

    def _peek(self, offset: int = 0) -> str:
        index = self.at + offset
        return self.text[index] if index < len(self.text) else ""

    def _space(self) -> None:
        while self._peek().isspace():
            self.at += 1

    def _take(self, token: str) -> bool:
        if self.text.startswith(token, self.at):
            self.at += len(token)
            return True
        return False

    def _name(self) -> str:
        match = _NAME.match(self.text, self.at)
        name = match.group() if match else ""
        self.at += len(name)
        return name

    def message(self, depth: int, plural: bool, in_tag: bool) -> None:
        """A message, or the part of one inside an option's braces or a tag."""
        while char := self._peek():
            if char == "{":
                self._argument(depth, in_tag)
            elif char == "}" and depth > 0:
                return
            elif char == "<" and self._peek(1) == "/":
                if in_tag:
                    return
                raise MessageSyntaxError("a closing tag was never opened")
            elif char == "<" and self._peek(1).isascii() and self._peek(1).isalpha():
                self._tag(depth, plural)
            elif char == "'":
                self._quote(plural)
            else:
                self.at += 1

    def _quote(self, plural: bool) -> None:
        """An apostrophe is text, unless it stands right before a character ICU reads:
        then what follows is plain text up to the next one."""
        following = self._peek(1)
        if following == "'":
            self.at += 2
            return
        self.at += 1
        if not following or following not in ("{<>}#" if plural else "{<>}"):
            return
        while char := self._peek():
            if char != "'":
                self.at += 1
            elif self._peek(1) == "'":
                self.at += 2
            else:
                self.at += 1
                return

    def _tag(self, depth: int, plural: bool) -> None:
        self.at += 1
        name = self._tag_name()
        self._space()
        if self._take("/>"):
            return  # Read as text, as the web app's parser does.
        if not self._take(">"):
            raise MessageSyntaxError(f"the tag <{name}> is not closed")
        self.found.tags.add(name)
        self.message(depth + 1, plural, True)
        if not self._take("</") or self._tag_name() != name:
            raise MessageSyntaxError(f"the tag <{name}> is not closed")
        self._space()
        if not self._take(">"):
            raise MessageSyntaxError(f"the tag <{name}> is not closed")

    def _tag_name(self) -> str:
        match = _TAG_NAME.match(self.text, self.at)
        name = match.group() if match else ""
        self.at += len(name)
        return name

    def _argument(self, depth: int, in_tag: bool) -> None:
        self.at += 1
        self._space()
        name = self._name()
        if not name:
            raise MessageSyntaxError("a { has no variable name")
        self._space()
        if self._take("}"):
            self._variable(name, "argument")
            return
        if not self._take(","):
            raise MessageSyntaxError(f"{{{name}}} is not closed")
        self._space()
        kind = self._name()
        self._space()
        if kind in _SIMPLE_TYPES:
            self._variable(name, kind)
            if self._take(","):
                self._style(name)
        elif kind == "select" or kind in _PLURAL_TYPES:
            self._options(name, kind, depth, in_tag)
        else:
            raise MessageSyntaxError(f"{{{name}}} has an unknown type")
        if not self._take("}"):
            raise MessageSyntaxError(f"{{{name}}} is not closed")

    def _variable(self, name: str, kind: str) -> None:
        self.found.variables.setdefault(name, set()).add(kind)

    def _style(self, name: str) -> None:
        start, nested = self.at, 0
        while char := self._peek():
            if char == "'":
                closing = self.text.find("'", self.at + 1)
                if closing < 0:
                    raise MessageSyntaxError(f"{{{name}}} is not closed")
                self.at = closing
            elif char == "{":
                nested += 1
            elif char == "}":
                if nested == 0:
                    break
                nested -= 1
            self.at += 1
        if not self.text[start : self.at].strip():
            raise MessageSyntaxError(f"{{{name}}} has an empty format")

    def _options(self, name: str, kind: str, depth: int, in_tag: bool) -> None:
        plural = kind in _PLURAL_TYPES
        family = "plural" if plural else "select"
        self._variable(name, family)
        if not self._take(","):
            raise MessageSyntaxError(f"{{{name}}} has no options")
        self._space()
        options: list[str] = []
        if plural and (offset := _OFFSET.match(self.text, self.at)):
            self.at = offset.end()
        while True:
            option = self._name()
            if not option and plural and (exact := _EXACT.match(self.text, self.at)):
                option = exact.group()
                self.at = exact.end()
            if not option:
                break
            if option in options:
                raise MessageSyntaxError(f"{{{name}}} has the option {option} twice")
            self._space()
            if not self._take("{"):
                raise MessageSyntaxError(f"the option {option} of {{{name}}} has no text")
            self.message(depth + 1, plural, in_tag)
            if not self._take("}"):
                raise MessageSyntaxError(f"the option {option} of {{{name}}} is not closed")
            options.append(option)
            self._space()
        if "other" not in options:
            raise MessageSyntaxError(f"{{{name}}} has no option other")
        self.found.options.setdefault((family, name), set()).update(options)


def _signature(text: str) -> _Signature:
    parser = _Parser(text)
    parser.message(0, False, False)
    return parser.found


def _plural_forms(language: str) -> set[str]:
    try:
        return {*Locale.parse(language, sep="-").plural_form.tags, "other"}
    except (UnknownLocaleError, ValueError):
        return {"one", "other"}


def _changed(kind: str, before: set[str], after: set[str]) -> list[Problem]:
    return [
        *(Problem(f"{kind}-missing", name) for name in sorted(before - after)),
        *(Problem(f"{kind}-extra", name) for name in sorted(after - before)),
    ]


def compare_messages(source: str, translation: str, language: str) -> list[Problem]:
    """What ``translation``, in ``language``, does not keep of ``source``; empty when it fits.
    ``source`` is a valid message."""
    try:
        after = _signature(translation)
    except MessageSyntaxError as exc:
        return [Problem("syntax", str(exc))]
    before = _signature(source)
    problems = _changed("variable", set(before.variables), set(after.variables))
    for name in sorted(set(before.variables) & set(after.variables)):
        if before.variables[name] != after.variables[name]:
            problems.append(Problem("variable-type", name, tuple(sorted(before.variables[name]))))
    problems += _changed("tag", before.tags, after.tags)
    forms = _plural_forms(language)
    # A variable that is lost, added or of another type is named above, once.
    for key in sorted(set(before.options) & set(after.options)):
        family, name = key
        want, got = before.options[key], after.options[key]
        if family == "select":
            fits, expected = want == got, want
        else:
            expected = {o for o in want if o.startswith("=") or o in forms}
            fits = expected - {"many"} <= got and all(o.startswith("=") or o in forms for o in got)
        if not fits:
            problems.append(Problem("options", name, tuple(sorted(expected))))
    return problems

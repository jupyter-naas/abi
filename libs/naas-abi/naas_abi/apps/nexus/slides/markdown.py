"""The Markdown a slot accepts: bold, italic, links and, in a text slot, bullets.

Inline slots (title, subtitle, lead, figure, caption, each bullet) take one line:
``**bold**``, ``*italic*`` or ``_italic_``, ``[text](https://…)``. A text slot takes
paragraphs separated by a blank line and bullets (``- `` or ``* `` at the start of a
line), each line inline Markdown. Nothing else: no headings, quotes, numbered or
nested lists, code, tables, rules, images or HTML. Links go to ``http``, ``https`` or
``mailto`` only.

Capacities count the characters a reader sees: ``plain_text`` drops the markup and
the link targets.
"""

from __future__ import annotations

import html
import re

_LINK = re.compile(r"\[([^\]]*)\]\(([^)\s]*)\)")
_LINK_SCHEMES = ("https://", "http://", "mailto:")
_HTML = re.compile(r"<[A-Za-z/!?]")
_BULLET = re.compile(r"^[-*] +")
_FORBIDDEN_LINES = (
    (re.compile(r"^#{1,6}(\s|$)"), "headings are not allowed"),
    (re.compile(r"^>"), "quotes are not allowed"),
    (re.compile(r"^\d+[.)]\s"), "numbered lists are not allowed, use bullets"),
    (re.compile(r"^\|"), "tables are not allowed"),
    (re.compile(r"^([-*_])( *\1){2,} *$"), "horizontal rules are not allowed"),
    (re.compile(r"^\s+\S"), "indented lines and nested lists are not allowed"),
)
_ESCAPE = re.compile(r"\\([\\`*_{}\[\]()#+\-.!>|~])")
_STRONG = re.compile(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1")
_EMPHASIS_STAR = re.compile(r"\*(?=\S)(.+?)(?<=\S)\*")
_SET_ASIDE = 0xF0000  # Supplementary Private Use Area-A, above any escapable character
_EMPHASIS_UNDERSCORE = re.compile(r"(?<!\w)_(?=\S)(.+?)(?<=\S)_(?!\w)")


class MarkdownError(ValueError):
    """The value uses Markdown outside the slides subset."""


def check_inline(text: str) -> None:
    if "\n" in text or "\r" in text:
        raise MarkdownError("line breaks are not allowed in this slot")
    if _BULLET.match(text):
        raise MarkdownError("bullets are not allowed in this slot")
    _check_line(text)


def check_block(text: str) -> None:
    for line in text.replace("\r\n", "\n").split("\n"):
        if line.strip():
            _check_line(line, spans=False)  # "- - -" is a rule, not a bullet
            _check_line(_BULLET.sub("", line, count=1))


def _check_line(line: str, *, spans: bool = True) -> None:
    for pattern, reason in _FORBIDDEN_LINES:
        if pattern.match(line):
            raise MarkdownError(reason)
    if spans:
        _check_spans(line)


def _check_spans(text: str) -> None:
    unescaped = _ESCAPE.sub("", text)
    if "`" in unescaped:
        raise MarkdownError("code is not allowed")
    if "![" in unescaped:
        raise MarkdownError("images go in an image slot, not in text")
    if "~~" in unescaped:
        raise MarkdownError("strikethrough is not allowed")
    if _HTML.search(unescaped):
        raise MarkdownError("HTML is not allowed")
    for match in _LINK.finditer(unescaped):
        if not match.group(2).startswith(_LINK_SCHEMES):
            raise MarkdownError(
                f"link target {match.group(2)!r} is not an http, https or mailto address"
            )


def plain_text(text: str) -> str:
    """What a reader sees: no markup, no link targets, one line per paragraph or
    bullet, inner spaces collapsed."""
    lines = []
    for line in text.replace("\r\n", "\n").split("\n"):
        line = _BULLET.sub("", line.strip(), count=1)
        if line:
            lines.append(_inline_plain(line))
    return "\n".join(lines)


def _inline_plain(text: str) -> str:
    # An escaped character is set aside, in a private use area, while the markup goes.
    text = _ESCAPE.sub(lambda match: chr(_SET_ASIDE + ord(match.group(1))), text)
    text = _LINK.sub(r"\1", text)
    text = _STRONG.sub(r"\2", text)
    text = _EMPHASIS_STAR.sub(r"\1", text)
    text = _EMPHASIS_UNDERSCORE.sub(r"\1", text)
    text = "".join(
        chr(ord(c) - _SET_ASIDE) if ord(c) >= _SET_ASIDE else c for c in text
    )
    return " ".join(text.split())


def inline_html(text: str) -> str:
    """One line of the subset as HTML: ``<strong>``, ``<em>``, ``<a>``, the rest
    escaped. A link to anything but http, https or mailto stays its text."""
    text = _ESCAPE.sub(lambda match: chr(_SET_ASIDE + ord(match.group(1))), text)
    text = html.escape(" ".join(text.split()), quote=True)

    def link(match: re.Match[str]) -> str:
        label, target = match.group(1), match.group(2)
        if not target.startswith(_LINK_SCHEMES):
            return label
        return f'<a href="{target}">{label}</a>'

    text = _LINK.sub(link, text)
    text = _STRONG.sub(r"<strong>\2</strong>", text)
    text = _EMPHASIS_STAR.sub(r"<em>\1</em>", text)
    text = _EMPHASIS_UNDERSCORE.sub(r"<em>\1</em>", text)
    return "".join(
        html.escape(chr(ord(c) - _SET_ASIDE)) if ord(c) >= _SET_ASIDE else c
        for c in text
    )


def block_html(text: str) -> str:
    """Paragraphs and bullets as ``<p>`` and ``<ul><li>``: a blank line ends a
    paragraph, the lines of one paragraph join with a space, consecutive bullets
    make one list."""
    parts: list[str] = []
    paragraph: list[str] = []
    bullets: list[str] = []

    def flush() -> None:
        if paragraph:
            parts.append(f"<p>{inline_html(' '.join(paragraph))}</p>")
            paragraph.clear()
        if bullets:
            items = "".join(f"<li>{inline_html(item)}</li>" for item in bullets)
            parts.append(f"<ul>{items}</ul>")
            bullets.clear()

    for raw in text.replace("\r\n", "\n").split("\n"):
        line = raw.strip()
        if not line:
            flush()
        elif _BULLET.match(line):
            if paragraph:
                flush()
            bullets.append(_BULLET.sub("", line, count=1))
        else:
            if bullets:
                flush()
            paragraph.append(line)
    flush()
    return "".join(parts)

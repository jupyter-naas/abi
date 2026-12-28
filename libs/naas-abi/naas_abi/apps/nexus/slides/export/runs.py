"""The Markdown subset of a slot as DrawingML paragraphs and runs.

The render turns a value into HTML with ``markdown.inline_html`` and
``markdown.block_html``; this reads that same HTML back, so the PPTX holds exactly what
the HTML shows: ``<strong>`` is a bold run, ``<em>`` an italic one, ``<a href>`` a run
with a hyperlink (PowerPoint draws it in the theme's ``hlink`` colour), a ``<p>`` a
paragraph and each ``<li>`` a bulleted one. A run names no font and no colour: it
inherits them from its placeholder (``master.py``).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from html import escape
from html.parser import HTMLParser

from naas_abi.apps.nexus.slides.markdown import block_html, inline_html


@dataclass(frozen=True)
class Run:
    text: str
    bold: bool = False
    italic: bool = False
    href: str | None = None


@dataclass(frozen=True)
class Paragraph:
    runs: tuple[Run, ...]
    # 0: a paragraph; 1: a bullet of a text slot.
    level: int = 0
    # Where it starts: the first of its slot, after a paragraph or list, or after a
    # bullet of the same list (the CSS margins between them).
    after: str = "start"


class _Inline(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.runs: list[Run] = []
        self._bold = 0
        self._italic = 0
        self._href: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "strong":
            self._bold += 1
        elif tag == "em":
            self._italic += 1
        elif tag == "a":
            self._href.append(dict(attrs).get("href") or "")

    def handle_endtag(self, tag: str) -> None:
        if tag == "strong":
            self._bold -= 1
        elif tag == "em":
            self._italic -= 1
        elif tag == "a" and self._href:
            self._href.pop()

    def handle_data(self, data: str) -> None:
        if not data:
            return
        href = self._href[-1] if self._href else None
        run = Run(data, self._bold > 0, self._italic > 0, href or None)
        last = self.runs[-1] if self.runs else None
        if last and (last.bold, last.italic, last.href) == (
            run.bold,
            run.italic,
            run.href,
        ):
            self.runs[-1] = Run(last.text + data, run.bold, run.italic, run.href)
        else:
            self.runs.append(run)


def _runs(fragment: str) -> tuple[Run, ...]:
    parser = _Inline()
    parser.feed(fragment)
    parser.close()
    return tuple(parser.runs)


def inline_runs(text: str) -> tuple[Run, ...]:
    """One line of the subset as runs."""
    return _runs(inline_html(text))


class _Blocks(HTMLParser):
    """``<p>…</p>`` and ``<ul><li>…</li></ul>`` of ``block_html``, as fragments."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.blocks: list[tuple[str, list[str]]] = []
        self._buffer: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "p":
            self.blocks.append(("p", []))
            self._buffer = []
        elif tag == "ul":
            self.blocks.append(("ul", []))
        elif tag == "li":
            self._buffer = []
        elif self._buffer is not None:
            attributes = "".join(f' {k}="{escape(v or "")}"' for k, v in attrs)
            self._buffer.append(f"<{tag}{attributes}>")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("p", "li") and self._buffer is not None:
            self.blocks[-1][1].append("".join(self._buffer))
            self._buffer = None
        elif self._buffer is not None and tag not in ("ul",):
            self._buffer.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        if self._buffer is not None:
            self._buffer.append(data)

    def handle_entityref(self, name: str) -> None:
        if self._buffer is not None:
            self._buffer.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        if self._buffer is not None:
            self._buffer.append(f"&#{name};")


def block_paragraphs(text: str) -> list[Paragraph]:
    """A text slot: its paragraphs (level 0) and bullets (level 1), each with what
    comes before it."""
    parser = _Blocks()
    parser.feed(block_html(text))
    parser.close()
    out: list[Paragraph] = []
    for kind, fragments in parser.blocks:
        for index, fragment in enumerate(fragments):
            if not out:
                after = "start"
            elif kind == "ul" and index > 0:
                after = "item"
            else:
                after = "block"
            out.append(Paragraph(_runs(fragment), 1 if kind == "ul" else 0, after))
    return out


def list_paragraphs(items: list[str]) -> list[Paragraph]:
    """A list slot: one bulleted paragraph per item (level 0 of a list placeholder)."""
    return [
        Paragraph(inline_runs(str(item)), 0, "start" if i == 0 else "item")
        for i, item in enumerate(items)
    ]


def _before_break(pieces: list[tuple[str, str] | None], index: int) -> bool:
    """Whether only blank pieces stand between ``pieces[index]`` and a break."""
    for piece in pieces[index + 1 :]:
        if piece is None:
            return True
        if piece[1].strip():
            return False
    return False


def line_starts(counts: list[int] | None) -> frozenset[int]:
    """The words (by index in the paragraph) that start a line, the first aside, from
    the number of words on each line the render drew."""
    if not counts or len(counts) < 2:
        return frozenset()
    starts, total = [], 0
    for count in counts[:-1]:
        total += count
        starts.append(total)
    return frozenset(starts)


def runs_xml(
    runs: tuple[Run, ...],
    link: Callable[[str], str],
    *,
    lang: str = "en-US",
    extra_rpr: str = "",
    breaks: frozenset[int] = frozenset(),
) -> str:
    """``<a:r>`` elements; ``link(url)`` gives a hyperlink's relationship id. A word
    whose index is in ``breaks`` starts a new line: a soft break (``<a:br/>``, Shift +
    Enter in PowerPoint) before it, where the render broke the line."""
    # (rPr, text) pieces, None for a break; the spaces before a break are dropped, as
    # a line drawn centred or right-aligned would count them.
    pieces: list[tuple[str, str] | None] = []
    word = -1
    previous_space = True
    for run in runs:
        attrs = f' lang="{escape(lang)}"'
        if run.bold:
            attrs += ' b="1"'
        if run.italic:
            attrs += ' i="1"'
        attrs += ' dirty="0"'
        inner = extra_rpr
        if run.href:
            inner += f'<a:hlinkClick r:id="{link(run.href)}"/>'
        rpr = f"<a:rPr{attrs}>{inner}</a:rPr>" if inner else f"<a:rPr{attrs}/>"
        segment: list[str] = []
        for char in run.text:
            space = char.isspace()
            if not space and previous_space:
                word += 1
                if word in breaks:
                    pieces.append((rpr, "".join(segment)))
                    pieces.append(None)
                    segment = []
            segment.append(char)
            previous_space = space
        pieces.append((rpr, "".join(segment)))
    out = []
    for index, piece in enumerate(pieces):
        if piece is None:
            out.append(f'<a:br><a:rPr lang="{escape(lang)}" dirty="0"/></a:br>')
            continue
        rpr, text = piece
        if _before_break(pieces, index):
            text = text.rstrip()
        if text:
            out.append(f"<a:r>{rpr}<a:t>{escape(text, quote=False)}</a:t></a:r>")
    return "".join(out)


__all__ = [
    "Paragraph",
    "Run",
    "block_paragraphs",
    "inline_runs",
    "line_starts",
    "list_paragraphs",
    "runs_xml",
]

"""The parity gate: is the PPTX the HTML?

    report = check_parity(html, pptx, browser=pool, office=LibreOfficeRenderer())

The HTML render is the reference. The PPTX is rendered by LibreOffice to a PDF (the
office suite a server has), then each slide is compared with the HTML slide Chromium
draws:

- **structure**: python-pptx opens the file, it has as many slides as the HTML, no
  slide uses a shape id twice, every relationship points at a part that is there and
  not empty, LibreOffice converts it;
- **text position** (``text_geometry``): every word of the HTML, paired with the same
  word of the PPTX's PDF (the nearest pairs first), is within ``offset`` px plus
  ``offset_share`` of its size up or down, and within ``offset`` px plus ``drift`` of
  its distance into its line across (LibreOffice rounds the advances of some glyphs);
- **text size**: every paired word is at the HTML's size, within ``size_share``;
- **pixels** (``pixel_difference``): outside the words (both files', 2 px around), no
  tile of an 8 × 6 grid differs by more than ``pixels`` grey levels on average: a
  shape, a fill or a picture that moves, changes colour or goes missing shows here;
- **fonts**: every letter of the PDF is drawn in a face of the theme's stacks, never
  in a fallback.

Blocking in CI on the stress gallery (``tests/parity_test.py``); at export time a
report stored beside the PPTX (``service.py``). Tolerances and why: the ADR
(docs/adr/20261223_nexus_slides_exports.md).
"""

from __future__ import annotations

import io
import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

from naas_abi.apps.nexus.slides.export.office import (
    ConversionFailed,
    OfficeRendererPort,
    Word,
    pdf_fonts,
    pdf_pages,
    pdf_words,
)
from naas_abi.apps.nexus.slides.port import SealedBrowserPort
from naas_abi.apps.nexus.slides.spec import CANVAS_HEIGHT, CANVAS_WIDTH

PIXEL_GRID = (8, 6)
TEXT_MARGIN = 2
SIZE_FLOOR = 0.1
REPORT_VERSION = 1


@dataclass(frozen=True)
class Settings:
    offset: float = 3.0
    offset_share: float = 0.03
    drift: float = 0.01
    size_share: float = 0.01
    pixels: float = 12.0


@dataclass(frozen=True)
class TextGeometry:
    words: int = 0
    paired: int = 0
    moved: int = 0
    resized: int = 0
    offset: float = 0.0
    offset_word: str = ""
    size: float = 0.0
    size_word: str = ""


def _middle(word: Word) -> float:
    return (word.y0 + word.y1) / 2


def _line_starts(words: Sequence[Word]) -> list[float]:
    """Where the line of each word starts: the left edge of the first word of the
    run of words at its height (a gap of two font sizes starts another run)."""
    order = sorted(range(len(words)), key=lambda i: (_middle(words[i]), words[i].x0))
    starts = [0.0] * len(words)
    begin: Word | None = None
    last: Word | None = None
    for i in order:
        word = words[i]
        if (
            last is None
            or begin is None
            or abs(_middle(word) - _middle(last)) > 0.25 * word.size
            or word.x0 - last.x1 > 2 * word.size
            or word.x0 < last.x0
        ):
            begin = word
        starts[i] = begin.x0
        last = word
    return starts


def pair_words(
    html: Sequence[Word], pptx: Sequence[Word]
) -> list[tuple[float, int, int]]:
    """Each HTML word with a PPTX word of the same text, nearest pairs first, each word
    once: (distance, i, j)."""

    def distance(a: Word, b: Word) -> float:
        return max(abs(a.x0 - b.x0), abs(a.x1 - b.x1), abs(_middle(a) - _middle(b)))

    by_text: dict[str, list[int]] = {}
    for j, word in enumerate(pptx):
        by_text.setdefault(word.text, []).append(j)
    candidates = sorted(
        (distance(a, pptx[j]), i, j)
        for i, a in enumerate(html)
        for j in by_text.get(a.text, ())
    )
    used_i: set[int] = set()
    used_j: set[int] = set()
    out = []
    for far, i, j in candidates:
        if i in used_i or j in used_j:
            continue
        used_i.add(i)
        used_j.add(j)
        out.append((far, i, j))
    return out


def text_geometry(
    html: Sequence[Word], pptx: Sequence[Word], settings: Settings
) -> TextGeometry:
    starts = _line_starts(html)
    paired = pair_words(html, pptx)
    moved = resized = 0
    largest = worst = size = 0.0
    worst_word = size_word = ""
    for far, i, j in paired:
        a, b = html[i], pptx[j]
        largest = max(largest, far)
        across = max(abs(a.x0 - b.x0), abs(a.x1 - b.x1))
        down = abs(_middle(a) - _middle(b))
        excess = max(
            across / (settings.offset + settings.drift * max(0.0, a.x1 - starts[i])),
            down / (settings.offset + settings.offset_share * a.size),
        )
        if excess > 1:
            moved += 1
        if excess > worst:
            worst, worst_word = excess, a.text
        apart = abs(a.size - b.size)
        if apart > max(settings.size_share * a.size, SIZE_FLOOR):
            resized += 1
        if apart > size:
            size, size_word = apart, a.text
    return TextGeometry(
        len(html), len(paired), moved, resized, largest, worst_word, size, size_word
    )


def _grey(data: bytes) -> Any:
    import numpy as np
    from PIL import Image

    image = Image.open(io.BytesIO(data)).convert("L")
    if image.size != (CANVAS_WIDTH, CANVAS_HEIGHT):
        image = image.resize((CANVAS_WIDTH, CANVAS_HEIGHT), Image.Resampling.LANCZOS)
    return np.asarray(image, dtype=np.float64)


def pixel_difference(
    html_png: bytes, pptx_png: bytes, text: Sequence[Word] = ()
) -> float:
    """The largest mean grey difference (0 to 255) over the tiles of ``PIXEL_GRID``,
    the words' boxes left out."""
    import numpy as np

    apart = np.abs(_grey(html_png) - _grey(pptx_png))
    shown = np.ones(apart.shape, dtype=bool)
    for word in text:
        shown[
            max(0, int(word.y0 - TEXT_MARGIN)) : max(0, int(word.y1 + TEXT_MARGIN + 1)),
            max(0, int(word.x0 - TEXT_MARGIN)) : max(0, int(word.x1 + TEXT_MARGIN + 1)),
        ] = False
    across, down = PIXEL_GRID
    worst = 0.0
    for i in range(across):
        for j in range(down):
            rows = slice(j * CANVAS_HEIGHT // down, (j + 1) * CANVAS_HEIGHT // down)
            columns = slice(
                i * CANVAS_WIDTH // across, (i + 1) * CANVAS_WIDTH // across
            )
            tile, kept = apart[rows, columns], shown[rows, columns]
            if kept.mean() >= 0.25:  # a tile mostly text has too little left to judge
                worst = max(worst, float(tile[kept].mean()))
    return round(worst, 3)


def _face(name: str) -> str:
    return re.sub(r"[^a-z]", "", name.lower())


def font_faces(theme: Any) -> set[str]:
    """The faces the theme's text may be drawn in: its fonts and their metric
    stacks (``theme.fonts.font_stack``), normalized."""
    from naas_abi.apps.nexus.slides.theme.fonts import font_stack

    faces = set()
    for font in (theme.fonts.heading, theme.fonts.body):
        for family in font_stack(font).split(","):
            name = _face(family.strip().strip('"'))
            if name and name not in ("serif", "sansserif", "monospace"):
                faces.add(name)
    return faces


@dataclass
class Issue:
    check: str
    message: str
    slide: int | None = None


@dataclass
class SlideParity:
    number: int
    words: int = 0
    paired: int = 0
    moved: int = 0
    resized: int = 0
    largest_move_px: float = 0.0
    worst_word: str = ""
    largest_size_gap_px: float = 0.0
    pixels: float = 0.0


@dataclass
class ParityReport:
    version: int = REPORT_VERSION
    renderer: str = "libreoffice"
    settings: Settings = field(default_factory=Settings)
    slides: list[SlideParity] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.issues

    def summary(self) -> dict[str, Any]:
        return {
            "slides": len(self.slides),
            "words": sum(s.words for s in self.slides),
            "paired": sum(s.paired for s in self.slides),
            "moved": sum(s.moved for s in self.slides),
            "resized": sum(s.resized for s in self.slides),
            "largest_move_px": round(
                max((s.largest_move_px for s in self.slides), default=0.0), 2
            ),
            "largest_size_gap_px": round(
                max((s.largest_size_gap_px for s in self.slides), default=0.0), 2
            ),
            "worst_pixels": round(max((s.pixels for s in self.slides), default=0.0), 2),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "passed": self.passed,
            "renderer": self.renderer,
            "settings": asdict(self.settings),
            "summary": self.summary(),
            "slides": [asdict(s) for s in self.slides],
            "issues": [asdict(i) for i in self.issues],
        }

    def text(self) -> str:
        if self.passed:
            return "parity: passed"
        return "\n".join(
            f"slide {i.slide}: {i.check}: {i.message}"
            if i.slide
            else f"{i.check}: {i.message}"
            for i in self.issues
        )


def structure_issues(pptx: bytes, html_slides: int) -> tuple[int, list[Issue]]:
    """The PPTX opens, has the HTML's slide count, unique shape ids per slide and no
    dangling or empty relationship."""
    from collections import Counter

    from pptx import Presentation

    issues: list[Issue] = []
    try:
        prs = Presentation(io.BytesIO(pptx))
        slides = list(prs.slides)
    except Exception as error:  # noqa: BLE001 - failing to open is the finding
        return 0, [
            Issue("structure.open", f"python-pptx cannot open the PPTX: {error}")
        ]
    if len(slides) != html_slides:
        issues.append(
            Issue(
                "structure.slide_count",
                f"{len(slides)} slides in the PPTX, {html_slides} in the HTML",
            )
        )
    p = "{http://schemas.openxmlformats.org/presentationml/2006/main}cNvPr"
    for number, slide in enumerate(slides, start=1):
        ids = Counter(el.get("id") for el in slide._element.iter(p))
        twice = sorted(i for i, n in ids.items() if n > 1)
        if twice:
            issues.append(
                Issue(
                    "structure.duplicate_ids",
                    f"shape ids used twice: {', '.join(twice)}",
                    number,
                )
            )
        for rel in slide.part.rels.values():
            if rel.is_external:
                continue
            try:
                blob = rel.target_part.blob
            except Exception as error:  # noqa: BLE001 - a dangling target is the finding
                issues.append(
                    Issue("structure.relationships", f"{rel.rId}: {error}", number)
                )
                continue
            if not blob:
                issues.append(
                    Issue("structure.relationships", f"{rel.rId} is empty", number)
                )
    return len(slides), issues


def compare(
    html_shots: Sequence[bytes],
    html_words: Sequence[Sequence[Word]],
    pdf: bytes,
    *,
    settings: Settings | None = None,
    faces: set[str] | None = None,
) -> ParityReport:
    """The visual checks: each HTML slide against the same page of the PPTX's PDF."""
    settings = settings or Settings()
    report = ParityReport(settings=settings)
    pages = pdf_pages(pdf)
    words = pdf_words(pdf)
    if len(pages) != len(html_shots):
        report.issues.append(
            Issue(
                "structure.libreoffice",
                f"LibreOffice rendered {len(pages)} pages for {len(html_shots)} slides",
            )
        )
    if faces:
        for number, spans in enumerate(pdf_fonts(pdf), start=1):
            other = sorted(
                {
                    font
                    for font, text in spans
                    if any(c.isalnum() for c in text)
                    and not any(_face(font).startswith(f) for f in faces)
                }
            )
            if other:
                report.issues.append(
                    Issue(
                        "visual.font",
                        f"text drawn in a fallback face: {', '.join(other)}",
                        number,
                    )
                )
    for index, (html_png, pptx_png) in enumerate(zip(html_shots, pages, strict=False)):
        number = index + 1
        mine = list(html_words[index]) if index < len(html_words) else []
        theirs = words[index] if index < len(words) else []
        geometry = text_geometry(mine, theirs, settings)
        pixels = pixel_difference(html_png, pptx_png, [*mine, *theirs])
        report.slides.append(
            SlideParity(
                number=number,
                words=geometry.words,
                paired=geometry.paired,
                moved=geometry.moved,
                resized=geometry.resized,
                largest_move_px=round(geometry.offset, 2),
                worst_word=geometry.offset_word,
                largest_size_gap_px=round(geometry.size, 2),
                pixels=pixels,
            )
        )
        if geometry.moved:
            report.issues.append(
                Issue(
                    "visual.text_position",
                    f"{geometry.moved} of {geometry.paired} words are not where the HTML draws them"
                    f" (furthest: “{geometry.offset_word}”, {geometry.offset:.1f} px)",
                    number,
                )
            )
        if geometry.resized:
            report.issues.append(
                Issue(
                    "visual.text_size",
                    f"{geometry.resized} words are not at the HTML's size (up to {geometry.size:.2f} px,"
                    f" “{geometry.size_word}”)",
                    number,
                )
            )
        if geometry.words and geometry.paired < geometry.words:
            report.issues.append(
                Issue(
                    "visual.text_missing",
                    f"{geometry.words - geometry.paired} of {geometry.words} words of the HTML are not in the PPTX",
                    number,
                )
            )
        if pixels > settings.pixels:
            report.issues.append(
                Issue(
                    "visual.pixels",
                    f"differs from the HTML outside the text ({pixels:.1f} grey levels in its worst region,"
                    f" over {settings.pixels:g})",
                    number,
                )
            )
    return report


def check_parity(
    html: str,
    pptx: bytes,
    *,
    browser: SealedBrowserPort,
    office: OfficeRendererPort,
    theme: Any = None,
    settings: Settings | None = None,
) -> ParityReport:
    """The whole gate on ``pptx``, made from ``html``."""
    from naas_abi.apps.nexus.slides.export.chromium import slide_shots

    shots, words = slide_shots(browser, html)
    count, issues = structure_issues(pptx, len(shots))
    if not count:
        report = ParityReport(settings=settings or Settings())
        report.issues.extend(issues)
        return report
    try:
        pdf = office.to_pdf(pptx)
    except ConversionFailed as error:
        report = ParityReport(settings=settings or Settings())
        report.issues.extend([*issues, Issue("structure.libreoffice", str(error))])
        return report
    report = compare(
        shots,
        words,
        pdf,
        settings=settings,
        faces=font_faces(theme) if theme is not None else None,
    )
    report.issues[:0] = issues
    return report


__all__ = [
    "Issue",
    "ParityReport",
    "Settings",
    "SlideParity",
    "check_parity",
    "compare",
    "pair_words",
    "pixel_difference",
    "structure_issues",
    "text_geometry",
]

"""The parity gate: its measures, and the stress gallery's PPTX against its HTML,
blocking in CI (Chromium and LibreOffice required there)."""

from __future__ import annotations

import io
from typing import Any

import pytest
from naas_abi.apps.nexus.slides.export.office import Word
from naas_abi.apps.nexus.slides.export.parity import (
    Settings,
    check_parity,
    pixel_difference,
    structure_issues,
    text_geometry,
)
from naas_abi.apps.nexus.slides.export.stress import stress_case
from naas_abi.apps.nexus.slides.export.writer import deck_to_pptx
from naas_abi.apps.nexus.slides.gallery import SHAPES, gallery_theme
from naas_abi.apps.nexus.slides.themes import BUILTIN_THEMES


def _png(shade: int, box: tuple[int, int, int, int] | None = None) -> bytes:
    from PIL import Image, ImageDraw

    image = Image.new("L", (1280, 720), 255)
    if box:
        ImageDraw.Draw(image).rectangle(box, fill=shade)
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def test_a_word_out_of_place_or_size_is_counted() -> None:
    html = [
        Word("Teams", 48, 100, 110, 121, 21.3),
        Word("now", 116, 100, 150, 121, 21.3),
    ]
    same = text_geometry(html, list(html), Settings())
    assert (same.paired, same.moved, same.resized) == (2, 0, 0)
    lower = [
        Word("Teams", 48, 110, 110, 131, 21.3),
        Word("now", 116, 100, 150, 121, 21.6),
    ]
    moved = text_geometry(html, lower, Settings())
    assert (moved.moved, moved.offset_word, moved.resized) == (1, "Teams", 1)


def test_pixels_outside_the_words_must_match() -> None:
    assert pixel_difference(_png(0), _png(0)) == 0
    # A block of 160 × 120 px gone: one tile entirely different.
    assert pixel_difference(_png(255), _png(0, (0, 0, 159, 119))) == 255
    # The same difference under a word is left out.
    word = Word("x", 0, 0, 160, 120, 12)
    assert pixel_difference(_png(255), _png(0, (0, 0, 159, 119)), [word]) == 0


def test_structure_finds_a_slide_count_mismatch() -> None:
    deck = {
        "version": 1,
        "theme": "default",
        "slides": [{"id": "s1", "layout": "blank", "slots": {}}],
    }
    count, issues = structure_issues(deck_to_pptx(deck, "default"), 2)
    assert count == 1
    assert [i.check for i in issues] == ["structure.slide_count"]
    assert structure_issues(b"not a pptx", 1)[1][0].check == "structure.open"


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("theme", BUILTIN_THEMES)
def test_the_stress_gallery_pptx_is_its_html(
    pool: Any, office: Any, theme: str, shape: str
) -> None:
    html, pptx = stress_case(theme, shape, browser=pool)
    report = check_parity(
        html, pptx, browser=pool, office=office, theme=gallery_theme(theme)
    )
    assert report.passed, report.text()
    summary = report.summary()
    assert summary["paired"] == summary["words"]

"""The stress gallery in headless Chromium: every layout, on both built-in themes,
each slot at 100 % of its measured capacity, clips nothing and overflows nowhere.

Skipped without Chromium, unless SLIDES_REQUIRE_CHROMIUM is set (CI)."""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any

import pytest
from naas_abi.apps.nexus.slides._theme import BUILTIN_THEMES
from naas_abi.apps.nexus.slides.browser import (
    REQUIRE_ENV,
    BrowserUnavailable,
    chromium_page,
    load,
    overflows,
)
from naas_abi.apps.nexus.slides.capacities import read_measured_capacities
from naas_abi.apps.nexus.slides.gallery import SHAPES, gallery_problems, stress_deck
from naas_abi.apps.nexus.slides.measure import measure_capacities
from naas_abi.apps.nexus.slides.render import render_deck_html
from naas_abi.apps.nexus.slides.spec import LayoutCatalog, load_catalog


@pytest.fixture(scope="module")
def page() -> Iterator[Any]:
    try:
        with chromium_page() as opened:
            yield opened
    except BrowserUnavailable as error:
        if os.environ.get(REQUIRE_ENV):
            raise
        pytest.skip(f"no Chromium: {error}")


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("theme", BUILTIN_THEMES)
def test_the_stress_gallery_fits(page: Any, theme: str, shape: str) -> None:
    assert gallery_problems(page, theme, shape) == []


def test_the_stress_deck_is_a_valid_deck() -> None:
    from naas_abi.apps.nexus.slides import contract_for_theme

    for theme in BUILTIN_THEMES:
        report = contract_for_theme(theme).check_schema(stress_deck(theme))
        assert report.ok, report.text()


def test_over_capacity_overflows(page: Any) -> None:
    """The check sees an overflow: one column's body at three times its capacity."""
    deck = stress_deck("default", shape="prose")
    one = next(s for s in deck["slides"] if s["layout"] == "one-column")
    one["slots"]["body"] = "\n\n".join([one["slots"]["body"]] * 3)
    load(page, render_deck_html({**deck, "slides": [one]}, "default"))
    assert [(slot, item) for _, slot, item, _ in overflows(page)] == [("body", None)]


def test_measurement_matches_the_committed_capacities(page: Any) -> None:
    """Measured again here, a layout's capacities are within 5 % of the committed
    ones (fonts of another host may differ by a little)."""
    catalog = LayoutCatalog(
        {lid: load_catalog()[lid] for lid in ("one-column", "agenda")}
    )
    measured = measure_capacities("default", catalog, page=page)
    committed = read_measured_capacities("default")
    for layout_id, slots in measured.items():
        for slot, value in slots.items():
            expected = committed[layout_id][slot]
            assert abs(value - expected) <= max(2, expected * 0.05), (layout_id, slot)

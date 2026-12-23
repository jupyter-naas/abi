"""The render check in headless Chromium (#2205): each rule has a fixture
(``fixtures/render/<rule>.json``: a deck and the exact report it gets), what the
layouts are built to hold passes (the stress gallery, on both themes), and a 20-slide
deck is checked within the budget.

Skipped without Chromium, unless SLIDES_REQUIRE_CHROMIUM is set (CI)."""

from __future__ import annotations

import copy
import json
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from naas_abi.apps.nexus.slides.gallery import SHAPES, stress_deck
from naas_abi.apps.nexus.slides.render_check import RULES, RenderCache, RenderCheck
from naas_abi.apps.nexus.slides.tests.render_support import (
    chromium_pool,
    fixture_check,
    fixtures,
    latency_deck,
    read,
)
from naas_abi.apps.nexus.slides.themes import BUILTIN_THEMES

VALID = json.loads(
    (Path(__file__).parent / "fixtures" / "valid_deck.json").read_text(encoding="utf-8")
)


@pytest.fixture(scope="module")
def pool() -> Iterator[Any]:
    yield from chromium_pool()


def test_every_render_rule_has_a_fixture() -> None:
    covered = {v["rule"] for path in fixtures() for v in read(path)["report"]}
    assert covered == set(RULES.values())


@pytest.mark.parametrize("path", fixtures(), ids=lambda path: path.stem)
def test_a_render_rule_reports_exactly(pool: Any, path: Path, tmp_path: Path) -> None:
    fixture = read(path)
    check = RenderCheck(
        fixture["deck"].get("theme", "default"),
        cache=RenderCache(),
        **fixture_check(fixture, tmp_path, pool),
    )
    report = check.check(fixture["deck"])
    assert report.to_dict()["violations"] == fixture["report"], report.text()


def test_the_valid_deck_renders_clean(pool: Any) -> None:
    for theme in BUILTIN_THEMES:
        report = RenderCheck(theme, browser=pool, cache=RenderCache()).check(VALID)
        assert report.ok, report.text()


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("theme", BUILTIN_THEMES)
def test_every_layout_full_to_capacity_renders_clean(
    pool: Any, theme: str, shape: str
) -> None:
    """No false alarm: what the capacities let in passes the render check."""
    check = RenderCheck(theme, browser=pool, cache=RenderCache())
    report = check.check(stress_deck(theme, shape=shape))
    assert report.ok, report.text()


def test_a_20_slide_deck_is_checked_within_the_budget(pool: Any) -> None:
    """The budget is about 3 s for a save (docs/adr/20261223_nexus_slides_render_check.md);
    the figures are printed (pytest -s)."""
    deck = latency_deck()
    check = RenderCheck("default", browser=pool, cache=RenderCache())
    timings = {}
    started = time.perf_counter()
    assert check.check(deck).ok
    timings["full"] = time.perf_counter() - started
    edited = copy.deepcopy(deck)
    edited["slides"][3]["slots"]["title"] = "Revenue grew in every region"
    started = time.perf_counter()
    assert check.check(edited, base=deck).ok
    timings["one changed"] = time.perf_counter() - started
    assert check.stats.measured == 1
    started = time.perf_counter()
    assert check.check(edited).ok
    timings["cached"] = time.perf_counter() - started
    print({name: f"{seconds:.3f} s" for name, seconds in timings.items()})
    assert timings["full"] < 3
    assert timings["one changed"] < 1.5

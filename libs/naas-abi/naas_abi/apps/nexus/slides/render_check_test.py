"""The render check without Chromium: facts a browser would measure become the exact
report (graph, SHACL render shapes, messages), only changed slides are measured, and
level 3 joins the contract only with a renderer. In Chromium: tests/render_check_test.py."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from naas_abi.apps.nexus.slides.browser import BrowserUnavailable
from naas_abi.apps.nexus.slides.contract import DeckContract
from naas_abi.apps.nexus.slides.render_check import (
    RenderCache,
    RenderCheck,
    pixel_ratio,
)
from naas_abi.apps.nexus.slides.testing import CleanBrowser, MissingBrowser

VALID = json.loads(
    (Path(__file__).parent / "tests" / "fixtures" / "valid_deck.json").read_text(
        encoding="utf-8"
    )
)


class Measuring(CleanBrowser):
    """Clean slides, but for the facts given by slide id."""

    def __init__(self, facts: dict[str, dict[str, Any]]) -> None:
        super().__init__()
        self.facts = facts

    def evaluate(self, html: str, script: str, arg: Any = None) -> Any:
        slides = super().evaluate(html, script, arg)
        return [{**s, **self.facts.get(s["id"], {})} for s in slides]


def _check(browser: Any) -> RenderCheck:
    return RenderCheck("default", browser=browser, cache=RenderCache())


def _measured(browser: CleanBrowser) -> list[int]:
    """How many slides each document shown held."""
    return [html.count('<section class="slide') for html in browser.documents]


@pytest.mark.parametrize(
    ("facts", "expected"),
    [
        (
            {
                "boxes": [
                    {"slot": "body", "vertical": 18, "horizontal": 0, "font": 21.33}
                ]
            },
            [
                "overflow",
                (
                    "slide s4, slot body: text overflows its box by 18 px; shorten it or pick"
                    " a roomier layout"
                ),
                0,
                18,
            ],
        ),
        (
            {
                "boxes": [
                    {"slot": "title", "vertical": 0, "horizontal": 12.4, "font": 37}
                ]
            },
            [
                "clipped",
                (
                    "slide s4, slot title: text is cut off at the side by 12.4 px; shorten its"
                    " longest word or figure, or pick a roomier layout"
                ),
                0,
                12.4,
            ],
        ),
        (
            {"boxes": [{"slot": "source", "vertical": 0, "horizontal": 0, "font": 12}]},
            [
                "font-floor",
                (
                    "slide s4, slot source: text is set at 9 pt, under the theme's floor of 10"
                    " pt; pick another layout"
                ),
                10,
                9,
            ],
        ),
        (
            {"outside": [{"slot": "source", "px": 16}]},
            [
                "outside",
                (
                    "slide s4, slot source: its box reaches 16 px outside the slide's body"
                    " area; pick a layout that keeps it inside"
                ),
                0,
                16,
            ],
        ),
        (
            {
                "overlaps": [
                    {"a": {"chrome": "footer"}, "b": {"slot": "source"}, "px": 8}
                ]
            },
            [
                "overlap",
                (
                    "slide s4, slot source: overlaps the footer by 8 px; pick a layout where"
                    " they do not meet"
                ),
                0,
                8,
            ],
        ),
        (
            {
                "pictures": [
                    {
                        "slot": "picture",
                        "natural": [400, 300],
                        "shown": [580, 544],
                        "fit": "cover",
                    }
                ]
            },
            [
                "image-resolution",
                (
                    "slide s4, slot picture: the picture is 400 × 300 px for a box of 580 × 544"
                    " px; use one of at least 726 × 544 px"
                ),
                1,
                0.55,
            ],
        ),
        (
            {"footer": False},
            [
                "footer",
                (
                    "slide s4: the footer of its layout is not shown; pick a layout that leaves"
                    " the footer row free"
                ),
                "shown",
                "missing",
            ],
        ),
    ],
    ids=lambda v: v[0] if isinstance(v, list) else "",
)
def test_each_measured_fact_is_one_exact_violation(
    facts: dict[str, Any], expected: list[Any]
) -> None:
    report = _check(Measuring({"s4": facts})).check(VALID)
    assert [[v.rule, v.message, v.limit, v.actual] for v in report.violations] == [
        expected
    ]
    assert all(v.level == "render" and v.slide == "s4" for v in report.violations)


def test_a_field_and_an_agenda_row_name_their_item() -> None:
    facts = {
        "s2": {"boxes": [{"slot": "items", "item": 2, "vertical": 4, "horizontal": 0}]},
        "s4": {
            "boxes": [
                {
                    "slot": "body",
                    "item": 3,
                    "field": "label",
                    "vertical": 0,
                    "horizontal": 6,
                }
            ]
        },
    }
    report = _check(Measuring(facts)).check(VALID)
    assert [(v.slide, v.slot, v.item, v.rule) for v in report.violations] == [
        ("s2", "items", 2, "overflow"),
        ("s4", "body", 3, "clipped"),
    ]
    assert report.violations[1].message.startswith(
        "slide s4, slot body, item 3: field label:"
    )


def test_a_tab_is_its_section_label_reported_once() -> None:
    """The tab bar is on every content slide: its tab 2 is the second section's (s5),
    whichever slides measure it."""
    tab = {"boxes": [{"tab": 2, "vertical": 0, "horizontal": 30}]}
    report = _check(Measuring({"s4": tab, "s6": tab, "s8": tab})).check(VALID)
    assert [(v.slide, v.slot, v.rule, v.message) for v in report.violations] == [
        (
            "s5",
            "title",
            "clipped",
            (
                "slide s5, slot title: its tab label is cut off by 30 px; give it a shorter"
                " tab label"
            ),
        )
    ]


def test_within_tolerance_is_clean() -> None:
    facts = {
        "s4": {
            "boxes": [
                {"slot": "body", "vertical": 0.5, "horizontal": 0.5, "font": 13.34}
            ],
            "outside": [{"slot": "body", "px": 0}],
        }
    }
    assert _check(Measuring(facts)).check(VALID).ok


def test_a_slide_already_measured_is_read_from_the_cache() -> None:
    browser = CleanBrowser()
    check = _check(browser)
    assert check.check(VALID).ok
    assert check.check(copy.deepcopy(VALID)).ok
    assert _measured(browser) == [8]
    assert (check.stats.measured, check.stats.cached) == (0, 8)


def test_only_the_slides_that_changed_since_the_base_are_measured() -> None:
    browser = CleanBrowser()
    check = _check(browser)
    edited = copy.deepcopy(VALID)
    edited["slides"][3]["slots"]["body"] = "Renewals carried the quarter."
    assert check.check(edited, base=VALID).ok
    assert _measured(browser) == [1]
    assert 'data-slide-id="s4"' in browser.documents[0]
    assert (check.stats.measured, check.stats.unchanged) == (1, 7)


def test_what_the_render_bakes_in_changes_the_key() -> None:
    """A slide's key follows its deck context: its number, the tab bar, the agenda."""
    check = _check(CleanBrowser())
    keys = check.keys(VALID)
    moved = copy.deepcopy(VALID)
    moved["slides"][5], moved["slides"][7] = moved["slides"][7], moved["slides"][5]
    assert check.keys(moved)[:5] == keys[:5]
    renamed = copy.deepcopy(VALID)
    renamed["slides"][6]["slots"]["title"] = "What comes next"
    changed = [a != b for a, b in zip(keys, check.keys(renamed))]
    # The agenda lists the sections, the content slides show the tab bar.
    assert changed == [False, True, False, True, False, True, True, True]
    other = RenderCheck("contrast", browser=CleanBrowser(), cache=RenderCache())
    assert set(other.keys(VALID)).isdisjoint(keys)


def test_without_a_browser_the_check_raises() -> None:
    with pytest.raises(BrowserUnavailable):
        _check(MissingBrowser()).check(VALID)


def test_level_3_runs_only_with_a_renderer_and_after_the_others() -> None:
    assert DeckContract().validate(VALID).ok
    with pytest.raises(ValueError):
        DeckContract().check_render(VALID)
    browser = Measuring({"s4": {"footer": False}})
    contract = DeckContract(renderer=_check(browser))
    assert [v.level for v in contract.validate(VALID).violations] == ["render"]
    too_long = copy.deepcopy(VALID)
    too_long["slides"][3]["slots"]["body"] = "x" * 700
    assert [v.level for v in contract.validate(too_long).violations] == ["schema"]
    assert len(browser.documents) == 1


@pytest.mark.parametrize(
    ("picture", "ratio"),
    [
        ({"natural": [2000, 1000], "shown": [1000, 500], "fit": "cover"}, 2.0),
        ({"natural": [1000, 1000], "shown": [1000, 500], "fit": "cover"}, 1.0),
        ({"natural": [500, 1000], "shown": [1000, 500], "fit": "cover"}, 0.5),
        ({"natural": [500, 1000], "shown": [1000, 500], "fit": "contain"}, 2.0),
        ({"natural": [500, 500], "shown": [1000, 500], "fit": "fill"}, 0.5),
        ({"natural": [0, 0], "shown": [1000, 500], "fit": "cover"}, 0.0),
    ],
)
def test_pixel_ratio(picture: dict[str, Any], ratio: float) -> None:
    assert pixel_ratio(picture) == pytest.approx(ratio)

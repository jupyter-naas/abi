"""Structured slots (workflow steps, graph boxes, an organization chart, experiences),
the tab bar and the section's tab label, at both levels of the contract."""

from __future__ import annotations

import copy
import re
from typing import Any

import pytest
from naas_abi.apps.nexus.slides import contract_for_theme
from naas_abi.apps.nexus.slides.render import render_deck_html, tab_entries
from naas_abi.apps.nexus.slides.spec import load_catalog

CATALOG = load_catalog()


def _deck() -> dict[str, Any]:
    person = {"name": "Ana Ruiz", "role": "Head of data"}
    return {
        "version": 1,
        "theme": "default",
        "slides": [
            {"id": "s1", "layout": "cover", "slots": {"title": "Platform review"}},
            {
                "id": "s2",
                "layout": "agenda",
                "slots": {"title": "Agenda", "items": ["Today", "Team", "Plan"]},
            },
            {"id": "s3", "layout": "section", "slots": {"title": "Today"}},
            {
                "id": "s4",
                "layout": "workflow",
                "slots": {
                    "title": "One path to production",
                    "steps": [
                        {"label": "Propose", "text": "A short note."},
                        {"label": "Review", "text": "Within a day."},
                        {"label": "Ship", "text": "Behind a flag."},
                    ],
                },
            },
            {
                "id": "s5",
                "layout": "section",
                "slots": {"title": "Team", "tab_label": "Team"},
            },
            {
                "id": "s6",
                "layout": "org-chart",
                "slots": {
                    "title": "Who does what",
                    "people": {
                        **person,
                        "children": [
                            {**person, "children": [dict(person), dict(person)]},
                            {**person, "children": [dict(person)]},
                            {**person},
                        ],
                    },
                },
            },
            {"id": "s7", "layout": "section", "slots": {"title": "Plan"}},
            {
                "id": "s8",
                "layout": "graph",
                "slots": {
                    "title": "How the parts connect",
                    "arrangement": "grid",
                    "nodes": [{"label": f"Part {i}"} for i in range(1, 5)],
                },
            },
            {
                "id": "s9",
                "layout": "profile",
                "slots": {
                    "title": "Ana Ruiz",
                    "role": "Head of data",
                    "experiences": [
                        {
                            "period": "2022–2026",
                            "role": "Head of data",
                            "organization": "Acme",
                        },
                        {"period": "2018–2022", "role": "Data lead"},
                        {"period": "2015–2018", "role": "Analyst"},
                    ],
                },
            },
        ],
    }


def _slide(deck: dict[str, Any], slide_id: str) -> dict[str, Any]:
    return next(s for s in deck["slides"] if s["id"] == slide_id)


def _messages(level: str, deck: dict[str, Any]) -> list[tuple[str, str]]:
    contract = contract_for_theme("default")
    report = (
        contract.check_schema(deck)
        if level == "schema"
        else contract.check_structure(deck)
    )
    return [(v.rule, v.message) for v in report.violations]


def test_the_deck_passes_both_levels() -> None:
    assert _messages("schema", _deck()) == []
    assert _messages("structure", _deck()) == []


@pytest.mark.parametrize("level", ["schema", "structure"])
def test_no_arrangement_places_the_value(level: str) -> None:
    deck = _deck()
    # A hub holds 3 to 5 boxes; six need the chain or the grid.
    _slide(deck, "s8")["slots"].update(
        arrangement="hub", nodes=[{"label": f"Part {i}"} for i in range(1, 7)]
    )
    (found,) = _messages(level, deck)
    assert found[0] == "arrangement"
    assert "slide s8, slot nodes" in found[1]
    assert "hub: 3 to 5 items" in found[1]


@pytest.mark.parametrize("level", ["schema", "structure"])
def test_a_tree_wider_than_its_presets(level: str) -> None:
    deck = _deck()
    people = _slide(deck, "s6")["slots"]["people"]
    people["children"].append({"name": "Li", "children": [{"name": "Bo"}]})
    rules = {rule for rule, _ in _messages(level, deck)}
    assert rules == {"arrangement"}


@pytest.mark.parametrize("level", ["schema", "structure"])
def test_a_field_over_its_capacity_in_its_preset(level: str) -> None:
    deck = _deck()
    capacity = contract_for_theme("default").capacities.field(
        "workflow", "steps", "row-3", "label"
    )
    assert capacity
    _slide(deck, "s4")["slots"]["steps"][1]["label"] = "x" * (capacity + 1)
    assert _messages(level, deck) == [
        (
            "capacity",
            f"slide s4, slot steps, item 2: field label: {capacity + 1} characters, capacity {capacity}",
        )
    ]


def test_a_person_over_capacity_is_named_by_its_box() -> None:
    deck = _deck()
    people = _slide(deck, "s6")["slots"]["people"]
    people["children"][0]["children"][1]["name"] = "y" * 40
    (found,) = _messages("structure", deck)
    assert found[0] == "capacity"
    assert found[1].startswith(
        "slide s6, slot people, item 4: box 1.2, field name: 40 characters"
    )


def test_a_required_field() -> None:
    deck = _deck()
    del _slide(deck, "s4")["slots"]["steps"][0]["label"]
    assert (
        "required",
        "slide s4, slot steps, item 1: field label is required",
    ) in _messages("structure", deck)


def test_a_choice_outside_its_values() -> None:
    deck = _deck()
    _slide(deck, "s8")["slots"]["arrangement"] = "circle"
    assert [rule for rule, _ in _messages("schema", deck)] == ["type"]


def test_a_section_title_too_long_for_its_tab_needs_a_tab_label() -> None:
    deck = _deck()
    long_title = "Everything we learned this year"
    _slide(deck, "s7")["slots"]["title"] = long_title
    _slide(deck, "s2")["slots"]["items"][2] = long_title
    capacity = contract_for_theme("default").capacities.of("section", "tab_label")
    assert _messages("structure", deck) == [
        (
            "tab-label",
            (
                f"slide s7, slot tab_label: the title ({len(long_title)} characters) does not fit "
                f"its tab ({capacity}): give the section a shorter tab label (slot tab_label)"
            ),
        )
    ]
    _slide(deck, "s7")["slots"]["tab_label"] = "Lessons"
    assert _messages("structure", deck) == []


def _tabs(section_html: str) -> list[tuple[str, bool]]:
    return [
        (label, "chrome-tab--active" in classes)
        for classes, label in re.findall(
            r'<li class="([^"]+)" data-tab="\d+"[^>]*><span class="chrome-tab__label" data-fill>([^<]*)</span>',
            section_html,
        )
    ]


def test_the_tab_bar_follows_the_sections() -> None:
    html = render_deck_html(_deck(), "default")
    slides = re.findall(r"<section\b.*?</section>", html, flags=re.DOTALL)
    by_id = {re.search(r'data-slide-id="([^"]+)"', s).group(1): s for s in slides}  # type: ignore[union-attr]
    assert _tabs(by_id["s4"]) == [("Today", True), ("Team", False), ("Plan", False)]
    assert _tabs(by_id["s6"]) == [("Today", False), ("Team", True), ("Plan", False)]
    assert _tabs(by_id["s9"]) == [("Today", False), ("Team", False), ("Plan", True)]
    for structure in ("s1", "s2", "s3"):
        assert 'data-chrome="tabs"' not in by_id[structure]


def test_before_the_first_section_no_tab_is_active() -> None:
    deck = _deck()
    deck["slides"].insert(2, copy.deepcopy(_slide(deck, "s4")) | {"id": "s0"})
    deck["slides"][2]["slots"]["title"] = "Before any section"
    html = render_deck_html(deck, "default")
    early = re.search(
        r'<section[^>]*data-slide-id="s0".*?</section>', html, flags=re.DOTALL
    )
    assert early is not None
    assert [active for _, active in _tabs(early.group(0))] == [False, False, False]


def test_a_deck_without_sections_has_no_tab_bar() -> None:
    deck = {"version": 1, "theme": "default", "slides": [_slide(_deck(), "s4")]}
    assert tab_entries(deck["slides"], CATALOG) == []
    assert 'data-chrome="tabs"' not in render_deck_html(deck, "default")


def test_either_cover_layout_is_the_cover() -> None:
    """Exactly one cover, first: the picture cover counts as the cover, with no new
    rule."""
    deck = _deck()
    deck["slides"][0] = {
        "id": "s1",
        "layout": "cover-image",
        "slots": {
            "title": "Platform review",
            "picture": {"src": "operations/slides/x/assets/hills.png", "alt": "Hills"},
        },
    }
    assert _messages("schema", deck) == []
    assert _messages("structure", deck) == []
    deck["slides"].insert(
        1, {"id": "s1b", "layout": "cover", "slots": {"title": "Again"}}
    )
    rules = [rule for rule, _ in _messages("structure", deck)]
    assert rules == ["cover"]

"""Level 1: each rule of the schema check, with the exact report."""

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from naas_abi.apps.nexus.slides.capacities import resolve_capacities
from naas_abi.apps.nexus.slides.contract import DeckContract, default_contract
from naas_abi.apps.nexus.slides.spec import load_catalog

VALID = json.loads(
    (Path(__file__).parent / "tests" / "fixtures" / "valid_deck.json").read_text(
        encoding="utf-8"
    )
)


def _deck() -> dict[str, Any]:
    return copy.deepcopy(VALID)


def _slide(deck: dict[str, Any], slide_id: str) -> dict[str, Any]:
    return next(s for s in deck["slides"] if s["id"] == slide_id)


def _report(deck: object) -> list[dict[str, Any]]:
    return default_contract().check_schema(deck).to_dict()["violations"]  # type: ignore[arg-type]


def _one(rule: str, message: str, **fields: Any) -> list[dict[str, Any]]:
    violation = {
        "level": "schema",
        "rule": rule,
        "message": message,
        "slide": None,
        "slot": None,
        "item": None,
        "limit": None,
        "actual": None,
    }
    return [{**violation, **fields}]


def test_the_sample_deck_passes() -> None:
    assert default_contract().check_schema(VALID).ok
    assert default_contract().check_schema(json.dumps(VALID)).ok


def test_an_unknown_layout() -> None:
    deck = _deck()
    _slide(deck, "s6")["layout"] = "timeline"
    assert _report(deck) == _one(
        "unknown-layout",
        'slide s6: unknown layout "timeline"',
        slide="s6",
        actual="timeline",
    )


def test_a_missing_required_slot() -> None:
    deck = _deck()
    del _slide(deck, "s4")["slots"]["body"]
    assert _report(deck) == _one(
        "required",
        "slide s4, slot body: required by layout one-column",
        slide="s4",
        slot="body",
    )


def test_an_unknown_slot() -> None:
    deck = _deck()
    _slide(deck, "s4")["slots"]["quote"] = "Less is more."
    assert _report(deck) == _one(
        "unknown-slot",
        "slide s4, slot quote: layout one-column has no slot quote",
        slide="s4",
        slot="quote",
    )


@pytest.mark.parametrize(
    ("items", "rule", "message", "limit"),
    [
        (
            [f"Part {n}" for n in range(8)],
            "max-items",
            "slide s2, slot items: 8 items, at most 7",
            7,
        ),
    ],
)
def test_item_counts(items: list[str], rule: str, message: str, limit: int) -> None:
    deck = _deck()
    _slide(deck, "s2")["slots"]["items"] = items
    assert _report(deck) == _one(
        rule, message, slide="s2", slot="items", limit=limit, actual=len(items)
    )


def test_fewer_items_than_the_layout_takes() -> None:
    # An agenda takes one entry per section, from one (#2207); a workflow three steps.
    deck = _deck()
    deck["slides"].append(
        {
            "id": "s9",
            "layout": "workflow",
            "slots": {
                "title": "How we ship",
                "steps": [{"label": "Plan"}, {"label": "Ship"}],
            },
        }
    )
    assert _report(deck) == _one(
        "min-items",
        "slide s9, slot steps: 2 items, at least 3",
        slide="s9",
        slot="steps",
        limit=3,
        actual=2,
    )


def test_capacity_counts_what_a_reader_sees() -> None:
    deck = _deck()
    _slide(deck, "s4")["slots"]["body"] = "x" * 700
    _slide(deck, "s2")["slots"]["items"][1] = "**" + "y" * 57 + "**"
    _slide(deck, "s6")["slots"]["body"] = (
        "[" + "z" * 543 + "](https://example.org/a-long-target)"
    )
    assert _report(deck) == [
        *_one(
            "capacity",
            "slide s2, slot items, item 2: 57 characters, capacity 56",
            slide="s2",
            slot="items",
            item=2,
            limit=56,
            actual=57,
        ),
        *_one(
            "capacity",
            "slide s4, slot body: 700 characters, capacity 543",
            slide="s4",
            slot="body",
            limit=543,
            actual=700,
        ),
    ]


def test_capacities_come_from_the_theme() -> None:
    catalog = load_catalog()
    contract = DeckContract(
        catalog, resolve_capacities(catalog, {"one-column": {"body": 20}})
    )
    report = contract.check_schema(VALID)
    assert [v.message for v in report.violations] == [
        "slide s4, slot body: 66 characters, capacity 20",
        "slide s6, slot body: 30 characters, capacity 20",
        "slide s8, slot body: 41 characters, capacity 20",
    ]


def test_markdown_outside_the_subset() -> None:
    deck = _deck()
    _slide(deck, "s4")["slots"]["body"] = "## A heading"
    _slide(deck, "s2")["slots"]["items"][0] = "<script>x</script>"
    assert _report(deck) == [
        *_one(
            "markdown",
            "slide s2, slot items, item 1: HTML is not allowed",
            slide="s2",
            slot="items",
            item=1,
        ),
        *_one(
            "markdown",
            "slide s4, slot body: headings are not allowed",
            slide="s4",
            slot="body",
        ),
    ]


def test_a_value_of_the_wrong_type() -> None:
    deck = _deck()
    _slide(deck, "s2")["slots"]["items"] = "Results, Customers, Next steps"
    _slide(deck, "s1")["slots"]["picture"]["src"] = "https://example.org/team.jpg"
    assert _report(deck) == [
        *_one(
            "type",
            "slide s1, slot picture: the image source must be a path in the workspace drive, not a URL",
            slide="s1",
            slot="picture",
        ),
        *_one(
            "type",
            "slide s2, slot items: Input should be a valid list",
            slide="s2",
            slot="items",
        ),
    ]


def test_slide_ids_are_unique() -> None:
    deck = _deck()
    _slide(deck, "s6")["id"] = "s4"
    assert _report(deck) == _one(
        "duplicate-id", "slide s4: another slide has this id", slide="s4"
    )


@pytest.mark.parametrize(
    ("deck", "message"),
    [
        ({**VALID, "version": 2}, "deck: version: Input should be 1"),
        ({**VALID, "html": "<div/>"}, "deck: html: Extra inputs are not permitted"),
        (
            "{not json",
            "deck: not JSON: Expecting property name enclosed in double quotes: line 1 column 2 (char 1)",
        ),
        ("[]", "deck: a deck is a JSON object"),
    ],
)
def test_the_envelope(deck: object, message: str) -> None:
    assert [v["message"] for v in _report(deck)] == [message]


def test_a_slide_field_outside_the_format() -> None:
    deck = _deck()
    _slide(deck, "s3")["html"] = "<section/>"
    assert _report(deck) == _one(
        "format", "slide s3: html: Extra inputs are not permitted", slide="s3"
    )

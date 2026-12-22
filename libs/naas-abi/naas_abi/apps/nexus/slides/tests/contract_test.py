"""The deck contract end to end: a valid deck passes both levels, and each structure
rule has a failing fixture (``fixtures/structure/<rule>.json``: a deck and the exact
report it gets)."""

import json
from pathlib import Path
from typing import Any

import pytest
from naas_abi.apps.nexus.slides.contract import contract_for_theme, default_contract

FIXTURES = Path(__file__).parent / "fixtures"
VALID = json.loads((FIXTURES / "valid_deck.json").read_text(encoding="utf-8"))
STRUCTURE = sorted((FIXTURES / "structure").glob("*.json"))


def test_the_sample_deck_passes_every_level() -> None:
    report = default_contract().validate(VALID)
    assert report.ok, report.text()
    assert report.to_dict() == {"ok": True, "violations": []}


def test_a_theme_without_measurements_uses_the_spec_capacities() -> None:
    assert contract_for_theme("default").validate(VALID).ok


def test_every_structure_rule_has_a_fixture() -> None:
    assert {path.stem for path in STRUCTURE} >= {
        "unknown_layout",
        "required",
        "min_items",
        "max_items",
        "capacity",
        "unknown_slot",
        "cover_missing",
        "cover_not_first",
        "agenda_order",
        "agenda_missing",
        "unique_title",
        "image_alt",
    }


@pytest.mark.parametrize("path", STRUCTURE, ids=lambda path: path.stem)
def test_a_structure_rule_reports_exactly(path: Path) -> None:
    fixture: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    report = default_contract().check_structure(fixture["deck"])
    assert report.to_dict()["violations"] == fixture["report"], report.text()
    assert all(v.level == "structure" for v in report.violations)


def test_validate_stops_at_the_schema() -> None:
    deck = json.loads(json.dumps(VALID))
    deck["slides"][3]["slots"]["body"] = "x" * 612
    report = default_contract().validate(deck)
    assert [(v.level, v.message) for v in report.violations] == [
        ("schema", "slide s4, slot body: 612 characters, capacity 480")
    ]


def test_the_report_tells_the_agent_what_to_fix() -> None:
    deck = json.loads(json.dumps(VALID))
    deck["slides"][5]["slots"]["title"] = "Revenue grew in every region"
    assert default_contract().validate(deck).text() == (
        'slide s6, slot title: "Revenue grew in every region" is already the title of slide s4'
    )

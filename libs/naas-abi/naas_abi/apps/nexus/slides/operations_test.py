from __future__ import annotations

import json
from pathlib import Path

import pytest
from naas_abi.apps.nexus.slides.capacities import (
    read_measured_capacities,
    resolve_capacities,
)
from naas_abi.apps.nexus.slides.contract import default_contract
from naas_abi.apps.nexus.slides.operations import (
    DeckOperationError,
    add_slide,
    change_layout,
    delete_slide,
    duplicate_slide,
    layout_catalogue,
    move_slide,
    new_slide_id,
    outline,
    reorder,
    set_slots,
    slide_changes,
)
from naas_abi.apps.nexus.slides.spec import load_catalog

FIXTURE = Path(__file__).parent / "tests" / "fixtures" / "valid_deck.json"
CATALOG = load_catalog()


def _deck() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _ids(deck: dict) -> list[str]:
    return [s["id"] for s in deck["slides"]]


def test_a_new_slide_takes_the_next_free_id_and_ids_never_change() -> None:
    deck = _deck()
    assert new_slide_id(deck) == "s9"
    added, new_id = add_slide(
        deck,
        CATALOG,
        "one-column",
        after="s4",
        slots={"title": "Risks", "body": "None."},
    )
    assert new_id == "s9"
    assert _ids(added) == ["s1", "s2", "s3", "s4", "s9", "s5", "s6", "s7", "s8"]
    assert _ids(deck) == ["s1", "s2", "s3", "s4", "s5", "s6", "s7", "s8"]  # not mutated
    moved = move_slide(added, "s9", None)
    assert _ids(moved)[-1] == "s9"
    assert {s["id"] for s in moved["slides"]} == {s["id"] for s in added["slides"]}
    assert new_slide_id({"slides": [{"id": "intro"}, {"id": "s12"}]}) == "s13"
    assert new_slide_id({"slides": []}) == "s1"


def test_set_slots_writes_values_and_none_clears_a_slot() -> None:
    deck = set_slots(_deck(), "s4", {"title": "Revenue up", "lead": None})
    slide = deck["slides"][3]
    assert slide["slots"]["title"] == "Revenue up"
    assert "lead" not in slide["slots"]
    assert slide["slots"]["body"].startswith("Three drivers")


def test_change_layout_maps_the_values_and_reports_what_it_drops() -> None:
    deck, change = change_layout(_deck(), CATALOG, "s4", "two-columns")
    slide = deck["slides"][3]
    assert slide["id"] == "s4" and slide["layout"] == "two-columns"
    # body (text) goes to the first free text slot of the new layout.
    assert change.moved == (("body", "left"),)
    assert slide["slots"]["left"].startswith("Three drivers")
    assert slide["slots"]["lead"].startswith("A **strong**")
    assert change.dropped == ()
    back, change = change_layout(deck, CATALOG, "s4", "frame")
    assert set(back["slides"][3]["slots"]) == {"title", "lead"}
    assert change.dropped == ("left",)
    assert change.to_dict() == {"moved": {}, "dropped": ["left"]}


def test_structural_refusals_say_what_to_do() -> None:
    with pytest.raises(DeckOperationError, match="its slides are s1, s2"):
        set_slots(_deck(), "s99", {"title": "x"})
    with pytest.raises(DeckOperationError, match="list_layouts"):
        add_slide(_deck(), CATALOG, "mosaic")
    with pytest.raises(DeckOperationError, match="last one"):
        delete_slide({"version": 1, "slides": [{"id": "s1", "layout": "cover"}]}, "s1")
    with pytest.raises(DeckOperationError, match="every slide once"):
        reorder(_deck(), ["s2", "s1"])


def test_duplicate_puts_a_copy_after_the_slide_with_its_own_values() -> None:
    deck, new_id = duplicate_slide(_deck(), "s6", slots={"title": "Retention, again"})
    assert new_id == "s9"
    assert _ids(deck)[5:7] == ["s6", "s9"]
    assert deck["slides"][6]["slots"]["body"] == deck["slides"][5]["slots"]["body"]
    assert deck["slides"][6]["slots"]["title"] == "Retention, again"


def test_operations_keep_the_deck_valid_when_their_values_are() -> None:
    contract = default_contract()
    deck, _ = add_slide(
        _deck(),
        CATALOG,
        "one-column",
        after="s6",
        slots={"title": "Churn", "body": "Low."},
    )
    deck = move_slide(deck, "s8", "s7")
    deck = delete_slide(deck, "s9")
    assert contract.validate(deck).ok, contract.validate(deck).text()


def test_outline_and_slide_changes_read_deck_json() -> None:
    base = _deck()
    rows = outline(base, CATALOG)
    assert rows[0] == {
        "index": 0,
        "id": "s1",
        "layout": "cover",
        "role": "cover",
        "title": "Quarterly review",
    }
    head = set_slots(base, "s4", {"title": "Revenue up"})
    head = move_slide(head, "s8", "s3")
    head = delete_slide(head, "s7")
    head, _ = add_slide(
        head, CATALOG, "one-column", slots={"title": "Q&A", "body": "?"}
    )
    changes = {row["id"]: row["change"] for row in slide_changes(base, head)}
    assert changes == {"s4": "changed", "s8": "moved", "s7": "removed", "s9": "added"}


def test_the_catalogue_carries_slots_fields_presets_and_capacities() -> None:
    capacities = resolve_capacities(CATALOG, read_measured_capacities("default"))
    rows = {row["id"]: row for row in layout_catalogue(CATALOG, capacities)}
    assert set(rows) == set(CATALOG)
    cover = rows["cover"]["slots"]["title"]
    assert cover == {
        "kind": "title",
        "required": True,
        "capacity": capacities.of("cover", "title"),
    }
    assert rows["cover-image"]["backdrop"] is True
    assert rows["one-column"]["tabs"] is True
    assert rows["section"]["slots"]["tab_label"]["shown"] == "tabs"
    graph = rows["graph"]["slots"]
    assert graph["arrangement"]["choices"] == ["hub", "chain", "grid"]
    assert graph["nodes"]["arranged_by"] == "arrangement"
    preset = graph["nodes"]["presets"][0]
    assert {"id", "arrangement", "count", "capacities"} <= set(preset)
    assert set(preset["capacities"]) == {"label", "text"}
    people = rows["org-chart"]["slots"]["people"]
    assert people["kind"] == "tree" and "children" in people["presets"][0]

from pathlib import Path

import pytest
from naas_abi.apps.nexus.slides.spec import (
    LayoutRole,
    LayoutSpec,
    SlotKind,
    load_catalog,
    read_layout,
)
from pydantic import ValidationError

TITLE = {
    "kind": "title",
    "required": True,
    "capacity": 40,
    "box": {"x": 48, "y": 48, "w": 1184, "h": 72},
    "pptx": {"type": "title", "idx": 0},
}
BULLETS = {
    "kind": "bullets",
    "min_items": 3,
    "max_items": 7,
    "capacity": 50,
    "box": {"x": 48, "y": 152, "w": 1184, "h": 488},
    "pptx": {"type": "body", "idx": 1},
}


def _spec(**changes: object) -> dict[str, object]:
    spec: dict[str, object] = {
        "id": "agenda",
        "name": "Agenda",
        "role": "agenda",
        "pptx_layout": "Agenda",
        "slots": {"title": TITLE, "items": BULLETS},
    }
    spec.update(changes)
    return spec


def test_the_packaged_layouts_load() -> None:
    catalog = load_catalog()
    assert {"cover", "agenda", "section", "one-column"} <= set(catalog)
    assert catalog["agenda"].entries_slot == "items"
    assert catalog["one-column"].title_slot == "title"
    assert [spec.id for spec in catalog.with_role(LayoutRole.COVER)] == [
        "cover",
        "cover-image",
    ]


def test_a_spec_reads_in_reading_order() -> None:
    spec = LayoutSpec.model_validate(_spec())
    assert list(spec.slots) == ["title", "items"]
    assert spec.slots["items"].kind is SlotKind.BULLETS
    assert spec.slots["items"].min_count == 3


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        (
            {
                "slots": {
                    "title": {**TITLE, "box": {"x": 48, "y": 48, "w": 1300, "h": 72}}
                }
            },
            "box leaves the 1280×720 canvas",
        ),
        (
            {
                "slots": {
                    "title": TITLE,
                    "items": {**BULLETS, "pptx": {"type": "body", "idx": 0}},
                }
            },
            "two slots share a PPTX placeholder idx",
        ),
        (
            {"slots": {"title": TITLE, "items": {**BULLETS, "max_items": None}}},
            "a bullets slot needs max_items",
        ),
        (
            {"slots": {"title": {**TITLE, "capacity": None}}},
            "a title slot needs a capacity",
        ),
        ({"slots": {"title": {**TITLE, "max_items": 2}}}, "a title slot has no items"),
        (
            {"slots": {"title": TITLE}},
            "an agenda layout has exactly one bullets slot, its entries",
        ),
        (
            {"slots": {"Title": TITLE, "items": BULLETS}},
            "slot name 'Title' is not snake_case",
        ),
        ({"id": "Agenda"}, "String should match pattern"),
    ],
)
def test_an_inconsistent_spec_is_refused(
    changes: dict[str, object], message: str
) -> None:
    with pytest.raises(ValidationError) as error:
        LayoutSpec.model_validate(_spec(**changes))
    assert message in str(error.value)


def test_a_spec_lives_in_the_folder_named_after_it(tmp_path: Path) -> None:
    path = tmp_path / "other" / "layout.yaml"
    path.parent.mkdir()
    path.write_text(
        "id: agenda\nname: Agenda\npptx_layout: Agenda\nslots: {}\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="differs from its folder's name"):
        read_layout(path)

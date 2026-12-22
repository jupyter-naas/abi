"""The fourteen base layouts: their specs, templates, PPTX mapping, grid and
capacities."""

from __future__ import annotations

import json
import re

import pytest
from naas_abi.apps.nexus.slides._theme import BUILTIN_THEMES
from naas_abi.apps.nexus.slides.capacities import read_measured_capacities
from naas_abi.apps.nexus.slides.chrome import (
    COLUMNS,
    PPTX_FOOTER_PLACEHOLDERS,
    column_x,
    span_width,
)
from naas_abi.apps.nexus.slides.render import SLIDE_TEMPLATE
from naas_abi.apps.nexus.slides.spec import (
    CANVAS_WIDTH,
    COUNTED_KINDS,
    LAYOUTS_DIR,
    LayoutRole,
    load_catalog,
)

BASE_LAYOUTS = {
    "cover": LayoutRole.COVER,
    "agenda": LayoutRole.AGENDA,
    "section": LayoutRole.SECTION,
    "title-subtitle": LayoutRole.CONTENT,
    "frame": LayoutRole.CONTENT,
    "one-column": LayoutRole.CONTENT,
    "two-columns": LayoutRole.CONTENT,
    "comparison": LayoutRole.CONTENT,
    "three-columns": LayoutRole.CONTENT,
    "four-cells": LayoutRole.CONTENT,
    "text-picture": LayoutRole.CONTENT,
    "key-figures": LayoutRole.CONTENT,
    "closing": LayoutRole.CLOSING,
    "blank": LayoutRole.CONTENT,
}
CATALOG = load_catalog()
# Left edges and right edges of the grid's columns; a picture may also run to the
# slide's edge, which none does today.
LEFT_EDGES = {column_x(i) for i in range(COLUMNS)}
RIGHT_EDGES = {column_x(i) + span_width(1) for i in range(COLUMNS)} | {CANVAS_WIDTH}


def test_the_fourteen_base_layouts_and_their_roles() -> None:
    assert {lid: spec.role for lid, spec in CATALOG.items()} == BASE_LAYOUTS


@pytest.mark.parametrize("layout_id", sorted(BASE_LAYOUTS))
def test_each_layout_has_its_locked_template(layout_id: str) -> None:
    template = LAYOUTS_DIR / layout_id / SLIDE_TEMPLATE
    assert template.is_file()
    text = template.read_text(encoding="utf-8")
    # A template only places elements: no style, no colour, no size of its own.
    placed = text.split("-#}", 1)[-1]
    assert not re.search(r"style|<[a-z]|#[0-9a-fA-F]{3}|\d\s*(px|pt|em|%)", placed), (
        layout_id
    )


@pytest.mark.parametrize("layout_id", sorted(BASE_LAYOUTS))
def test_each_slot_maps_to_one_pptx_placeholder(layout_id: str) -> None:
    """The PPTX master (#2208) builds one placeholder per slot: a type and an idx,
    unique in the layout, off the master's footer placeholders."""
    spec = CATALOG[layout_id]
    assert spec.pptx_layout
    indexes = [slot.pptx.idx for slot in spec.slots.values()]
    assert len(indexes) == len(set(indexes))
    assert not set(indexes) & set(PPTX_FOOTER_PLACEHOLDERS.values())
    for name, slot in spec.slots.items():
        assert slot.pptx.type, name
        if name == spec.title_slot:
            assert slot.pptx.idx == 0
            assert slot.pptx.type in ("title", "ctrTitle")
        if slot.kind.value == "image":
            assert slot.pptx.type == "pic"


def test_pptx_layout_names_are_unique() -> None:
    names = [spec.pptx_layout for spec in CATALOG.values()]
    assert len(names) == len(set(names))


@pytest.mark.parametrize("layout_id", sorted(BASE_LAYOUTS))
def test_boxes_sit_on_the_grid(layout_id: str) -> None:
    """12 columns between 48 px margins, a 24 px gutter: every box starts on a
    column's left edge and ends on a column's right edge (1 px of rounding)."""
    for name, slot in CATALOG[layout_id].slots.items():
        box = slot.box
        assert min(abs(box.x - e) for e in LEFT_EDGES) <= 1, (name, box)
        assert min(abs(box.x + box.w - e) for e in RIGHT_EDGES) <= 1, (name, box)


@pytest.mark.parametrize("layout_id", sorted(BASE_LAYOUTS))
def test_boxes_do_not_overlap(layout_id: str) -> None:
    boxes = [(n, s.box) for n, s in CATALOG[layout_id].slots.items()]
    for i, (a, ba) in enumerate(boxes):
        for b, bb in boxes[i + 1 :]:
            apart = (
                ba.x + ba.w <= bb.x
                or bb.x + bb.w <= ba.x
                or ba.y + ba.h <= bb.y
                or bb.y + bb.h <= ba.y
            )
            assert apart, (layout_id, a, b)


def test_the_title_band_is_the_same_on_content_slides() -> None:
    """The title sits at the same place on every content slide, two lines high."""
    for spec in CATALOG.values():
        if (
            spec.role is LayoutRole.CONTENT
            and spec.title_slot
            and spec.id != "title-subtitle"
        ):
            box = spec.slots[spec.title_slot].box
            assert (box.x, box.y, box.h) == (48, 48, 88), spec.id


@pytest.mark.parametrize("theme", BUILTIN_THEMES)
def test_capacities_are_measured_for_every_counted_slot(theme: str) -> None:
    measured = read_measured_capacities(theme)
    for layout_id, spec in CATALOG.items():
        counted = {n for n, s in spec.slots.items() if s.kind in COUNTED_KINDS}
        assert set(measured.get(layout_id, {})) == counted, layout_id


def test_the_spec_fallback_is_the_smallest_measured_capacity() -> None:
    """A theme with no measurement of its own gets what fits in every built-in one."""
    for layout_id, spec in CATALOG.items():
        for name, slot in spec.slots.items():
            if slot.capacity is None:
                continue
            measured = [
                json.loads(p.read_text())["slots"][name]
                for p in (LAYOUTS_DIR / layout_id / "capacities").glob("*.json")
            ]
            assert slot.capacity == min(measured), (layout_id, name)


def test_an_agenda_entry_holds_any_section_title() -> None:
    """The agenda lists the section titles (structure rule): an entry has room for
    the longest title a section divider takes."""
    for theme in BUILTIN_THEMES:
        measured = read_measured_capacities(theme)
        assert measured["agenda"]["items"] >= measured["section"]["title"], theme

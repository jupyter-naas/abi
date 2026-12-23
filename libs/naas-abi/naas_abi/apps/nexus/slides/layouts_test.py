"""The fourteen base layouts: their specs, templates, PPTX mapping, grid and
capacities."""

from __future__ import annotations

import json
import re

import pytest
from naas_abi.apps.nexus.slides.capacities import read_measured_capacities
from naas_abi.apps.nexus.slides.chrome import (
    COLUMNS,
    PPTX_FOOTER_PLACEHOLDERS,
    TAB_BAR,
    column_x,
    span_width,
    tab_label_box,
)
from naas_abi.apps.nexus.slides.connectors import preset_geometry
from naas_abi.apps.nexus.slides.render import SLIDE_TEMPLATE
from naas_abi.apps.nexus.slides.spec import (
    CANVAS_WIDTH,
    COUNTED_KINDS,
    LAYOUTS_DIR,
    STRUCTURED_KINDS,
    Box,
    LayoutRole,
    load_catalog,
)
from naas_abi.apps.nexus.slides.themes import BUILTIN_THEMES

BASE_LAYOUTS = {
    "cover": LayoutRole.COVER,
    "cover-image": LayoutRole.COVER,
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
    "workflow": LayoutRole.CONTENT,
    "graph": LayoutRole.CONTENT,
    "org-chart": LayoutRole.CONTENT,
    "profile": LayoutRole.CONTENT,
    "closing": LayoutRole.CLOSING,
    "blank": LayoutRole.CONTENT,
}
CATALOG = load_catalog()
# Left edges and right edges of the grid's columns; a picture may also run to the
# slide's edge, which none does today.
LEFT_EDGES = {column_x(i) for i in range(COLUMNS)} | {0}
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
    placed = {n: s for n, s in spec.slots.items() if s.pptx is not None}
    indexes = [slot.pptx.idx for slot in placed.values()]  # type: ignore[union-attr]
    assert len(indexes) == len(set(indexes))
    assert not set(indexes) & set(PPTX_FOOTER_PLACEHOLDERS.values())
    for name, slot in spec.slots.items():
        if slot.pptx is None:
            # Native shapes (structured slots, #2208), a choice, or the tab bar.
            assert (
                slot.kind in STRUCTURED_KINDS
                or slot.kind.value == "choice"
                or slot.shown == "tabs"
            ), name
            continue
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
        if box is None or slot.shown == "tabs":
            continue
        assert min(abs(box.x - e) for e in LEFT_EDGES) <= 1, (name, box)
        assert min(abs(box.x + box.w - e) for e in RIGHT_EDGES) <= 1, (name, box)


@pytest.mark.parametrize("layout_id", sorted(BASE_LAYOUTS))
def test_boxes_do_not_overlap(layout_id: str) -> None:
    boxes = [
        (n, s.box)
        for n, s in CATALOG[layout_id].slots.items()
        if s.box is not None
        and s.shown == "slide"
        # A backdrop picture lies under everything.
        and not (CATALOG[layout_id].backdrop and s.kind.value == "image")
    ]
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
            assert (box.x, box.y, box.h) == (48, 72, 88), spec.id
            # Under the tab bar.
            assert spec.tabs, spec.id


@pytest.mark.parametrize("theme", BUILTIN_THEMES)
def test_capacities_are_measured_for_every_counted_slot(theme: str) -> None:
    measured = read_measured_capacities(theme)
    for layout_id, spec in CATALOG.items():
        counted = {
            n
            for n, s in spec.slots.items()
            if s.kind in COUNTED_KINDS or s.kind in STRUCTURED_KINDS
        }
        assert set(measured.get(layout_id, {})) == counted, layout_id


def test_the_spec_fallback_is_the_smallest_measured_capacity() -> None:
    """A theme with no measurement of its own gets what fits in every built-in one."""
    for layout_id, spec in CATALOG.items():
        files = list((LAYOUTS_DIR / layout_id / "capacities").glob("*.json"))
        for name, slot in spec.slots.items():
            measured = [
                json.loads(p.read_text())["slots"][name]
                for p in files
                if slot.fields or slot.capacity
            ]
            if slot.fields:
                for field, field_spec in slot.fields.items():
                    smallest = min(m[preset][field] for m in measured for preset in m)
                    assert field_spec.capacity == smallest, (layout_id, name, field)
            elif slot.capacity is not None:
                assert slot.capacity == min(measured), (layout_id, name)


def test_an_agenda_entry_holds_any_section_title() -> None:
    """The agenda lists the section titles (structure rule): an entry has room for
    the longest title a section divider takes."""
    for theme in BUILTIN_THEMES:
        measured = read_measured_capacities(theme)
        assert measured["agenda"]["items"] >= measured["section"]["title"], theme


def test_the_tab_bar_tops_the_content_slides_only() -> None:
    with_tabs = {lid for lid, spec in CATALOG.items() if spec.tabs}
    assert with_tabs == {
        "frame",
        "one-column",
        "two-columns",
        "comparison",
        "three-columns",
        "four-cells",
        "text-picture",
        "key-figures",
        "workflow",
        "graph",
        "org-chart",
        "profile",
    }
    for spec in CATALOG.values():
        if spec.tabs:
            for slot in spec.slots.values():
                if slot.box is not None:
                    assert slot.box.y >= TAB_BAR.y + TAB_BAR.h, spec.id


def test_a_section_has_a_tab_label_and_no_number_slot() -> None:
    section = CATALOG["section"]
    assert "number" not in section.slots
    label = section.slots["tab_label"]
    assert label.shown == "tabs" and label.pptx is None
    assert label.box == tab_label_box(0)


@pytest.mark.parametrize("layout_id", ["workflow", "graph", "org-chart", "profile"])
def test_presets_place_every_item_inside_the_area(layout_id: str) -> None:
    """Fixed presets, by count or shape: every box inside the slot's area and apart
    from the others; their links declared for #2208."""
    spec = CATALOG[layout_id]
    geometry = preset_geometry(spec)
    for name, slot in spec.slots.items():
        if slot.kind not in STRUCTURED_KINDS:
            continue
        area = slot.box
        assert area is not None
        for preset in slot.presets:
            boxes = list(preset.boxes.values())
            for b in boxes:
                assert area.x <= b.x and b.x + b.w <= area.x + area.w, (preset.id, b)
                assert area.y <= b.y and b.y + b.h <= area.y + area.h, (preset.id, b)
            for i, a in enumerate(boxes):
                for b in boxes[i + 1 :]:
                    apart = (
                        a.x + a.w <= b.x
                        or b.x + b.w <= a.x
                        or a.y + a.h <= b.y
                        or b.y + b.h <= a.y
                    )
                    assert apart, (preset.id, a, b)
            for link in geometry[name][preset.id]["links"]:
                assert len(link["points"]) >= 2


def test_display_titles_hold_two_lines() -> None:
    """The cover's, a section's and the closing slide's titles are set large on two
    lines at most."""
    for layout_id in ("cover", "cover-image", "section", "closing"):
        assert CATALOG[layout_id].slots["title"].box.h <= 136, layout_id  # type: ignore[union-attr]


@pytest.mark.parametrize("theme_id", BUILTIN_THEMES)
def test_text_on_a_picture_reads_on_any_picture(theme_id: str) -> None:
    """cover-image: the scrim is always dark (the darker of ink and background), the
    text the lighter; the text sits where the scrim is opaque, and there it reads at
    4.5:1 (3:1 for the display title) on a white and on a black picture."""
    from naas_abi.apps.nexus.slides.chrome import (
        FOOTER,
        SCRIM_TEXT_TOP,
        scrim_alpha,
        scrim_colours,
        scrim_contrast,
        scrim_stops,
    )
    from naas_abi.apps.nexus.slides.theme.color import luminance
    from naas_abi.apps.nexus.slides.themes import as_theme

    theme = as_theme(theme_id)
    spec = CATALOG["cover-image"]
    assert spec.backdrop and spec.slots["picture"].box == Box(x=0, y=0, w=1280, h=720)
    for name in ("title", "subtitle", "date"):
        assert spec.slots[name].box.y >= SCRIM_TEXT_TOP, name  # type: ignore[union-attr]
    assert FOOTER.y >= SCRIM_TEXT_TOP
    scrim, text = scrim_colours(theme)
    assert luminance(scrim) < luminance(text)
    alpha = scrim_alpha(theme)
    assert scrim_contrast(theme, alpha) >= 4.5
    assert scrim_alpha(theme, 3.0) <= alpha
    assert scrim_stops(theme)[1:] == [(SCRIM_TEXT_TOP / 720, alpha), (1.0, alpha)]

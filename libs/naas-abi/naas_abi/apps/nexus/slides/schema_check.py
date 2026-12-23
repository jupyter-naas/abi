"""Level 1: a deck against its schema, on every tool call and every write.

The strict model of ``deck.py`` (layouts, slots, value types, item counts, Markdown
subset), then the capacities: what a reader would see of each value, counted in
characters, against what fits in its slot for the deck's theme.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from naas_abi.apps.nexus.slides.capacities import Capacities
from naas_abi.apps.nexus.slides.graph import slide_id_of
from naas_abi.apps.nexus.slides.markdown import plain_text
from naas_abi.apps.nexus.slides.report import Violation, violation
from naas_abi.apps.nexus.slides.spec import (
    STRUCTURED_KINDS,
    LayoutCatalog,
    LayoutSpec,
    SlotKind,
    tree_nodes,
)
from pydantic import BaseModel, ValidationError
from pydantic_core import ErrorDetails


def schema_violations(
    data: Mapping[str, Any],
    model: type[BaseModel],
    catalog: LayoutCatalog,
    capacities: Capacities,
) -> list[Violation]:
    found = _duplicate_ids(data)
    try:
        deck = model.model_validate(data)
    except ValidationError as error:
        return found + [
            _from_error(data, e) for e in error.errors() if e["type"] != "duplicate_id"
        ]
    return found + _capacity_violations(deck.model_dump(), catalog, capacities)


def _duplicate_ids(data: Mapping[str, Any]) -> list[Violation]:
    slides = data.get("slides")
    found, seen = [], set()
    for slide in slides if isinstance(slides, list) else []:
        identifier = slide.get("id") if isinstance(slide, Mapping) else None
        if isinstance(identifier, str) and identifier in seen:
            found.append(
                violation(
                    "schema",
                    "duplicate-id",
                    "another slide has this id",
                    slide=identifier,
                )
            )
        seen.add(identifier)
    return found


def _from_error(data: Mapping[str, Any], error: ErrorDetails) -> Violation:
    loc, kind, message = error["loc"], error["type"], error["msg"]
    if len(loc) < 2 or loc[0] != "slides" or not isinstance(loc[1], int):
        field = ".".join(str(part) for part in loc) or "deck"
        return violation("schema", "format", f"{field}: {message}")
    slide = slide_id_of(data, loc[1])
    if (
        kind in ("union_tag_invalid", "union_tag_not_found")
        or loc[2:] == ("layout",)
        or (kind == "literal_error" and len(loc) <= 3)
    ):
        raw = data["slides"][loc[1]]
        layout = raw.get("layout") if isinstance(raw, Mapping) else None
        if layout is None:
            return violation(
                "schema", "unknown-layout", "the slide has no layout", slide=slide
            )
        return violation(
            "schema",
            "unknown-layout",
            f'unknown layout "{layout}"',
            slide=slide,
            actual=str(layout),
        )
    if len(loc) < 5 or loc[3] != "slots":
        field = ".".join(str(part) for part in loc[3:]) or "slide"
        return violation("schema", "format", f"{field}: {message}", slide=slide)
    layout, slot = str(loc[2]), str(loc[4])
    item = loc[5] + 1 if len(loc) > 5 and isinstance(loc[5], int) else None
    context = error.get("ctx") or {}
    if kind == "missing":
        return violation(
            "schema", "required", f"required by layout {layout}", slide=slide, slot=slot
        )
    if kind == "extra_forbidden":
        return violation(
            "schema",
            "unknown-slot",
            f"layout {layout} has no slot {slot}",
            slide=slide,
            slot=slot,
        )
    if kind in ("too_short", "too_long") and item is None:
        limit, actual = (
            context.get("min_length" if kind == "too_short" else "max_length"),
            context.get("actual_length"),
        )
        bound = "at least" if kind == "too_short" else "at most"
        return violation(
            "schema",
            "min-items" if kind == "too_short" else "max-items",
            f"{actual} items, {bound} {limit}",
            slide=slide,
            slot=slot,
            limit=limit,
            actual=actual,
        )
    rule = "markdown" if kind == "markdown" else "type"
    return violation("schema", rule, message, slide=slide, slot=slot, item=item)


def _capacity_violations(
    deck: Mapping[str, Any], catalog: LayoutCatalog, capacities: Capacities
) -> list[Violation]:
    found = []
    for slide in deck["slides"]:
        spec = catalog[slide["layout"]]
        for name, value in slide["slots"].items():
            if value is not None and spec.slots[name].kind in STRUCTURED_KINDS:
                found += structured_violations("schema", slide, spec, name, capacities)
                continue
            capacity = capacities.of(spec.id, name)
            if value is None or capacity is None:
                continue
            kind = spec.slots[name].kind
            if kind is SlotKind.TABLE:
                items = [
                    max((len(plain_text(c)) for c in row), default=0) for row in value
                ]
            elif kind is SlotKind.BULLETS:
                items = [len(plain_text(entry)) for entry in value]
            else:
                items = [len(plain_text(value))]
            listed = kind in (SlotKind.TABLE, SlotKind.BULLETS)
            for position, length in enumerate(items):
                if length > capacity:
                    found.append(
                        violation(
                            "schema",
                            "capacity",
                            f"{length} characters, capacity {capacity}",
                            slide=slide["id"],
                            slot=name,
                            item=position + 1 if listed else None,
                            limit=capacity,
                            actual=length,
                        )
                    )
    return found


def chosen(slide: Mapping[str, Any], spec: LayoutSpec, name: str) -> str | None:
    """The value of the choice a structured slot is arranged by, else its default."""
    by = spec.slots[name].arranged_by
    if by is None:
        return None
    value = (slide.get("slots") or {}).get(by)
    return str(value) if value else spec.slots[by].choices[0]


def placed_items(value: Any) -> list[tuple[str, Mapping[str, Any]]]:
    """A structured value's items or people, with their preset keys (``1``, ``1.2``)."""
    if isinstance(value, list):
        return [
            (str(i), item)
            for i, item in enumerate(value, start=1)
            if isinstance(item, Mapping)
        ]
    if isinstance(value, Mapping):
        return tree_nodes(value)
    return []


def structured_violations(
    level: str,
    slide: Mapping[str, Any],
    spec: LayoutSpec,
    name: str,
    capacities: Capacities,
) -> list[Violation]:
    """No preset for the value (refused with the shapes the layout has), or a field
    over its capacity in the value's preset."""
    slot = spec.slots[name]
    value = (slide.get("slots") or {}).get(name)
    preset = slot.preset_for(value, chosen(slide, spec, name))
    if preset is None:
        nodes = placed_items(value)
        what = (
            f"{len(nodes)} people"
            if slot.kind is SlotKind.TREE
            else f"{len(nodes)} items"
        )
        return [
            violation(
                level,  # type: ignore[arg-type]
                "arrangement",
                f"no arrangement of layout {spec.id} places {what} here: it places "
                f"{slot.presets_named()}",
                slide=slide.get("id"),
                slot=name,
                actual=len(nodes),
            )
        ]
    found = []
    for position, (key, item) in enumerate(placed_items(value), start=1):
        for field_name in slot.fields or {}:
            text = item.get(field_name)
            if not isinstance(text, str):
                continue
            capacity = capacities.field(spec.id, name, preset.id, field_name)
            length = len(plain_text(text))
            if capacity is not None and length > capacity:
                box = f"box {key}, " if slot.kind is SlotKind.TREE else ""
                found.append(
                    violation(
                        level,  # type: ignore[arg-type]
                        "capacity",
                        f"{box}field {field_name}: {length} characters, capacity "
                        f"{capacity}",
                        slide=slide.get("id"),
                        slot=name,
                        item=position,
                        limit=capacity,
                        actual=length,
                    )
                )
    return found

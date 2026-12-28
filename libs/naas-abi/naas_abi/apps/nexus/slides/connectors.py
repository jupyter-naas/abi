"""The links a structured layout draws between its boxes, as polylines on the canvas.

    preset_geometry(spec)    # {slot: {preset: {"boxes": {...}, "links": [...]}}}

One function places every connector, for the HTML render (an inline SVG) and for the
PPTX (#2208: native connectors, same points). A preset declares its boxes and, for
items, which boxes it links; a tree links each person to its parent.

- ``elbow`` (a tree): down from the parent's bottom centre to half-way, across, down to
  the child's top centre;
- ``straight`` (items): between the facing edges of the two boxes, horizontal when they
  share a row, vertical when they share a column, else from centre to centre cut at
  both edges. A workflow's links have an arrowhead at their end.
"""

from __future__ import annotations

from typing import Any

from naas_abi.apps.nexus.slides.spec import (
    STRUCTURED_KINDS,
    Box,
    LayoutSpec,
    PresetSpec,
    SlotKind,
)

Point = tuple[float, float]


def links_of(preset: PresetSpec) -> list[tuple[str, str]]:
    if preset.children is None:
        return list(preset.links)
    links = []
    for key in preset.box_keys():
        if key == "root":
            continue
        parent = "root" if "." not in key else key.split(".")[0]
        links.append((parent, key))
    return links


def _centre(box: Box) -> Point:
    return (box.x + box.w / 2, box.y + box.h / 2)


def _edge(box: Box, towards: Point) -> Point:
    """Where the line from the box's centre to ``towards`` leaves the box."""
    cx, cy = _centre(box)
    dx, dy = towards[0] - cx, towards[1] - cy
    if dx == 0 and dy == 0:
        return (cx, cy)
    scale = min(
        (box.w / 2) / abs(dx) if dx else float("inf"),
        (box.h / 2) / abs(dy) if dy else float("inf"),
    )
    return (cx + dx * scale, cy + dy * scale)


def link_points(a: Box, b: Box, style: str) -> list[Point]:
    if style == "elbow":
        start = (a.x + a.w / 2, a.y + a.h)
        end = (b.x + b.w / 2, b.y)
        middle = (start[1] + end[1]) / 2
        return [start, (start[0], middle), (end[0], middle), end]
    overlap_y = min(a.y + a.h, b.y + b.h) - max(a.y, b.y)
    overlap_x = min(a.x + a.w, b.x + b.w) - max(a.x, b.x)
    if overlap_y > 0:  # one row
        y = max(a.y, b.y) + overlap_y / 2
        return [(a.x + a.w, y), (b.x, y)] if a.x < b.x else [(a.x, y), (b.x + b.w, y)]
    if overlap_x > 0:  # one column
        x = max(a.x, b.x) + overlap_x / 2
        return [(x, a.y + a.h), (x, b.y)] if a.y < b.y else [(x, a.y), (x, b.y + b.h)]
    return [_edge(a, _centre(b)), _edge(b, _centre(a))]


def preset_links(preset: PresetSpec, kind: SlotKind) -> list[dict[str, Any]]:
    style = "elbow" if kind is SlotKind.TREE else "straight"
    return [
        {
            "from": a,
            "to": b,
            "points": link_points(preset.boxes[a], preset.boxes[b], style),
        }
        for a, b in links_of(preset)
    ]


def preset_geometry(spec: LayoutSpec) -> dict[str, dict[str, Any]]:
    """Each structured slot's presets: their boxes and their links' points, in canvas
    pixels. What #2208 draws as native shapes and connectors."""
    out: dict[str, dict[str, Any]] = {}
    for name, slot in spec.slots.items():
        if slot.kind not in STRUCTURED_KINDS:
            continue
        out[name] = {
            preset.id: {
                "boxes": {k: box.model_dump() for k, box in preset.boxes.items()},
                "links": preset_links(preset, slot.kind),
            }
            for preset in slot.presets
        }
    return out

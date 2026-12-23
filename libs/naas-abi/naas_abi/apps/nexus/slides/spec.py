"""The layout spec: one authored file per layout, ``layouts/<id>/layout.yaml``.

A layout places fixed boxes on the 1280×720 canvas. Each box is a slot: what kind of
content it takes, whether the slide must fill it, how many items it holds, how many
characters fit in it, and which placeholder of the PowerPoint master carries it. The
Pydantic models of ``deck.json``, its JSON Schema, the SHACL structure shapes and the
layout individuals are generated from these files (``generate.py``).

Decision: docs/adr/20261222_nexus_slides_deck_contract.md.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from enum import Enum
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

CANVAS_WIDTH = 1280
CANVAS_HEIGHT = 720
LAYOUTS_DIR = Path(__file__).resolve().parent / "layouts"
LAYOUT_FILE = "layout.yaml"

LAYOUT_ID_PATTERN = r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$"
SLOT_NAME_PATTERN = r"^[a-z][a-z0-9_]*$"


class SlotKind(str, Enum):
    """What a slot takes. The kind fixes the value's type in ``deck.json``."""

    TITLE = "title"
    SUBTITLE = "subtitle"
    LEAD = "lead"
    HEADING = "heading"
    TEXT = "text"
    BULLETS = "bullets"
    IMAGE = "image"
    FIGURE = "figure"
    CAPTION = "caption"
    TABLE = "table"
    # Structured: a list of items with named fields, a tree of boxes, one of a set.
    ITEMS = "items"
    TREE = "tree"
    CHOICE = "choice"


# One line of inline Markdown (bold, italic, links).
INLINE_KINDS = frozenset(
    {
        SlotKind.TITLE,
        SlotKind.SUBTITLE,
        SlotKind.LEAD,
        SlotKind.HEADING,
        SlotKind.FIGURE,
        SlotKind.CAPTION,
    }
)
# Several items: bullets are strings, a table's items are its rows.
LIST_KINDS = frozenset({SlotKind.BULLETS, SlotKind.TABLE})
# Kinds whose characters are counted against a capacity (per item for list kinds).
COUNTED_KINDS = INLINE_KINDS | {SlotKind.TEXT} | LIST_KINDS
# Kinds whose value is placed by a preset of the layout, its fields counted one by one.
STRUCTURED_KINDS = frozenset({SlotKind.ITEMS, SlotKind.TREE})
# What a field of an item or a box takes: one line of inline Markdown.
FIELD_KINDS = frozenset({SlotKind.HEADING, SlotKind.CAPTION, SlotKind.SUBTITLE})
# Where a slot shows: in its own box on its slide, or in the tab bar of the content
# slides (a section's tab label).
SlotShown = Literal["slide", "tabs"]
PRESET_ID_PATTERN = r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$"


class LayoutRole(str, Enum):
    """The part a layout plays in a deck, read by the deck-level structure rules."""

    COVER = "cover"
    AGENDA = "agenda"
    SECTION = "section"
    CONTENT = "content"
    CLOSING = "closing"


# OOXML ST_PlaceholderType values a slot can map to.
PptxPlaceholderType = Literal[
    "title", "ctrTitle", "subTitle", "body", "pic", "tbl", "chart", "obj", "media"
]


class Box(BaseModel):
    """A rectangle on the canvas, in CSS pixels."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    x: int = Field(ge=0)
    y: int = Field(ge=0)
    w: int = Field(gt=0)
    h: int = Field(gt=0)

    @model_validator(mode="after")
    def _inside_canvas(self) -> Box:
        if self.x + self.w > CANVAS_WIDTH or self.y + self.h > CANVAS_HEIGHT:
            raise ValueError(f"box leaves the {CANVAS_WIDTH}×{CANVAS_HEIGHT} canvas")
        return self


class PptxPlaceholder(BaseModel):
    """The placeholder of the PowerPoint slide layout that carries the slot."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    type: PptxPlaceholderType
    idx: int = Field(ge=0)


class FieldSpec(BaseModel):
    """One field of an item (a workflow step's label) or of a box (a person's name)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: SlotKind
    required: bool = False
    # Characters that fit, the fallback of every preset; measured per preset wins.
    capacity: int = Field(ge=1)
    # Its height in the item's box, in lines of its kind's type.
    lines: int = Field(default=1, ge=1, le=8)
    description: str = ""

    @model_validator(mode="after")
    def _inline(self) -> FieldSpec:
        if self.kind not in FIELD_KINDS:
            raise ValueError(
                f"a field is one line: {self.kind.value} is not a field kind"
            )
        return self


class PresetSpec(BaseModel):
    """A fixed arrangement of a structured slot: the box of each item (``"1"``,
    ``"2"``…) or of each person of a tree (``"root"``, ``"1"``, ``"1.2"``…), and the
    links the layout draws between them. A value takes the preset of its count (items)
    or of its shape (a tree), and of its arrangement when the layout has a choice."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=PRESET_ID_PATTERN)
    arrangement: str | None = None
    # Items: how many the preset places.
    count: int | None = Field(default=None, ge=1)
    # A tree: the root's children, and at most this many under each of them.
    children: int | None = Field(default=None, ge=1)
    grandchildren: int | None = Field(default=None, ge=0)
    boxes: dict[str, Box]
    # Items: which boxes the layout links, in that direction. A tree links each person
    # to its parent.
    links: tuple[tuple[str, str], ...] = ()

    def box_keys(self) -> list[str]:
        if self.count is not None:
            return [str(i) for i in range(1, self.count + 1)]
        keys = ["root"]
        for child in range(1, (self.children or 0) + 1):
            keys.append(str(child))
            keys += [f"{child}.{g}" for g in range(1, (self.grandchildren or 0) + 1)]
        return keys

    @model_validator(mode="after")
    def _consistent(self) -> PresetSpec:
        if (self.count is None) == (self.children is None):
            raise ValueError("a preset serves a count of items or a tree shape")
        if set(self.boxes) != set(self.box_keys()):
            raise ValueError(
                f"preset {self.id}: boxes {sorted(self.boxes)} != {self.box_keys()}"
            )
        for a, b in self.links:
            if a not in self.boxes or b not in self.boxes:
                raise ValueError(f"preset {self.id}: link {a}->{b} names no box")
        return self


def tree_nodes(value: Mapping[str, Any]) -> list[tuple[str, Mapping[str, Any]]]:
    """A tree's people, root first then each child followed by its own children:
    their keys (``root``, ``1``, ``1.1``) and values."""
    nodes: list[tuple[str, Mapping[str, Any]]] = [("root", value)]
    for c, child in enumerate(value.get("children") or [], start=1):
        if isinstance(child, Mapping):
            nodes.append((str(c), child))
            for g, grand in enumerate(child.get("children") or [], start=1):
                if isinstance(grand, Mapping):
                    nodes.append((f"{c}.{g}", grand))
    return nodes


class SlotSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: SlotKind
    required: bool = False
    min_items: int | None = Field(default=None, ge=0)
    max_items: int | None = Field(default=None, ge=1)
    # Characters that fit, per item for bullets and per cell for tables. The value
    # here is the fallback; a theme's measured value wins (``capacities.py``).
    capacity: int | None = Field(default=None, ge=1)
    # The slot's box on the canvas: for a structured slot, the area its presets fill;
    # for a slot shown in the tab bar, the first tab's label (for the record).
    box: Box | None = None
    # The placeholder that carries it; none for a structured slot (native shapes,
    # #2208), a choice or a slot shown in the tab bar.
    pptx: PptxPlaceholder | None = None
    shown: SlotShown = "slide"
    # Structured slots: the fields of an item or box, and the presets that place them.
    fields: dict[str, FieldSpec] | None = None
    presets: tuple[PresetSpec, ...] = ()
    # A choice: its values, the first the default.
    choices: tuple[str, ...] = ()
    # A structured slot whose preset follows a choice slot of the layout.
    arranged_by: str | None = None
    description: str = ""

    @model_validator(mode="after")
    def _consistent(self) -> SlotSpec:
        self._check_placement()
        if self.kind in STRUCTURED_KINDS:
            self._check_structured()
            return self
        if self.fields or self.presets:
            raise ValueError(f"a {self.kind.value} slot has no fields or presets")
        if self.kind is SlotKind.CHOICE:
            if not self.choices:
                raise ValueError("a choice slot needs choices")
            if self.capacity is not None or self.max_items is not None:
                raise ValueError("a choice slot has no capacity and no items")
            return self
        if self.choices:
            raise ValueError(f"a {self.kind.value} slot has no choices")
        if self.kind in LIST_KINDS:
            if self.max_items is None:
                raise ValueError(f"a {self.kind.value} slot needs max_items")
            if (self.min_items or 0) > self.max_items:
                raise ValueError("min_items is above max_items")
        elif self.min_items is not None or self.max_items is not None:
            raise ValueError(f"a {self.kind.value} slot has no items")
        if self.kind in COUNTED_KINDS and self.capacity is None:
            raise ValueError(f"a {self.kind.value} slot needs a capacity")
        if self.kind not in COUNTED_KINDS and self.capacity is not None:
            raise ValueError(f"a {self.kind.value} slot has no capacity")
        return self

    def _check_placement(self) -> None:
        drawn = self.kind is not SlotKind.CHOICE
        if drawn and self.box is None:
            raise ValueError(f"a {self.kind.value} slot needs a box")
        native = self.kind in STRUCTURED_KINDS or self.kind is SlotKind.CHOICE
        if self.shown == "tabs" or native:
            if self.pptx is not None:
                raise ValueError("this slot is drawn as shapes, not a placeholder")
        elif self.pptx is None:
            raise ValueError(f"a {self.kind.value} slot needs a pptx placeholder")

    def _check_structured(self) -> None:
        if not self.fields:
            raise ValueError(f"a {self.kind.value} slot needs fields")
        if not self.presets or self.capacity is not None:
            raise ValueError(f"a {self.kind.value} slot needs presets and no capacity")
        ids = [p.id for p in self.presets]
        if len(set(ids)) != len(ids):
            raise ValueError("two presets share an id")
        if self.kind is SlotKind.ITEMS:
            if self.max_items is None or any(p.count is None for p in self.presets):
                raise ValueError("an items slot needs max_items and presets by count")
            counts = {p.count for p in self.presets}
            low = self.min_items or 1
            if any(c < low or c > self.max_items for c in counts):  # type: ignore[operator]
                raise ValueError("a preset's count is outside min_items..max_items")
        elif any(p.children is None for p in self.presets):
            raise ValueError("a tree slot needs presets by shape")

    def preset_for(self, value: Any, choice: str | None = None) -> PresetSpec | None:
        """The preset that places ``value``, or None when no preset does: an items
        slot by its count (and the layout's choice), a tree by its shape."""
        if self.kind is SlotKind.ITEMS and isinstance(value, list):
            for preset in self.presets:
                if preset.count == len(value) and (
                    preset.arrangement is None or preset.arrangement == choice
                ):
                    return preset
            return None
        if self.kind is SlotKind.TREE and isinstance(value, Mapping):
            children = [
                c for c in value.get("children") or [] if isinstance(c, Mapping)
            ]
            deepest = max((len(c.get("children") or []) for c in children), default=0)
            fits = [
                p
                for p in self.presets
                if p.children == len(children) and (p.grandchildren or 0) >= deepest
            ]
            return min(fits, key=lambda p: p.grandchildren or 0) if fits else None
        return None

    def presets_named(self) -> str:
        """The shapes the presets take, said for a person: what a refusal suggests."""
        if self.kind is SlotKind.ITEMS:
            groups: dict[str | None, list[int]] = {}
            for p in self.presets:
                groups.setdefault(p.arrangement, []).append(p.count or 0)

            def said(counts: list[int]) -> str:
                counts = sorted(counts)
                if counts == list(range(counts[0], counts[-1] + 1)) and len(counts) > 2:
                    return f"{counts[0]} to {counts[-1]} items"
                return " or ".join(str(c) for c in counts) + " items"

            return "; ".join(
                f"{arrangement}: {said(counts)}" if arrangement else said(counts)
                for arrangement, counts in groups.items()
            )
        shapes = sorted(
            {(p.children, p.grandchildren or 0) for p in self.presets}, key=lambda s: s
        )
        said = [
            f"{c} under the root" + (f", at most {g} under each" if g else "")
            for c, g in shapes
        ]
        return "; ".join(said)

    @property
    def min_count(self) -> int:
        """Fewest items the slide must give (0 for an optional slot)."""
        if self.kind in LIST_KINDS or self.kind is SlotKind.ITEMS:
            floor = self.min_items or 0
            return max(floor, 1) if self.required else floor
        return 1 if self.required else 0


class LayoutSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=LAYOUT_ID_PATTERN)
    name: str = Field(min_length=1)
    description: str = ""
    role: LayoutRole = LayoutRole.CONTENT
    # Name of the slide layout in the PowerPoint master.
    pptx_layout: str = Field(min_length=1)
    # Whether the master's tab bar (the deck's sections) tops its slides.
    tabs: bool = False
    # Whether its picture covers the whole slide under the ink scrim of the chrome
    # (``chrome.SCRIM``): its text is set in the background colour.
    backdrop: bool = False
    # In reading order: the order of the HTML render and of the PPTX placeholders.
    slots: dict[str, SlotSpec]

    @model_validator(mode="after")
    def _consistent(self) -> LayoutSpec:
        for name in self.slots:
            if not re.match(SLOT_NAME_PATTERN, name):
                raise ValueError(f"slot name {name!r} is not snake_case")
        indexes = [slot.pptx.idx for slot in self.slots.values() if slot.pptx]
        if len(set(indexes)) != len(indexes):
            raise ValueError("two slots share a PPTX placeholder idx")
        if len(self.slots_of(SlotKind.TITLE)) > 1:
            raise ValueError("a layout has at most one title slot")
        if self.role is LayoutRole.AGENDA and len(self.slots_of(SlotKind.BULLETS)) != 1:
            raise ValueError(
                "an agenda layout has exactly one bullets slot, its entries"
            )
        if self.role is LayoutRole.SECTION and self.title_slot is None:
            raise ValueError("a section layout has a title slot")
        for name, slot in self.slots.items():
            if slot.arranged_by is not None:
                choice = self.slots.get(slot.arranged_by)
                if choice is None or choice.kind is not SlotKind.CHOICE:
                    raise ValueError(
                        f"{name} is arranged by {slot.arranged_by}, not a choice"
                    )
                wanted = {p.arrangement for p in slot.presets}
                if wanted != set(choice.choices):
                    raise ValueError(
                        f"{name}'s presets do not cover {slot.arranged_by}"
                    )
        return self

    def slots_of(self, kind: SlotKind) -> list[str]:
        return [name for name, slot in self.slots.items() if slot.kind is kind]

    @property
    def title_slot(self) -> str | None:
        """The slot whose value is the slide's title, if the layout has one."""
        titles = self.slots_of(SlotKind.TITLE)
        return titles[0] if titles else None

    @property
    def entries_slot(self) -> str | None:
        """An agenda's entries: its bullets slot."""
        if self.role is not LayoutRole.AGENDA:
            return None
        return self.slots_of(SlotKind.BULLETS)[0]


class LayoutCatalog(Mapping[str, LayoutSpec]):
    """The layouts a deck may use, by id."""

    def __init__(self, specs: Mapping[str, LayoutSpec] | list[LayoutSpec]) -> None:
        items = list(specs.values()) if isinstance(specs, Mapping) else list(specs)
        self._specs = {spec.id: spec for spec in sorted(items, key=lambda s: s.id)}
        if len(self._specs) != len(items):
            raise ValueError("two layouts share an id")

    def __getitem__(self, layout_id: str) -> LayoutSpec:
        return self._specs[layout_id]

    def __iter__(self) -> Iterator[str]:
        return iter(self._specs)

    def __len__(self) -> int:
        return len(self._specs)

    def with_role(self, role: LayoutRole) -> list[LayoutSpec]:
        return [spec for spec in self._specs.values() if spec.role is role]


def read_layout(path: Path) -> LayoutSpec:
    """One layout spec; its folder's name is its id."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    spec = LayoutSpec.model_validate(data)
    if spec.id != path.parent.name:
        raise ValueError(f"{path}: id {spec.id!r} differs from its folder's name")
    return spec


def load_catalog(directory: Path = LAYOUTS_DIR) -> LayoutCatalog:
    """Every ``<directory>/<id>/layout.yaml``."""
    return LayoutCatalog(
        [read_layout(path) for path in sorted(directory.glob(f"*/{LAYOUT_FILE}"))]
    )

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
from typing import Literal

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


class SlotSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: SlotKind
    required: bool = False
    min_items: int | None = Field(default=None, ge=0)
    max_items: int | None = Field(default=None, ge=1)
    # Characters that fit, per item for bullets and per cell for tables. The value
    # here is the fallback; a theme's measured value wins (``capacities.py``).
    capacity: int | None = Field(default=None, ge=1)
    box: Box
    pptx: PptxPlaceholder
    description: str = ""

    @model_validator(mode="after")
    def _consistent(self) -> SlotSpec:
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

    @property
    def min_count(self) -> int:
        """Fewest items the slide must give (0 for an optional slot)."""
        if self.kind in LIST_KINDS:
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
    # In reading order: the order of the HTML render and of the PPTX placeholders.
    slots: dict[str, SlotSpec]

    @model_validator(mode="after")
    def _consistent(self) -> LayoutSpec:
        for name in self.slots:
            if not re.match(SLOT_NAME_PATTERN, name):
                raise ValueError(f"slot name {name!r} is not snake_case")
        indexes = [slot.pptx.idx for slot in self.slots.values()]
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

"""``deck.json``: the source of truth of a deck.

    {"version": 1, "theme": "<theme>", "slides": [
        {"id": "s1", "layout": "cover", "slots": {"title": "Q3 review"}, "notes": "…"}
    ]}

A slide is a layout and the values of its slots, nothing else: no HTML, no CSS, no
position. Its id is stable: moving, editing or changing its layout keeps it.

``DeckDocument`` reads any deck whatever its layouts. ``deck_model`` builds, from the
layout specs, the strict model a deck is checked against: each layout's slots with
their value types, required slots and item counts, and nothing else (unknown slots
and layouts are refused). Its JSON Schema is ``deck_json_schema``.

Slot values by kind: title, subtitle, lead, figure and caption take one line of inline
Markdown; text takes paragraphs and bullets; bullets take a list of inline items; an
image takes ``{"src": <drive path>, "alt": <text>}``; a table takes rows of cells.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal, Union

from naas_abi.apps.nexus.slides.capacities import Capacities, resolve_capacities
from naas_abi.apps.nexus.slides.markdown import MarkdownError, check_block, check_inline
from naas_abi.apps.nexus.slides.spec import (
    CANVAS_HEIGHT,
    CANVAS_WIDTH,
    STRUCTURED_KINDS,
    FieldSpec,
    LayoutCatalog,
    LayoutSpec,
    SlotKind,
    SlotSpec,
)
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    create_model,
    model_validator,
)
from pydantic_core import PydanticCustomError

DECK_FORMAT_VERSION = 1
SLIDE_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$"
THEME_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$"


def _inline(value: str) -> str:
    try:
        check_inline(value)
    except MarkdownError as error:
        raise PydanticCustomError("markdown", str(error)) from None
    return value


def _block(value: str) -> str:
    try:
        check_block(value)
    except MarkdownError as error:
        raise PydanticCustomError("markdown", str(error)) from None
    return value


def _drive_path(value: str) -> str:
    """Images live in the workspace drive (``operations/slides/<deck>/assets/…``) and
    the render is sealed: a relative drive path, never a URL."""
    parts = value.split("/")
    if (
        not value
        or ":" in value
        or value.startswith("/")
        or "\\" in value
        or ".." in parts
    ):
        raise PydanticCustomError(
            "drive_path",
            "the image source must be a path in the workspace drive, not a URL",
        )
    return value


InlineMarkdown = Annotated[str, AfterValidator(_inline)]
BlockMarkdown = Annotated[str, AfterValidator(_block)]
DrivePath = Annotated[str, AfterValidator(_drive_path)]
SlideId = Annotated[str, Field(pattern=SLIDE_ID_PATTERN)]
ThemeId = Annotated[str, Field(pattern=THEME_ID_PATTERN)]


class ImageValue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    src: DrivePath
    # Required by the structure shapes, not here: a draft may still lack it.
    alt: str = ""


class _SlideBase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: SlideId
    notes: str | None = None


class _DeckBase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Literal[1]
    theme: ThemeId

    @model_validator(mode="after")
    def _unique_slide_ids(self) -> _DeckBase:
        seen: set[str] = set()
        for slide in getattr(self, "slides", []):
            if slide.id in seen:
                raise PydanticCustomError(
                    "duplicate_id", "slide id {id} is used twice", {"id": slide.id}
                )
            seen.add(slide.id)
        return self


class DeckSlide(_SlideBase):
    layout: str
    slots: dict[str, Any] = Field(default_factory=dict)


class DeckDocument(_DeckBase):
    """Any deck, whatever its layouts: a typed read of ``deck.json``, not a check."""

    slides: list[DeckSlide] = Field(default_factory=list)


def _field_type(field: FieldSpec, capacity: int | None) -> tuple[Any, Any]:
    extra: dict[str, Any] = {"x-kind": field.kind.value}
    description = field.description or field.kind.value
    if capacity is not None:
        extra["x-capacity"] = capacity
        description += f" (at most {capacity} characters in the tightest arrangement)"
    documented = {"description": description, "json_schema_extra": extra}
    if field.required:
        return (InlineMarkdown, Field(**documented))
    return (InlineMarkdown | None, Field(default=None, **documented))


def _structured_type(
    spec: LayoutSpec, name: str, slot: SlotSpec, capacities: Capacities
) -> Any:
    """An items slot: a list of items with the slot's fields. A tree: a person with
    the fields, and children, at most two levels down."""
    fields = {
        field_name: _field_type(
            field, capacities.smallest_field(spec.id, name, field_name)
        )
        for field_name, field in (slot.fields or {}).items()
    }
    base = f"{_class_name(spec.id)}{_class_name(name.replace('_', '-'))}"
    config = ConfigDict(extra="forbid")
    if slot.kind is SlotKind.ITEMS:
        item = create_model(f"{base}Item", __config__=config, **fields)  # type: ignore[call-overload]
        return list[item]  # type: ignore[valid-type]
    deepest = max((p.grandchildren or 0) for p in slot.presets)
    widest = max((p.children or 0) for p in slot.presets)
    narrowest = min((p.children or 0) for p in slot.presets)
    leaf = create_model(f"{base}Leaf", __config__=config, **fields)  # type: ignore[call-overload]
    child = create_model(  # type: ignore[call-overload]
        f"{base}Child",
        __config__=config,
        children=(
            Annotated[list[leaf], Field(max_length=deepest)] | None,  # type: ignore[valid-type]
            Field(default=None),
        ),
        **fields,
    )
    return create_model(  # type: ignore[call-overload]
        f"{base}Root",
        __config__=config,
        children=(
            Annotated[list[child], Field(min_length=narrowest, max_length=widest)],  # type: ignore[valid-type]
            ...,
        ),
        **fields,
    )


def _value_type(slot: SlotSpec) -> Any:
    if slot.kind is SlotKind.CHOICE:
        return Literal[slot.choices]  # type: ignore[valid-type]
    if slot.kind is SlotKind.IMAGE:
        return ImageValue
    if slot.kind is SlotKind.TEXT:
        return BlockMarkdown
    if slot.kind is SlotKind.BULLETS:
        return list[InlineMarkdown]
    if slot.kind is SlotKind.TABLE:
        return list[list[InlineMarkdown]]
    return InlineMarkdown


def _slot_field(
    slot: SlotSpec, capacity: int | None, value_type: Any = None
) -> tuple[Any, Any]:
    extra: dict[str, Any] = {"x-kind": slot.kind.value}
    description = slot.description or slot.kind.value
    if capacity is not None:
        extra["x-capacity"] = capacity
        per = " per item" if slot.max_items is not None else ""
        description += (
            f" (at most {capacity} characters{per}, Markdown markup not counted)"
        )
    if slot.presets:
        extra["x-presets"] = slot.presets_named()
        description += f" ({slot.presets_named()})"
    if slot.kind is SlotKind.CHOICE:
        description += (
            f" (one of {', '.join(slot.choices)}; {slot.choices[0]} by default)"
        )
    value_type = value_type if value_type is not None else _value_type(slot)
    if slot.max_items is not None:
        value_type = Annotated[
            value_type, Field(min_length=slot.min_count, max_length=slot.max_items)
        ]
    documented: dict[str, Any] = {
        "description": description,
        "json_schema_extra": extra,
    }
    if slot.required:
        return (value_type, Field(**documented))
    return (value_type | None, Field(default=None, **documented))


def _class_name(layout_id: str) -> str:
    return "".join(part.capitalize() for part in layout_id.split("-"))


def _slide_model(spec: LayoutSpec, capacities: Capacities) -> type[BaseModel]:
    fields = {
        name: _slot_field(
            slot,
            capacities.of(spec.id, name),
            _structured_type(spec, name, slot, capacities)
            if slot.kind in STRUCTURED_KINDS
            else None,
        )
        for name, slot in spec.slots.items()
    }
    slots_model = create_model(  # type: ignore[call-overload]
        f"{_class_name(spec.id)}Slots",
        __config__=ConfigDict(extra="forbid"),
        __doc__=spec.description or spec.name,
        **fields,
    )
    return create_model(
        f"{_class_name(spec.id)}Slide",
        __base__=_SlideBase,
        __doc__=f"A slide on the {spec.id} layout.",
        layout=(Literal[spec.id], ...),  # type: ignore[arg-type]
        slots=(slots_model, ...),
    )


def deck_model(
    catalog: LayoutCatalog, capacities: Capacities | None = None
) -> type[BaseModel]:
    """The strict model of ``deck.json`` for these layouts."""
    capacities = capacities or resolve_capacities(catalog)
    slides = [_slide_model(spec, capacities) for spec in catalog.values()]
    if not slides:
        raise ValueError("a deck model needs at least one layout")
    slide_type: Any = (
        Annotated[Union[tuple(slides)], Field(discriminator="layout")]  # noqa: UP007
        if len(slides) > 1
        else slides[0]
    )
    return create_model(
        "Deck",
        __base__=_DeckBase,
        __doc__=(
            f"A Nexus Slides deck (deck.json, version {DECK_FORMAT_VERSION}): each slide is "
            f"a layout and its slot values, on a {CANVAS_WIDTH}×{CANVAS_HEIGHT} canvas."
        ),
        slides=(list[slide_type], Field(default_factory=list)),
    )


def deck_json_schema(
    catalog: LayoutCatalog, capacities: Capacities | None = None
) -> dict[str, Any]:
    """The JSON Schema of ``deck.json``, capacities as ``x-capacity`` on each slot."""
    schema = deck_model(catalog, capacities).model_json_schema()
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", **schema}

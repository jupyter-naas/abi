"""Operations on a ``deck.json``: what the agent, the editor and the CLI do to a deck.

Each operation takes a deck and returns a new one; nothing is checked here but what
the operation itself needs (the slide it names, the layout it names, the last slide).
Whether the result is a valid deck is the contract's to say, on the write path
(schema, structure, render), so every refusal reads the same.

    deck = add_slide(deck, catalog, "one-column", after="s3", slots={"title": "Risks"})
    deck = set_slots(deck, "s4", {"body": "…", "source": None})   # None clears a slot
    deck, change = change_layout(deck, catalog, "s4", "two-columns")
    change.dropped                                                 # ("body",)

Slide ids are stable: an operation never renames one. A new slide takes the next free
``s<n>`` (``new_slide_id``).
"""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from naas_abi.apps.nexus.slides.capacities import Capacities
from naas_abi.apps.nexus.slides.deck import DECK_FORMAT_VERSION
from naas_abi.apps.nexus.slides.spec import (
    INLINE_KINDS,
    LayoutCatalog,
    LayoutSpec,
    SlotKind,
    SlotSpec,
)

_ID_RE = re.compile(r"^s(\d+)$")


class DeckOperationError(ValueError):
    """An operation that cannot apply: the message says what to do instead."""


# --- reading a deck ----------------------------------------------------------------------


def slides_of(deck: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The deck's slides, as copies."""
    return [
        copy.deepcopy(dict(s))
        for s in deck.get("slides") or []
        if isinstance(s, Mapping)
    ]


def _index(slides: Sequence[Mapping[str, Any]], slide_id: str) -> int:
    for index, slide in enumerate(slides):
        if str(slide.get("id")) == slide_id:
            return index
    known = ", ".join(str(s.get("id")) for s in slides)
    raise DeckOperationError(
        f"no slide {slide_id!r} in this deck; its slides are {known}"
    )


def find_slide(deck: Mapping[str, Any], slide_id: str) -> dict[str, Any]:
    slides = slides_of(deck)
    return slides[_index(slides, slide_id)]


def new_slide_id(deck: Mapping[str, Any]) -> str:
    """The next free ``s<n>``: one more than the highest ``s<n>`` of the deck."""
    highest = 0
    for slide in deck.get("slides") or []:
        found = (
            _ID_RE.match(str(slide.get("id") or ""))
            if isinstance(slide, Mapping)
            else None
        )
        if found:
            highest = max(highest, int(found.group(1)))
    return f"s{highest + 1}"


def _spec(catalog: LayoutCatalog, layout: str) -> LayoutSpec:
    spec = catalog.get(layout)
    if spec is None:
        raise DeckOperationError(
            f"no layout {layout!r}; the layouts are {', '.join(catalog)} (list_layouts)"
        )
    return spec


def slide_title(slide: Mapping[str, Any], catalog: LayoutCatalog) -> str:
    spec = catalog.get(str(slide.get("layout")))
    slots = slide.get("slots") if isinstance(slide.get("slots"), Mapping) else {}
    value = slots.get(spec.title_slot) if spec is not None and spec.title_slot else None
    return value if isinstance(value, str) else ""


def outline(deck: Mapping[str, Any], catalog: LayoutCatalog) -> list[dict[str, Any]]:
    """One row per slide: its index, id, layout, role and title."""
    rows = []
    for index, slide in enumerate(slides_of(deck)):
        spec = catalog.get(str(slide.get("layout")))
        rows.append(
            {
                "index": index,
                "id": str(slide.get("id") or ""),
                "layout": str(slide.get("layout") or ""),
                "role": spec.role.value if spec is not None else "",
                "title": slide_title(slide, catalog),
            }
        )
    return rows


# --- the operations ----------------------------------------------------------------------


def _with(deck: Mapping[str, Any], slides: list[dict[str, Any]]) -> dict[str, Any]:
    out = {k: copy.deepcopy(v) for k, v in deck.items() if k != "slides"}
    out.setdefault("version", DECK_FORMAT_VERSION)
    out["slides"] = slides
    return out


def _values(slots: Mapping[str, Any] | None) -> dict[str, Any]:
    """Slot values to write: a None value clears the slot."""
    if slots is None:
        return {}
    if not isinstance(slots, Mapping):
        raise DeckOperationError("slots is an object of slot values, by slot name")
    return {str(name): copy.deepcopy(value) for name, value in slots.items()}


def _position(slides: Sequence[Mapping[str, Any]], after: str | None) -> int:
    """Where a slide placed ``after`` goes: after that slide, or at the end."""
    if after is None or after == "":
        return len(slides)
    return _index(slides, after) + 1


def add_slide(
    deck: Mapping[str, Any],
    catalog: LayoutCatalog,
    layout: str,
    *,
    after: str | None = None,
    slots: Mapping[str, Any] | None = None,
    notes: str | None = None,
) -> tuple[dict[str, Any], str]:
    """The deck with a new slide on ``layout`` after ``after`` (None: at the end), and
    the new slide's id."""
    _spec(catalog, layout)
    slides = slides_of(deck)
    at = _position(slides, after)
    new_id = new_slide_id(deck)
    values = {k: v for k, v in _values(slots).items() if v is not None}
    slide: dict[str, Any] = {"id": new_id, "layout": layout, "slots": values}
    if notes:
        slide["notes"] = notes
    slides.insert(at, slide)
    return _with(deck, slides), new_id


def set_slots(
    deck: Mapping[str, Any],
    slide_id: str,
    slots: Mapping[str, Any],
    *,
    notes: str | None = None,
) -> dict[str, Any]:
    """The deck with ``slots`` written into the slide: other slots are kept, a None
    value clears its slot."""
    slides = slides_of(deck)
    slide = slides[_index(slides, slide_id)]
    current = dict(slide.get("slots") or {})
    for name, value in _values(slots).items():
        if value is None:
            current.pop(name, None)
        else:
            current[name] = value
    slide["slots"] = current
    if notes is not None:
        if notes:
            slide["notes"] = notes
        else:
            slide.pop("notes", None)
    return _with(deck, slides)


@dataclass(frozen=True)
class LayoutChange:
    """What changing a slide's layout did to its values: ``moved`` maps an old slot
    to the new one that took its value; ``dropped`` lists the slots whose value has
    no place in the new layout."""

    moved: tuple[tuple[str, str], ...] = ()
    dropped: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {"moved": dict(self.moved), "dropped": list(self.dropped)}


def _family(kind: SlotKind) -> str:
    return "inline" if kind in INLINE_KINDS else kind.value


def _fits(value: Any, source: SlotSpec, target: SlotSpec) -> bool:
    """Whether a value of ``source`` can stand in ``target`` as it is."""
    if source.kind is not target.kind and _family(source.kind) != _family(target.kind):
        return False
    if target.kind is SlotKind.CHOICE:
        return value in target.choices
    if target.kind in (SlotKind.ITEMS, SlotKind.TREE):
        return set(source.fields or {}) == set(target.fields or {})
    return True


def change_layout(
    deck: Mapping[str, Any], catalog: LayoutCatalog, slide_id: str, layout: str
) -> tuple[dict[str, Any], LayoutChange]:
    """The deck with the slide on ``layout``: each value goes to the slot of the same
    name when it takes it, else to the first free slot of the same kind (then of the
    same family: one line of text), else it is dropped. The slide keeps its id and
    notes."""
    target = _spec(catalog, layout)
    slides = slides_of(deck)
    slide = slides[_index(slides, slide_id)]
    source = catalog.get(str(slide.get("layout")))
    values = dict(slide.get("slots") or {})
    placed: dict[str, Any] = {}
    moved: list[tuple[str, str]] = []
    dropped: list[str] = []
    pending: list[tuple[str, Any, SlotSpec]] = []
    for name, value in values.items():
        old = source.slots.get(name) if source is not None else None
        new = target.slots.get(name)
        if old is not None and new is not None and _fits(value, old, new):
            placed[name] = value
        elif old is None:
            dropped.append(name)
        else:
            pending.append((name, value, old))
    for exact in (True, False):
        still: list[tuple[str, Any, SlotSpec]] = []
        for name, value, old in pending:
            free = next(
                (
                    n
                    for n, s in target.slots.items()
                    if n not in placed
                    and (s.kind is old.kind if exact else True)
                    and _fits(value, old, s)
                ),
                None,
            )
            if free is None:
                still.append((name, value, old))
                continue
            placed[free] = value
            moved.append((name, free))
        pending = still
    dropped += [name for name, _, _ in pending]
    slide["layout"] = layout
    slide["slots"] = {n: placed[n] for n in target.slots if n in placed}
    return _with(deck, slides), LayoutChange(tuple(moved), tuple(sorted(dropped)))


def move_slide(
    deck: Mapping[str, Any], slide_id: str, after: str | None
) -> dict[str, Any]:
    """The deck with the slide placed after ``after`` (None: at the end)."""
    if after == slide_id:
        raise DeckOperationError("a slide cannot move after itself")
    slides = slides_of(deck)
    slide = slides.pop(_index(slides, slide_id))
    slides.insert(_position(slides, after), slide)
    return _with(deck, slides)


def reorder(deck: Mapping[str, Any], order: Sequence[str]) -> dict[str, Any]:
    """The deck with its slides in ``order``, a permutation of their ids."""
    slides = slides_of(deck)
    ids = [str(s.get("id")) for s in slides]
    if sorted(order) != sorted(ids):
        raise DeckOperationError(f"order must list every slide once: {', '.join(ids)}")
    by_id = {str(s.get("id")): s for s in slides}
    return _with(deck, [by_id[i] for i in order])


def duplicate_slide(
    deck: Mapping[str, Any], slide_id: str, *, slots: Mapping[str, Any] | None = None
) -> tuple[dict[str, Any], str]:
    """The deck with a copy of the slide right after it, under a new id; ``slots``
    are written into the copy (a slide's title must differ from the others')."""
    slides = slides_of(deck)
    at = _index(slides, slide_id)
    copied = copy.deepcopy(slides[at])
    copied["id"] = new_slide_id(deck)
    slides.insert(at + 1, copied)
    out = _with(deck, slides)
    if slots:
        out = set_slots(out, copied["id"], slots)
    return out, copied["id"]


def delete_slide(deck: Mapping[str, Any], slide_id: str) -> dict[str, Any]:
    slides = slides_of(deck)
    if len(slides) <= 1:
        raise DeckOperationError(
            "a deck keeps at least one slide: this is its last one"
        )
    slides.pop(_index(slides, slide_id))
    return _with(deck, slides)


# --- what changed between two versions -----------------------------------------------------


def slide_changes(
    base: Mapping[str, Any] | None, head: Mapping[str, Any] | None
) -> list[dict[str, Any]]:
    """Per slide, by id: ``added``, ``removed``, ``changed`` (its layout, values or
    notes) or ``moved`` (only its place), in the head's order then the removed ones."""
    before = {str(s.get("id")): (i, s) for i, s in enumerate(slides_of(base or {}))}
    after = {str(s.get("id")): (i, s) for i, s in enumerate(slides_of(head or {}))}
    kept = _in_order([before[i][0] for i in after if i in before])
    stayed = {i for i in after if i in before and before[i][0] in kept}
    rows = []
    for slide_id, (index, slide) in after.items():
        if slide_id not in before:
            rows.append({"id": slide_id, "change": "added", "index": index})
            continue
        old = before[slide_id][1]
        if old != slide:
            rows.append({"id": slide_id, "change": "changed", "index": index})
        elif slide_id not in stayed:
            rows.append({"id": slide_id, "change": "moved", "index": index})
    rows += [
        {"id": slide_id, "change": "removed", "index": None}
        for slide_id in before
        if slide_id not in after
    ]
    return rows


def _in_order(positions: list[int]) -> set[int]:
    """The longest run of ``positions`` that stays increasing: the slides that kept
    their place while the others moved around them."""
    tails: list[int] = []
    previous: dict[int, int | None] = {}
    tail_at: list[int] = []
    for position in positions:
        low, high = 0, len(tails)
        while low < high:
            middle = (low + high) // 2
            if tails[middle] < position:
                low = middle + 1
            else:
                high = middle
        previous[position] = tail_at[low - 1] if low else None
        if low == len(tails):
            tails.append(position)
            tail_at.append(position)
        else:
            tails[low] = position
            tail_at[low] = position
    kept: set[int] = set()
    node = tail_at[-1] if tail_at else None
    while node is not None:
        kept.add(node)
        node = previous[node]
    return kept


# --- the catalogue, as the agent and the editor read it --------------------------------------


def _slot_view(
    layout: str, name: str, slot: SlotSpec, capacities: Capacities
) -> dict[str, Any]:
    view: dict[str, Any] = {"kind": slot.kind.value, "required": slot.required}
    capacity = capacities.of(layout, name)
    if capacity is not None:
        view["capacity"] = capacity
    if slot.min_items is not None:
        view["min_items"] = slot.min_items
    if slot.max_items is not None:
        view["max_items"] = slot.max_items
    if slot.shown != "slide":
        view["shown"] = slot.shown
    if slot.choices:
        view["choices"] = list(slot.choices)
    if slot.arranged_by:
        view["arranged_by"] = slot.arranged_by
    if slot.fields:
        view["fields"] = {
            field: {
                "required": spec.required,
                "capacity": capacities.smallest_field(layout, name, field)
                or spec.capacity,
            }
            for field, spec in slot.fields.items()
        }
        view["presets"] = [
            {
                key: value
                for key, value in (
                    ("id", preset.id),
                    ("arrangement", preset.arrangement),
                    ("count", preset.count),
                    ("children", preset.children),
                    ("grandchildren", preset.grandchildren),
                    (
                        "capacities",
                        {
                            field: capacities.field(layout, name, preset.id, field)
                            or spec.capacity
                            for field, spec in slot.fields.items()
                        },
                    ),
                )
                if value is not None
            }
            for preset in slot.presets
        ]
    if slot.description:
        view["description"] = slot.description
    return view


def layout_catalogue(
    catalog: LayoutCatalog, capacities: Capacities
) -> list[dict[str, Any]]:
    """Every layout with its slots, fields, presets and the capacities of the theme
    (characters a reader sees; per item for a list, per field for a structured slot)."""
    rows = []
    for layout, spec in catalog.items():
        row: dict[str, Any] = {
            "id": layout,
            "name": spec.name,
            "role": spec.role.value,
            "description": spec.description,
            "slots": {
                name: _slot_view(layout, name, slot, capacities)
                for name, slot in spec.slots.items()
            },
        }
        if spec.tabs:
            row["tabs"] = True
        if spec.backdrop:
            row["backdrop"] = True
        rows.append(row)
    return rows


def _slot_brief(layout: str, name: str, slot: SlotSpec, capacities: Capacities) -> str:
    """One slot in a line: ``kind[!] <capacity>``; ``!`` marks a required slot."""
    head = f"{slot.kind.value}{'!' if slot.required else ''}"
    if slot.kind is SlotKind.CHOICE:
        return f"{head} one of {'|'.join(slot.choices)} (default {slot.choices[0]})"
    if slot.kind is SlotKind.IMAGE:
        return f'{head} {{"src": <drive path>, "alt": <text>}}'
    if slot.fields:
        fields = ",".join(
            f"{field}{'!' if spec.required else ''}"
            for field, spec in slot.fields.items()
        )
        by_preset = "; ".join(
            f"{_preset_name(preset)}: "
            + ", ".join(
                f"{field} {capacities.field(layout, name, preset.id, field) or spec.capacity}"
                for field, spec in (slot.fields or {}).items()
            )
            for preset in slot.presets
        )
        if slot.kind is SlotKind.ITEMS:
            return f"{head} {slot.min_items or 1}-{slot.max_items} items of {{{fields}}}; characters by count: {by_preset}"
        return (
            f"{head} {{{fields}, children: [...]}}, a root and two levels under it; "
            f"characters by shape: {by_preset}"
        )
    text = f"{head} {capacities.of(layout, name)}"
    if slot.kind in (SlotKind.BULLETS, SlotKind.TABLE):
        text = f"{head} {slot.min_items or 0}-{slot.max_items} items of {capacities.of(layout, name)}"
    if slot.shown == "tabs":
        text += " (its tab label)"
    return text


def _preset_name(preset: Any) -> str:
    if preset.count is not None:
        return f"{preset.arrangement + ' ' if preset.arrangement else ''}{preset.count}"
    return f"{preset.children} under root, {preset.grandchildren or 0} under each"


def layout_brief(catalog: LayoutCatalog, capacities: Capacities) -> dict[str, Any]:
    """The catalogue in a few lines per layout, for a model's context: its role and
    description, then each slot as ``kind[!] <characters>`` (``!``: required)."""
    return {
        layout: {
            "role": spec.role.value,
            "about": spec.description,
            "slots": {
                name: _slot_brief(layout, name, slot, capacities)
                for name, slot in spec.slots.items()
            },
        }
        for layout, spec in catalog.items()
    }


__all__ = [
    "DeckOperationError",
    "LayoutChange",
    "add_slide",
    "change_layout",
    "delete_slide",
    "duplicate_slide",
    "find_slide",
    "layout_brief",
    "layout_catalogue",
    "move_slide",
    "new_slide_id",
    "outline",
    "reorder",
    "set_slots",
    "slide_changes",
    "slide_title",
    "slides_of",
]

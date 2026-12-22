"""The violation report every check of a deck returns.

One format for the three levels (``schema``, ``structure``, ``render``), so the agent
and the editor read them the same way. A violation names the slide (its id), the slot,
the item (from 1) for a list slot, the rule, the limit and the actual value, and a
message that says it all in one line:

    slide s4, slot body: 612 characters, capacity 480
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

Level = Literal["schema", "structure", "render"]
Value = int | float | str | None


@dataclass(frozen=True)
class Violation:
    level: Level
    rule: str
    message: str
    slide: str | None = None
    slot: str | None = None
    item: int | None = None
    limit: Value = None
    actual: Value = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Report:
    violations: tuple[Violation, ...] = field(default_factory=tuple)

    @property
    def ok(self) -> bool:
        return not self.violations

    def __add__(self, other: Report) -> Report:
        return Report(self.violations + other.violations)

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "violations": [v.to_dict() for v in self.violations]}

    def text(self) -> str:
        """The messages, one per line: what a tool error carries back to the agent."""
        return "\n".join(v.message for v in self.violations)


def where(slide: str | None, slot: str | None = None, item: int | None = None) -> str:
    """The start of a message: ``slide s4, slot items, item 2``, or ``deck``."""
    parts = [f"slide {slide}" if slide is not None else "deck"]
    if slot is not None:
        parts.append(f"slot {slot}")
    if item is not None:
        parts.append(f"item {item}")
    return ", ".join(parts)


def violation(
    level: Level,
    rule: str,
    detail: str,
    *,
    slide: str | None = None,
    slot: str | None = None,
    item: int | None = None,
    limit: Value = None,
    actual: Value = None,
) -> Violation:
    return Violation(
        level=level,
        rule=rule,
        message=f"{where(slide, slot, item)}: {detail}",
        slide=slide,
        slot=slot,
        item=item,
        limit=limit,
        actual=actual,
    )


def ordered(violations: Iterable[Violation], slide_order: dict[str, int]) -> Report:
    """Deck-level first, then by slide, slot, item and rule, so a report reads in
    the deck's order and compares equal from one run to the next."""

    def key(v: Violation) -> tuple[int, str, int, str, str]:
        position = -1 if v.slide is None else slide_order.get(v.slide, len(slide_order))
        return (position, v.slot or "", v.item or 0, v.rule, v.message)

    return Report(tuple(sorted(set(violations), key=key)))

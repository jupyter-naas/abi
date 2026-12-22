"""How many characters fit in each slot, for one theme.

Capacities are measured, not guessed: a tool fills each slot in Chromium until it
overflows, for each layout and theme, and keeps the limit minus 5 % (#2204). A
measurement attaches next to the layout's spec, one file per theme::

    layouts/<layout>/capacities/<theme>.json
    {"theme": "<theme>", "slots": {"title": 58, "items": 52}}

A theme without a measurement for a slot falls back to the spec's ``capacity``. The
same resolved table feeds the three places capacities are read: the schema check,
the JSON Schema (``x-capacity``) and the structure shapes (``sh:maxLength``).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from naas_abi.apps.nexus.slides.spec import LAYOUTS_DIR, LayoutCatalog

CAPACITIES_DIR = "capacities"

CapacityTable = Mapping[str, Mapping[str, int]]


@dataclass(frozen=True)
class Capacities:
    """Characters per slot (per item for a list slot), by layout then slot."""

    table: tuple[tuple[str, tuple[tuple[str, int], ...]], ...]

    def of(self, layout: str, slot: str) -> int | None:
        for layout_id, slots in self.table:
            if layout_id == layout:
                return dict(slots).get(slot)
        return None


def resolve_capacities(
    catalog: LayoutCatalog, measured: CapacityTable | None = None
) -> Capacities:
    """The spec's capacities, overridden by the measured ones. A measured slot the
    catalog does not have is an error: the measurement is stale."""
    measured = measured or {}
    for layout_id, slots in measured.items():
        spec = catalog.get(layout_id)
        counted = (
            {n for n, s in spec.slots.items() if s.capacity is not None}
            if spec
            else set()
        )
        if spec is None or set(slots) - counted:
            raise ValueError(
                f"measured capacities of {layout_id} name a slot it does not count"
            )
    table: list[tuple[str, tuple[tuple[str, int], ...]]] = []
    for layout_id, spec in catalog.items():
        overrides = measured.get(layout_id, {})
        entries = tuple(
            (name, overrides.get(name, slot.capacity))
            for name, slot in spec.slots.items()
            if slot.capacity is not None
        )
        table.append((layout_id, entries))
    return Capacities(tuple(table))


def read_measured_capacities(
    theme: str, directory: Path = LAYOUTS_DIR
) -> dict[str, dict[str, int]]:
    """Every ``<directory>/<layout>/capacities/<theme>.json``, by layout."""
    found: dict[str, dict[str, int]] = {}
    for path in sorted(directory.glob(f"*/{CAPACITIES_DIR}/{theme}.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("theme") != theme:
            raise ValueError(f"{path}: measured for theme {data.get('theme')!r}")
        found[path.parent.parent.name] = {
            str(k): int(v) for k, v in data["slots"].items()
        }
    return found

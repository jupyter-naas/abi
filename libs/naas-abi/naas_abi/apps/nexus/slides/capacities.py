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

from naas_abi.apps.nexus.slides.spec import (
    LAYOUTS_DIR,
    STRUCTURED_KINDS,
    LayoutCatalog,
)

CAPACITIES_DIR = "capacities"

# Per slot: characters, or for a structured slot, per preset then per field.
Measured = int | Mapping[str, Mapping[str, int]]
CapacityTable = Mapping[str, Mapping[str, Measured]]
FieldTable = tuple[tuple[str, str, str, str, int], ...]


@dataclass(frozen=True)
class Capacities:
    """Characters per slot (per item for a list slot), by layout then slot; and per
    field of a structured slot, by preset."""

    table: tuple[tuple[str, tuple[tuple[str, int], ...]], ...]
    fields: FieldTable = ()

    def of(self, layout: str, slot: str) -> int | None:
        for layout_id, slots in self.table:
            if layout_id == layout:
                return dict(slots).get(slot)
        return None

    def field(self, layout: str, slot: str, preset: str, field: str) -> int | None:
        for row in self.fields:
            if row[:4] == (layout, slot, preset, field):
                return row[4]
        return None

    def smallest_field(self, layout: str, slot: str, field: str) -> int | None:
        """A field's capacity in its tightest preset: what fits whatever the count."""
        found = [r[4] for r in self.fields if r[:2] == (layout, slot) and r[3] == field]
        return min(found) if found else None


def resolve_capacities(
    catalog: LayoutCatalog, measured: CapacityTable | None = None
) -> Capacities:
    """The spec's capacities, overridden by the measured ones. A measured slot, preset
    or field the catalog does not have is an error: the measurement is stale."""
    measured = measured or {}
    for layout_id, slots in measured.items():
        spec = catalog.get(layout_id)
        counted = (
            {
                n
                for n, s in spec.slots.items()
                if s.capacity is not None or s.kind in STRUCTURED_KINDS
            }
            if spec
            else set()
        )
        if spec is None or set(slots) - counted:
            raise ValueError(
                f"measured capacities of {layout_id} name a slot it does not count"
            )
        for name, value in slots.items():
            slot = spec.slots[name]
            if slot.kind in STRUCTURED_KINDS:
                presets = {p.id for p in slot.presets}
                if (
                    not isinstance(value, Mapping)
                    or set(value) - presets
                    or any(set(f) - set(slot.fields or {}) for f in value.values())
                ):
                    raise ValueError(
                        f"measured capacities of {layout_id}.{name} name a preset or "
                        "field it does not have"
                    )
    table: list[tuple[str, tuple[tuple[str, int], ...]]] = []
    fields: list[tuple[str, str, str, str, int]] = []
    for layout_id, spec in catalog.items():
        overrides = measured.get(layout_id, {})
        entries = tuple(
            (name, int(overrides.get(name, slot.capacity)))  # type: ignore[arg-type]
            for name, slot in spec.slots.items()
            if slot.capacity is not None
        )
        table.append((layout_id, entries))
        for name, slot in spec.slots.items():
            if slot.kind not in STRUCTURED_KINDS:
                continue
            by_preset = overrides.get(name) or {}
            for preset in slot.presets:
                measured_fields = by_preset.get(preset.id, {})  # type: ignore[union-attr]
                for field_name, field_spec in (slot.fields or {}).items():
                    fields.append(
                        (
                            layout_id,
                            name,
                            preset.id,
                            field_name,
                            int(measured_fields.get(field_name, field_spec.capacity)),
                        )
                    )
    return Capacities(tuple(table), tuple(fields))


def read_measured_capacities(
    theme: str, directory: Path = LAYOUTS_DIR
) -> dict[str, dict[str, Measured]]:
    """Every ``<directory>/<layout>/capacities/<theme>.json``, by layout."""
    found: dict[str, dict[str, Measured]] = {}
    for path in sorted(directory.glob(f"*/{CAPACITIES_DIR}/{theme}.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("theme") != theme:
            raise ValueError(f"{path}: measured for theme {data.get('theme')!r}")
        found[path.parent.parent.name] = {
            str(k): (
                {str(p): {str(f): int(n) for f, n in fs.items()} for p, fs in v.items()}
                if isinstance(v, dict)
                else int(v)
            )
            for k, v in data["slots"].items()
        }
    return found

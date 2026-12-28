"""Capacity measurement: how many characters fit in each slot, for one theme.

    python -m naas_abi.apps.nexus.slides.measure                  # print, both built-in themes
    python -m naas_abi.apps.nexus.slides.measure --write          # write capacities/<theme>.json
    python -m naas_abi.apps.nexus.slides.measure --theme contrast

    measured = measure_capacities(theme)        # {layout: {slot: characters | {preset: {field: n}}}}
    write_capacities(theme, measured)           # with the theme's measurement fingerprint

Each layout is rendered in headless Chromium with the theme, and each counted slot is
filled in place with the sample text (``samples.py``) until its box overflows
(``browser.OVERFLOW_JS``). The capacity is the most characters that fit, minus 5 %.

- A text slot is measured as paragraphs and as bullets, and keeps the smaller.
- A slot of several items (an agenda's entries) is measured item by item: its first
  item is filled in its own row while the others hold one word.
- A heading is measured in its own element, so in its own font and weight.
- A structured slot is measured per preset and per field: one slide per preset, each
  field of each item filled in its own box while the others hold one word; a field's
  capacity in a preset is the smallest over its items.
- A section's tab label is measured in the tab bar of a content slide with seven
  sections, the most it holds.

The library function is what #2205 calls when a theme changes
(``slides.theme.capacities_stale``); the CLI writes the built-in themes' files.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from naas_abi.apps.nexus.slides.browser import OVERFLOW_JS, chromium_page, load
from naas_abi.apps.nexus.slides.capacities import CAPACITIES_DIR
from naas_abi.apps.nexus.slides.chrome import MAX_TABS
from naas_abi.apps.nexus.slides.markdown import block_html, inline_html
from naas_abi.apps.nexus.slides.render import render_deck_html
from naas_abi.apps.nexus.slides.samples import (
    MAX_UNITS,
    TEXT_SHAPES,
    characters,
    sample_value,
)
from naas_abi.apps.nexus.slides.spec import (
    COUNTED_KINDS,
    LAYOUTS_DIR,
    LIST_KINDS,
    STRUCTURED_KINDS,
    LayoutCatalog,
    LayoutRole,
    LayoutSpec,
    PresetSpec,
    SlotKind,
    SlotSpec,
    load_catalog,
)
from naas_abi.apps.nexus.slides.theme import Theme, measurement_fingerprint
from naas_abi.apps.nexus.slides.themes import BUILTIN_THEMES, ThemeInput, as_theme

MARGIN = 0.05
# Candidates tried per round trip to the page.
_BATCH = 48

# Fill the [data-fill] node a selector finds with each candidate, in turn; whether its
# [data-fit] box overflows with it.
_TRY_JS = """([selector, htmls]) => {
  const fill = document.querySelector(selector);
  if (!fill) throw new Error(`nothing to fill at ${selector}`);
  const fit = fill.closest('[data-fit]');
  const keep = fill.innerHTML;
  const out = htmls.map(h => { fill.innerHTML = h; return window.__slidesOverflow(fit) > 0.5; });
  fill.innerHTML = keep;
  return out;
}"""

# The content layout the tab bar is measured on.
_TABBED = "frame"


def _word(kind: SlotKind) -> str:
    return sample_value(kind, None, 1)


def _sample_items(slot: SlotSpec, preset: PresetSpec) -> Any:
    """A value the preset places, each field holding one word."""
    fields = {name: _word(field.kind) for name, field in (slot.fields or {}).items()}
    if preset.count is not None:
        return [dict(fields) for _ in range(preset.count)]
    children: list[dict[str, Any]] = []
    for _ in range(preset.children or 0):
        child: dict[str, Any] = dict(fields)
        if preset.grandchildren:
            child["children"] = [dict(fields) for _ in range(preset.grandchildren)]
        children.append(child)
    return {**fields, "children": children}


def _slide_id(layout_id: str, preset: str | None = None) -> str:
    return f"{layout_id}--{preset}" if preset else layout_id


def _base_slots(spec: LayoutSpec) -> dict[str, Any]:
    slots: dict[str, Any] = {}
    for name, slot in spec.slots.items():
        if slot.kind is SlotKind.IMAGE:
            slots[name] = {"src": "measure.png", "alt": "Picture"}
        elif slot.kind in LIST_KINDS:
            slots[name] = ["Word"] * (slot.max_items or 1)
        elif slot.kind is SlotKind.CHOICE:
            slots[name] = slot.choices[0]
        elif slot.kind in STRUCTURED_KINDS:
            slots[name] = _sample_items(slot, slot.presets[0])
            if slot.arranged_by and slot.presets[0].arrangement:
                slots[slot.arranged_by] = slot.presets[0].arrangement
        else:
            slots[name] = _word(slot.kind)
    return slots


def measuring_deck(catalog: LayoutCatalog, theme_id: str) -> dict[str, Any]:
    """One slide per layout, every slot shown with a word in it (a list slot with all
    its items); one more per preset of a structured slot; and, last, seven sections
    and a content slide, for the tab bar."""
    slides = []
    for layout_id, spec in catalog.items():
        slides.append(
            {
                "id": _slide_id(layout_id),
                "layout": layout_id,
                "slots": _base_slots(spec),
            }
        )
        for name, slot in spec.slots.items():
            if slot.kind not in STRUCTURED_KINDS:
                continue
            for preset in slot.presets:
                slots = _base_slots(spec)
                slots[name] = _sample_items(slot, preset)
                if slot.arranged_by and preset.arrangement:
                    slots[slot.arranged_by] = preset.arrangement
                slides.append(
                    {
                        "id": _slide_id(layout_id, preset.id),
                        "layout": layout_id,
                        "slots": slots,
                    }
                )
    sections = [spec for spec in catalog.values() if spec.role is LayoutRole.SECTION]
    if sections and _TABBED in catalog:
        section = sections[0]
        for rank in range(MAX_TABS):
            slides.append(
                {
                    "id": f"tabs-section-{rank}",
                    "layout": section.id,
                    "slots": {section.title_slot: f"Section {rank + 1}"},
                }
            )
        slides.append(
            {"id": "tabs", "layout": _TABBED, "slots": _base_slots(catalog[_TABBED])}
        )
    return {"version": 1, "theme": theme_id, "slides": slides}


def _html(kind: SlotKind, value: str) -> str:
    return block_html(value) if kind is SlotKind.TEXT else inline_html(value)


def _most_units(page: Any, selector: str, kind: SlotKind, shape: str | None) -> int:
    """The most units of the sample that fit, by rounds of candidates."""
    ceiling = MAX_UNITS if kind is not SlotKind.FIGURE else 64

    def fits(ks: list[int]) -> list[bool]:
        htmls = [_html(kind, sample_value(kind, shape, k)) for k in ks]
        return [not over for over in page.evaluate(_TRY_JS, [selector, htmls])]

    # Round 1: a geometric ladder; then the gap between the last fit and the first
    # overflow, split evenly, until it closes.
    ladder = sorted({min(ceiling, round(1.25**i)) for i in range(64)} | {ceiling})
    results = fits(ladder)
    low = max((k for k, ok in zip(ladder, results) if ok), default=0)
    high = next(
        (k for k, ok in zip(ladder, results) if not ok and k > low), ceiling + 1
    )
    while high - low > 1:
        step = max(1, math.ceil((high - low - 1) / _BATCH))
        ks = list(range(low + 1, high, step))
        results = fits(ks)
        for k, ok in zip(ks, results):
            if ok:
                low = k
            else:
                high = k
                break
    return low


def _capacity(
    page: Any, selector: str, kind: SlotKind, where: str, margin: float
) -> int:
    shapes = TEXT_SHAPES if kind is SlotKind.TEXT else (None,)
    fit = min(
        characters(sample_value(kind, shape, _most_units(page, selector, kind, shape)))
        for shape in shapes
    )
    if fit < 1:
        raise ValueError(f"{where}: not one word fits its box")
    return max(1, math.floor(fit * (1 - margin)))


def _slide(slide_id: str) -> str:
    return f'section.slide[data-slide-id="{slide_id}"]'


def measure_capacities(
    theme: ThemeInput,
    catalog: LayoutCatalog | None = None,
    *,
    page: Any = None,
    margin: float = MARGIN,
) -> dict[str, dict[str, Any]]:
    """Each counted slot's capacity for ``theme``, by layout then slot: the most
    characters that fit, minus ``margin``; per preset and field for a structured slot."""
    catalog = catalog if catalog is not None else load_catalog()
    data = as_theme(theme)
    if page is None:
        with chromium_page() as own:
            return measure_capacities(data, catalog, page=own, margin=margin)
    deck = measuring_deck(catalog, data.id)
    load(page, render_deck_html(deck, data, catalog=catalog))
    page.evaluate(OVERFLOW_JS)
    tabbed = page.evaluate("() => !!document.querySelector('[data-tab]')")
    measured: dict[str, dict[str, Any]] = {}
    for layout_id, spec in catalog.items():
        slots: dict[str, Any] = {}
        for name, slot in spec.slots.items():
            where = f"{layout_id}.{name}"
            if slot.kind in STRUCTURED_KINDS:
                slots[name] = _measure_structured(page, layout_id, name, slot, margin)
            elif slot.kind not in COUNTED_KINDS:
                continue
            elif slot.shown == "tabs":
                if tabbed:
                    selector = f'{_slide("tabs")} [data-tab="1"] [data-fill]'
                    slots[name] = _capacity(page, selector, slot.kind, where, margin)
            else:
                selector = f'{_slide(layout_id)} [data-slot="{name}"] [data-fill]'
                slots[name] = _capacity(page, selector, slot.kind, where, margin)
        if slots:
            measured[layout_id] = slots
    return measured


def _measure_structured(
    page: Any, layout_id: str, name: str, slot: SlotSpec, margin: float
) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for preset in slot.presets:
        # Items of the same size hold the same: measure one of each size.
        keys, sizes = [], set()
        for key in preset.box_keys():
            size = (preset.boxes[key].w, preset.boxes[key].h)
            if size not in sizes:
                sizes.add(size)
                keys.append(key)
        slide = _slide(_slide_id(layout_id, preset.id))
        out[preset.id] = {
            field_name: min(
                _capacity(
                    page,
                    f'{slide} [data-slot="{name}"] [data-item="{key}"]'
                    f' [data-field="{field_name}"] [data-fill]',
                    field.kind,
                    f"{layout_id}.{name}@{preset.id}.{field_name}",
                    margin,
                )
                for key in keys
            )
            for field_name, field in (slot.fields or {}).items()
        }
    return out


def write_capacities(
    theme: ThemeInput,
    measured: Mapping[str, Mapping[str, Any]],
    directory: Path = LAYOUTS_DIR,
) -> list[Path]:
    """``<directory>/<layout>/capacities/<theme>.json`` for each measured layout, with
    the theme's measurement fingerprint (``capacities_stale`` compares it)."""
    data: Theme = as_theme(theme)
    fingerprint = measurement_fingerprint(data)
    written = []
    for layout_id, slots in measured.items():
        path = directory / layout_id / CAPACITIES_DIR / f"{data.id}.json"
        path.parent.mkdir(exist_ok=True)
        payload = {"theme": data.id, "fingerprint": fingerprint, "slots": dict(slots)}
        path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        written.append(path)
    return written


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument(
        "--theme", action="append", help="a built-in theme id (default: every one)"
    )
    parser.add_argument(
        "--write", action="store_true", help="write capacities/<theme>.json"
    )
    args = parser.parse_args(argv)
    themes = args.theme or list(BUILTIN_THEMES)
    catalog = load_catalog()
    started = time.monotonic()
    with chromium_page() as page:
        for theme_id in themes:
            began = time.monotonic()
            measured = measure_capacities(theme_id, catalog, page=page)
            seconds = time.monotonic() - began
            for layout_id, slots in measured.items():
                print(
                    f"{theme_id:9} {layout_id:15} "
                    + json.dumps(slots, separators=(",", ":"))
                )
            print(f"{theme_id}: measured in {seconds:.1f} s")
            if args.write:
                for path in write_capacities(theme_id, measured):
                    print(f"Wrote {path}")
    print(f"Done in {time.monotonic() - started:.1f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())

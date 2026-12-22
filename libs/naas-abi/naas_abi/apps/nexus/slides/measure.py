"""Capacity measurement: how many characters fit in each slot, for one theme.

    python -m naas_abi.apps.nexus.slides.measure                  # print, both built-in themes
    python -m naas_abi.apps.nexus.slides.measure --write          # write capacities/<theme>.json
    python -m naas_abi.apps.nexus.slides.measure --theme contrast

    measured = measure_capacities("default")     # {layout: {slot: characters}}
    write_capacities("default", measured)

Each layout is rendered once with the theme, in headless Chromium, and each counted
slot is filled in place with the sample text (``samples.py``) until its box
overflows (``browser.OVERFLOW_JS``). The capacity is the most characters that fit,
minus 5 %. A text slot is measured as paragraphs and as bullets, and keeps the
smaller. A slot of several items (an agenda's entries) is measured item by item: its
first item is filled in its own row while the others hold one word, so each item's
capacity holds whatever the others hold. A heading is measured in its own element,
so in its own font and weight.

The library function is what #2205 calls when a theme changes; the CLI writes the
built-in themes' files.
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

from naas_abi.apps.nexus.slides import _theme
from naas_abi.apps.nexus.slides.browser import OVERFLOW_JS, chromium_page, load
from naas_abi.apps.nexus.slides.capacities import CAPACITIES_DIR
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
    LayoutCatalog,
    SlotKind,
    load_catalog,
)

MARGIN = 0.05
# Candidates tried per round trip to the page.
_BATCH = 48

# Fill one slot's [data-fill] node with each candidate, in turn; whether its
# [data-fit] box overflows with it.
_TRY_JS = """([layout, slot, htmls]) => {
  const section = document.querySelector(`section.slide[data-layout="${layout}"]`);
  const box = section.querySelector(`[data-slot="${slot}"]`);
  const fill = box.querySelector('[data-fill]');
  const fit = fill.closest('[data-fit]');
  const keep = fill.innerHTML;
  const out = htmls.map(h => { fill.innerHTML = h; return window.__slidesOverflow(fit) > 0.5; });
  fill.innerHTML = keep;
  return out;
}"""


def measuring_deck(catalog: LayoutCatalog, theme_id: str) -> dict[str, Any]:
    """One slide per layout, every slot shown with a word in it (a list slot with all
    its items), so that each slot's box and fill node are on the page."""
    slides = []
    for layout_id, spec in catalog.items():
        slots: dict[str, Any] = {}
        for name, slot in spec.slots.items():
            if slot.kind is SlotKind.IMAGE:
                slots[name] = {"src": "measure.png", "alt": "Picture"}
            elif slot.kind in LIST_KINDS:
                slots[name] = ["Word"] * (slot.max_items or 1)
            else:
                slots[name] = sample_value(slot.kind, None, 1)
        slides.append({"id": layout_id, "layout": layout_id, "slots": slots})
    return {"version": 1, "theme": theme_id, "slides": slides}


def _html(kind: SlotKind, value: str) -> str:
    return block_html(value) if kind is SlotKind.TEXT else inline_html(value)


def _most_units(
    page: Any, layout: str, slot: str, kind: SlotKind, shape: str | None
) -> int:
    """The most units of the sample that fit, by rounds of candidates."""
    ceiling = MAX_UNITS if kind is not SlotKind.FIGURE else 64

    def fits(ks: list[int]) -> list[bool]:
        htmls = [_html(kind, sample_value(kind, shape, k)) for k in ks]
        return [not over for over in page.evaluate(_TRY_JS, [layout, slot, htmls])]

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


def measure_capacities(
    theme: str | Mapping[str, Any],
    catalog: LayoutCatalog | None = None,
    *,
    page: Any = None,
    margin: float = MARGIN,
) -> dict[str, dict[str, int]]:
    """Each counted slot's capacity for ``theme``, by layout then slot: the most
    characters that fit, minus ``margin``."""
    catalog = catalog if catalog is not None else load_catalog()
    data = _theme.load_theme(theme)
    if page is None:
        with chromium_page() as own:
            return measure_capacities(data, catalog, page=own, margin=margin)
    load(page, render_deck_html(measuring_deck(catalog, str(data["id"])), data))
    page.evaluate(OVERFLOW_JS)
    measured: dict[str, dict[str, int]] = {}
    for layout_id, spec in catalog.items():
        slots: dict[str, int] = {}
        for name, slot in spec.slots.items():
            if slot.kind not in COUNTED_KINDS:
                continue
            shapes = TEXT_SHAPES if slot.kind is SlotKind.TEXT else (None,)
            fit = min(
                characters(
                    sample_value(
                        slot.kind,
                        shape,
                        _most_units(page, layout_id, name, slot.kind, shape),
                    )
                )
                for shape in shapes
            )
            if fit < 1:
                raise ValueError(f"{layout_id}.{name}: not one word fits its box")
            slots[name] = max(1, math.floor(fit * (1 - margin)))
        if slots:
            measured[layout_id] = slots
    return measured


def write_capacities(
    theme_id: str,
    measured: Mapping[str, Mapping[str, int]],
    directory: Path = LAYOUTS_DIR,
) -> list[Path]:
    """``<directory>/<layout>/capacities/<theme>.json`` for each measured layout."""
    written = []
    for layout_id, slots in measured.items():
        path = directory / layout_id / CAPACITIES_DIR / f"{theme_id}.json"
        path.parent.mkdir(exist_ok=True)
        payload = {"theme": theme_id, "slots": dict(slots)}
        path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        written.append(path)
    return written


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--theme", action="append", help="a built-in theme id (default: every one)"
    )
    parser.add_argument(
        "--write", action="store_true", help="write capacities/<theme>.json"
    )
    args = parser.parse_args(argv)
    themes = args.theme or list(_theme.BUILTIN_THEMES)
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
                    + " ".join(f"{k}={v}" for k, v in slots.items())
                )
            print(f"{theme_id}: measured in {seconds:.1f} s")
            if args.write:
                for path in write_capacities(theme_id, measured):
                    print(f"Wrote {path}")
    print(f"Done in {time.monotonic() - started:.1f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())

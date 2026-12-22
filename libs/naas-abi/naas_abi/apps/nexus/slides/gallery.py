"""The stress gallery: every layout with each slot at 100 % of its capacity.

    python -m naas_abi.apps.nexus.slides.gallery --out <dir>     # captures, both themes

``stress_deck`` fills every slot of every layout, optional ones too, with the sample
text at the theme's capacity (a list slot with all its items, each at capacity), and a
picture in each image slot. ``gallery_problems`` renders it in Chromium and returns
every box that overflows; the test (``tests/gallery_test.py``) requires none, on both
themes, with text slots as paragraphs and as bullets. The captures are the visual
baseline: one PNG per layout and theme, and a contact sheet per theme.
"""

from __future__ import annotations

import argparse
import base64
import html
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from naas_abi.apps.nexus.slides import _theme
from naas_abi.apps.nexus.slides.browser import chromium_page, load, overflows
from naas_abi.apps.nexus.slides.capacities import (
    read_measured_capacities,
    resolve_capacities,
)
from naas_abi.apps.nexus.slides.render import (
    RenderOptions,
    render_document,
    render_slides,
)
from naas_abi.apps.nexus.slides.samples import TEXT_SHAPES, sample_value, units_within
from naas_abi.apps.nexus.slides.spec import (
    CANVAS_HEIGHT,
    CANVAS_WIDTH,
    LIST_KINDS,
    LayoutCatalog,
    SlotKind,
    load_catalog,
)

SHAPES = (*TEXT_SHAPES, "mixed")
CAPTURE_WIDTH = 1440
CONFIDENTIALITY = "Confidential"
# The contact sheet's order: a deck's, from its cover to its end.
SHEET_ORDER = (
    "cover",
    "agenda",
    "section",
    "title-subtitle",
    "frame",
    "one-column",
    "two-columns",
    "comparison",
    "three-columns",
    "four-cells",
    "text-picture",
    "key-figures",
    "closing",
    "blank",
)

# A quiet stand-in picture: flat shapes in greys, whatever the theme.
_PICTURE_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 600 600" preserveAspectRatio="xMidYMid slice">
<rect width="600" height="600" fill="#c9cdd2"/><circle cx="430" cy="170" r="70" fill="#e4e6e9"/>
<path d="M0 430 L170 270 L300 380 L420 300 L600 440 L600 600 L0 600 Z" fill="#9aa1a9"/>
<path d="M0 500 L220 400 L380 470 L600 420 L600 600 L0 600 Z" fill="#7b838c"/></svg>"""
# A neutral wordmark, for the chrome's logo boxes.
_LOGO_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 32">
<rect x="0" y="6" width="20" height="20" fill="{ink}"/>
<text x="28" y="23" font-family="Arial, Liberation Sans, sans-serif" font-size="18" font-weight="700" fill="{ink}">Logo</text></svg>"""


def _data_uri(svg: str) -> str:
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()


PICTURE = _data_uri(_PICTURE_SVG)
# Where the stress deck's pictures are, in the drive; the gallery resolves them.
PICTURE_PATH = "operations/slides/gallery/assets/picture.svg"


def gallery_assets(src: str) -> str | None:
    return PICTURE if src == PICTURE_PATH else None


def gallery_theme(theme: str | Mapping[str, Any]) -> dict[str, Any]:
    """The theme with a neutral logo, so that the captures show the chrome."""
    data = _theme.load_theme(theme)
    ink, background = data["palette"]["ink"], data["palette"]["background"]
    dark_on_light = _data_uri(
        _LOGO_SVG.format(ink=ink if not _theme.is_dark(data) else background)
    )
    light_on_dark = _data_uri(
        _LOGO_SVG.format(ink=ink if _theme.is_dark(data) else background)
    )
    return {**data, "logos": {"light": dark_on_light, "dark": light_on_dark}}


def stress_deck(
    theme_id: str, catalog: LayoutCatalog | None = None, shape: str = "mixed"
) -> dict[str, Any]:
    """One slide per layout, every slot at 100 % of the theme's capacity. ``shape``
    sets text slots as paragraphs (``prose``), bullets (``list``), or both in turn
    (``mixed``)."""
    catalog = catalog if catalog is not None else load_catalog()
    capacities = resolve_capacities(catalog, read_measured_capacities(theme_id))
    slides = []
    for layout_id, spec in catalog.items():
        slots: dict[str, Any] = {}
        texts = 0
        for name, slot in spec.slots.items():
            if slot.kind is SlotKind.IMAGE:
                slots[name] = {"src": PICTURE_PATH, "alt": "A landscape in grey"}
                continue
            capacity = capacities.of(layout_id, name) or 1
            form = None
            if slot.kind is SlotKind.TEXT:
                form = shape if shape != "mixed" else TEXT_SHAPES[texts % 2]
                texts += 1
            value = sample_value(
                slot.kind, form, units_within(slot.kind, form, capacity)
            )
            slots[name] = (
                [value] * (slot.max_items or 1) if slot.kind in LIST_KINDS else value
            )
        slides.append({"id": layout_id, "layout": layout_id, "slots": slots})
    return {"version": 1, "theme": theme_id, "slides": slides}


def stress_html(
    theme_id: str, shape: str = "mixed", catalog: LayoutCatalog | None = None
) -> str:
    """The stress deck in one document, each slide rendered alone: an agenda lists
    its own entries, not the stress deck's one section divider."""
    theme = gallery_theme(theme_id)
    options = RenderOptions(confidentiality=CONFIDENTIALITY)
    deck = stress_deck(theme_id, catalog, shape)
    sections = []
    for number, slide in enumerate(deck["slides"], start=1):
        sections += render_slides(
            {**deck, "slides": [slide]},
            theme,
            catalog=catalog,
            assets=gallery_assets,
            options=options,
            start=number,
        )
    return render_document(sections, theme, title="Stress gallery")


def gallery_problems(
    page: Any, theme_id: str, shape: str = "mixed", catalog: LayoutCatalog | None = None
) -> list[tuple[str | None, str | None, int | None, float]]:
    """Every box of the stress gallery that overflows: slide (the layout), slot, item,
    px."""
    load(page, stress_html(theme_id, shape, catalog))
    return overflows(page)


def capture(
    theme_id: str, out: Path, catalog: LayoutCatalog | None = None
) -> list[Path]:
    """``<out>/<theme>/<layout>.png`` at 1440 px wide (device scale 2) and the contact
    sheet ``<out>/<theme>/_sheet.png``."""
    catalog = catalog if catalog is not None else load_catalog()
    folder = out / theme_id
    folder.mkdir(parents=True, exist_ok=True)
    scale = CAPTURE_WIDTH / CANVAS_WIDTH
    height = round(CANVAS_HEIGHT * scale)
    written = []
    with chromium_page(CAPTURE_WIDTH, height, scale=2) as page:
        load(page, stress_html(theme_id, catalog=catalog))
        problems = overflows(page)
        if problems:
            print(f"{theme_id}: boxes overflow: {problems}", file=sys.stderr)
        page.add_style_tag(
            content=(
                "html,body{background:none}"
                f".deck{{display:block;padding:0;transform:scale({scale});transform-origin:0 0}}"
            )
        )
        page.evaluate(
            "() => { const s = document.createElement('style'); s.id = 'only'; document.head.append(s); }"
        )
        for layout_id in catalog:
            page.evaluate(
                "(id) => { document.getElementById('only').textContent ="
                ' `.slide{display:none}.slide[data-layout="${id}"]{display:block}`; }',
                layout_id,
            )
            path = folder / f"{layout_id}.png"
            page.screenshot(path=str(path))
            written.append(path)
        sheet = _sheet_html(
            theme_id,
            [
                (catalog[lid].name, folder / f"{lid}.png")
                for lid in _sheet_order(catalog)
            ],
        )
        page.set_viewport_size({"width": CAPTURE_WIDTH, "height": 1100})
        load(page, sheet)
        path = folder / "_sheet.png"
        page.screenshot(path=str(path), full_page=True)
        written.append(path)
    return written


def _sheet_order(catalog: LayoutCatalog) -> list[str]:
    rank = {lid: i for i, lid in enumerate(SHEET_ORDER)}
    return sorted(catalog, key=lambda lid: (rank.get(lid, len(rank)), lid))


def _sheet_html(theme_id: str, shots: list[tuple[str, Path]]) -> str:
    variables = _theme.to_css_variables(theme_id)
    cells = "".join(
        f'<figure><img src="data:image/png;base64,{base64.b64encode(p.read_bytes()).decode()}">'
        f"<figcaption>{html.escape(name)}</figcaption></figure>"
        for name, p in shots
    )
    return (
        f"<!DOCTYPE html><html><head><meta charset='utf-8'><style>{variables}"
        "body{margin:0;padding:40px;background:var(--slide-surface);"
        "font-family:var(--slide-font-body);color:var(--slide-ink-muted);font-size:13px}"
        "main{display:grid;grid-template-columns:repeat(4,1fr);gap:28px 24px}"
        "figure{margin:0}img{display:block;width:100%;box-shadow:0 0 0 1px rgba(0,0,0,.08)}"
        "figcaption{margin-top:8px}</style></head><body><main>"
        f"{cells}</main></body></html>"
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--theme", action="append")
    args = parser.parse_args(argv)
    for theme_id in args.theme or list(_theme.BUILTIN_THEMES):
        for path in capture(theme_id, args.out):
            print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())

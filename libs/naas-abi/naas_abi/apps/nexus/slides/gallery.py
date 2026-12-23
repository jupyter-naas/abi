"""The stress gallery: every layout with each slot at 100 % of its capacity.

    python -m naas_abi.apps.nexus.slides.gallery --out <dir>     # captures, both themes

``stress_deck`` fills every slot of every layout, optional ones too, with the sample
text at the theme's capacity (a list slot with all its items, each at capacity; a
structured slot with every field of every item at its preset's capacity), and a
picture in each image slot. A layout with a structured slot has one slide per preset.
Content slides are drawn under a tab bar of seven sections, each tab label at its
capacity, the third one active: the worst case of the bar.

``gallery_problems`` renders it in Chromium and returns every box that overflows; the
test (``tests/gallery_test.py``) requires none, on both themes, with text slots as
paragraphs and as bullets. The captures are the visual baseline: one PNG per layout
and theme, a contact sheet per theme, and a sequence of a realistic deck that shows
the tab bar follow the sections.
"""

from __future__ import annotations

import argparse
import base64
import html
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from naas_abi.apps.nexus.slides import pictures
from naas_abi.apps.nexus.slides.browser import chromium_page, load, overflows
from naas_abi.apps.nexus.slides.capacities import (
    Capacities,
    read_measured_capacities,
    resolve_capacities,
)
from naas_abi.apps.nexus.slides.chrome import MAX_TABS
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
    STRUCTURED_KINDS,
    LayoutCatalog,
    LayoutRole,
    LayoutSpec,
    PresetSpec,
    SlotKind,
    SlotSpec,
    load_catalog,
)
from naas_abi.apps.nexus.slides.theme import Logos, Theme, css_variables
from naas_abi.apps.nexus.slides.themes import BUILTIN_THEMES, as_theme, is_dark

SHAPES = (*TEXT_SHAPES, "mixed")
CAPTURE_WIDTH = 1440
CONFIDENTIALITY = "Confidential"
# The contact sheet's order: a deck's, from its cover to its end.
SHEET_ORDER = (
    "cover",
    "cover-image",
    "cover-image--light",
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
    "workflow",
    "graph",
    "org-chart",
    "profile",
    "closing",
    "blank",
)
# Where a content slide sits among the seven sections of the stress tab bar.
ACTIVE_TAB = 3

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


# Full-bleed pictures: a calm landscape, and a light, busy one (the scrim's hard case).
LANDSCAPE_PATH = "operations/slides/gallery/assets/landscape.png"
LIGHT_PATH = "operations/slides/gallery/assets/light.png"


def gallery_assets(src: str) -> str | None:
    if src == LANDSCAPE_PATH:
        return pictures.landscape()
    if src == LIGHT_PATH:
        return pictures.light_busy()
    return PICTURE if src == PICTURE_PATH else None


def gallery_theme(theme: str | Theme) -> Theme:
    """The theme with a neutral logo, so that the captures show the chrome."""
    data = as_theme(theme)
    ink, background = data.palette.ink, data.palette.background
    dark = is_dark(data)
    on_light = _data_uri(_LOGO_SVG.format(ink=background if dark else ink))
    on_dark = _data_uri(_LOGO_SVG.format(ink=ink if dark else background))
    return data.model_copy(update={"logos": Logos(light=on_light, dark=on_dark)})


def _text(kind: SlotKind, form: str | None, capacity: int) -> str:
    return sample_value(kind, form, units_within(kind, form, capacity))


def _structured_value(
    layout_id: str,
    name: str,
    slot: SlotSpec,
    preset: PresetSpec,
    capacities: Capacities,
    fill: float = 1.0,
) -> Any:
    fields = {
        f: _text(
            fs.kind,
            None,
            _filled(capacities.field(layout_id, name, preset.id, f) or 1, fill),
        )
        for f, fs in (slot.fields or {}).items()
    }
    if preset.count is not None:
        return [dict(fields) for _ in range(preset.count)]
    children = []
    for _ in range(preset.children or 0):
        child: dict[str, Any] = dict(fields)
        if preset.grandchildren:
            child["children"] = [dict(fields) for _ in range(preset.grandchildren)]
        children.append(child)
    return {**fields, "children": children}


def _filled(capacity: int, fill: float) -> int:
    return max(1, int(capacity * fill))


def _stress_slots(
    spec: LayoutSpec,
    capacities: Capacities,
    shape: str,
    preset_of: dict[str, PresetSpec],
    fill: float = 1.0,
) -> dict[str, Any]:
    """Every slot filled with the sample text at ``fill`` of its capacity (1: the
    stress gallery's 100 %); a list with all its items, or with three when not full."""
    slots: dict[str, Any] = {}
    texts = 0
    for name, slot in spec.slots.items():
        if slot.kind is SlotKind.IMAGE and name == "logo":
            continue  # the theme's logo stands in
        if slot.kind is SlotKind.IMAGE and spec.backdrop:
            slots[name] = {"src": LANDSCAPE_PATH, "alt": "Ridges under a pale sky"}
        elif slot.kind is SlotKind.IMAGE:
            slots[name] = {"src": PICTURE_PATH, "alt": "A landscape in grey"}
        elif slot.kind is SlotKind.CHOICE:
            continue
        elif slot.kind in STRUCTURED_KINDS:
            preset = preset_of[name]
            slots[name] = _structured_value(
                spec.id, name, slot, preset, capacities, fill
            )
            if slot.arranged_by and preset.arrangement:
                slots[slot.arranged_by] = preset.arrangement
        else:
            capacity = _filled(capacities.of(spec.id, name) or 1, fill)
            form = None
            if slot.kind is SlotKind.TEXT:
                form = shape if shape != "mixed" else TEXT_SHAPES[texts % 2]
                texts += 1
            value = _text(slot.kind, form, capacity)
            count = slot.max_items or 1
            if fill < 1:
                count = min(count, max(slot.min_items or 1, 3))
            slots[name] = [value] * count if slot.kind in LIST_KINDS else value
    return slots


def _showcase(spec: LayoutSpec, slot: SlotSpec) -> PresetSpec:
    if slot.arranged_by:
        default = spec.slots[slot.arranged_by].choices[0]
        return [p for p in slot.presets if p.arrangement == default][-1]
    return slot.presets[-1]


def stress_deck(
    theme_id: str,
    catalog: LayoutCatalog | None = None,
    shape: str = "mixed",
    *,
    every_preset: bool = True,
) -> dict[str, Any]:
    """One slide per layout, every slot at 100 % of the theme's capacity; and one per
    other preset of a structured slot (``<layout>--<preset>``). ``shape`` sets text
    slots as paragraphs (``prose``), bullets (``list``), or both in turn (``mixed``)."""
    catalog = catalog if catalog is not None else load_catalog()
    capacities = resolve_capacities(catalog, read_measured_capacities(theme_id))
    slides = []
    for layout_id, spec in catalog.items():
        structured = {n: s for n, s in spec.slots.items() if s.kind in STRUCTURED_KINDS}
        # The base slide shows each structured slot's fullest preset of its default
        # arrangement.
        base = {n: _showcase(spec, s) for n, s in structured.items()}
        slides.append(
            {
                "id": layout_id,
                "layout": layout_id,
                "slots": _stress_slots(spec, capacities, shape, base),
            }
        )
        if spec.backdrop:
            # The same cover on a light, busy picture: the scrim must hold.
            light = _stress_slots(spec, capacities, shape, base)
            for name, slot in spec.slots.items():
                if slot.kind is SlotKind.IMAGE:
                    light[name] = {"src": LIGHT_PATH, "alt": "Pale stripes and dots"}
            slides.append(
                {"id": f"{layout_id}--light", "layout": layout_id, "slots": light}
            )
        if not every_preset:
            continue
        for name, slot in structured.items():
            for preset in slot.presets:
                if preset is base[name]:
                    continue
                chosen = {**base, name: preset}
                slides.append(
                    {
                        "id": f"{layout_id}--{preset.id}",
                        "layout": layout_id,
                        "slots": _stress_slots(spec, capacities, shape, chosen),
                    }
                )
    return {"version": 1, "theme": theme_id, "slides": slides}


def _sample_preset(spec: LayoutSpec, slot: SlotSpec) -> PresetSpec:
    """A structured slot's middle preset, of its default arrangement."""
    presets = slot.presets
    if slot.arranged_by:
        default = spec.slots[slot.arranged_by].choices[0]
        presets = [p for p in presets if p.arrangement == default]
    return presets[len(presets) // 2]


SAMPLE_FILL = 0.4


def layout_samples(
    catalog: LayoutCatalog, capacities: Capacities, *, fill: float = SAMPLE_FILL
) -> dict[str, Any]:
    """One slide per layout, its id the layout's, every slot holding short sample
    text (``fill`` of its capacity) and the stand-in pictures (``gallery_assets``):
    the editor's layout gallery shows them rendered on the deck's theme (#2207)."""
    slides = []
    for layout_id, spec in catalog.items():
        presets = {
            n: _sample_preset(spec, s)
            for n, s in spec.slots.items()
            if s.kind in STRUCTURED_KINDS and s.presets
        }
        slots = _stress_slots(spec, capacities, "mixed", presets, fill)
        slides.append({"id": layout_id, "layout": layout_id, "slots": slots})
    return {"version": 1, "slides": slides}


def _stress_sections(catalog: LayoutCatalog, theme_id: str) -> list[dict[str, Any]]:
    """Seven sections, each tab label at its capacity."""
    capacities = resolve_capacities(catalog, read_measured_capacities(theme_id))
    section = next(s for s in catalog.values() if s.role is LayoutRole.SECTION)
    label = next(n for n, s in section.slots.items() if s.shown == "tabs")
    text = _text(SlotKind.CAPTION, None, capacities.of(section.id, label) or 1)
    return [
        {
            "id": f"tab-{rank}",
            "layout": section.id,
            "slots": {section.title_slot: f"Section {rank + 1}", label: text},
        }
        for rank in range(MAX_TABS)
    ]


def stress_html(
    theme_id: str,
    shape: str = "mixed",
    catalog: LayoutCatalog | None = None,
    *,
    every_preset: bool = True,
) -> str:
    """The stress deck in one document. A content slide is rendered after the third
    of seven stress sections (its tab bar full, the third tab active); any other slide
    alone (an agenda lists its own entries, a section is numbered 01)."""
    catalog = catalog if catalog is not None else load_catalog()
    theme = gallery_theme(theme_id)
    options = RenderOptions(confidentiality=CONFIDENTIALITY)
    deck = stress_deck(theme_id, catalog, shape, every_preset=every_preset)
    sections = _stress_sections(catalog, theme_id)
    out = []
    for number, slide in enumerate(deck["slides"], start=1):
        spec = catalog[slide["layout"]]
        if spec.tabs:
            slides = [*sections[:ACTIVE_TAB], slide, *sections[ACTIVE_TAB:]]
            rendered = render_slides(
                {**deck, "slides": slides},
                theme,
                catalog=catalog,
                assets=gallery_assets,
                options=options,
                start=number - ACTIVE_TAB,
            )
            out.append(rendered[ACTIVE_TAB])
        else:
            out += render_slides(
                {**deck, "slides": [slide]},
                theme,
                catalog=catalog,
                assets=gallery_assets,
                options=options,
                start=number,
            )
    return render_document(out, theme, title="Stress gallery")


def gallery_problems(
    page: Any, theme_id: str, shape: str = "mixed", catalog: LayoutCatalog | None = None
) -> list[tuple[str | None, str | None, int | None, float]]:
    """Every box of the stress gallery that overflows: slide (the layout, or
    ``<layout>--<preset>``), slot, item, px."""
    load(page, stress_html(theme_id, shape, catalog))
    return overflows(page)


# --- a realistic deck, to see the tab bar follow the sections ------------------------

SEQUENCE: list[dict[str, Any]] = [
    {
        "id": "s1",
        "layout": "cover",
        "slots": {
            "title": "Platform review 2026",
            "subtitle": "Where the platform stands, and what we build next",
            "date": "December 2026, leadership team",
            "picture": {"src": PICTURE_PATH, "alt": "A landscape in grey"},
        },
    },
    {
        "id": "s2",
        "layout": "agenda",
        "slots": {"title": "Agenda", "items": ["Where we stand", "What comes next"]},
    },
    {
        "id": "s3",
        "layout": "section",
        "slots": {
            "title": "Where we stand",
            "description": "A year of steady growth, and what it taught us.",
        },
    },
    {
        "id": "s4",
        "layout": "key-figures",
        "slots": {
            "title": "Usage doubled while costs stayed flat",
            "lead": "Three numbers sum up the year.",
            "figure_1": "2.1×",
            "label_1": "weekly active teams, year on year",
            "figure_2": "38 %",
            "label_2": "of requests now served in under a second",
            "figure_3": "0",
            "label_3": "major incidents since the move in March",
            "source": "Source: platform analytics, January to November 2026",
        },
    },
    {
        "id": "s5",
        "layout": "workflow",
        "slots": {
            "title": "Every change follows one path to production",
            "steps": [
                {"label": "Propose", "text": "A short note and an owner."},
                {"label": "Review", "text": "Two people read it within a day."},
                {"label": "Ship", "text": "Behind a flag, to one team first."},
                {"label": "Learn", "text": "Measure, then open it to everyone."},
            ],
        },
    },
    {
        "id": "s6",
        "layout": "section",
        "slots": {
            "title": "What comes next",
            "tab_label": "Next steps",
            "description": "Three bets for the coming year.",
        },
    },
    {
        "id": "s7",
        "layout": "three-columns",
        "slots": {
            "title": "Three bets for 2027",
            "lead": "Each one has an owner and a measure of success.",
            "header_1": "Simpler onboarding",
            "body_1": "A new team ships its first change on day one.",
            "header_2": "Faster reviews",
            "body_2": "- Half the time to a first review\n- Clear owners per area",
            "header_3": "Open data",
            "body_3": "Every team reads the same numbers, every morning.",
        },
    },
    {
        "id": "s8",
        "layout": "closing",
        "slots": {
            "title": "Thank you",
            "message": "Questions and ideas are welcome.\n\nplatform-team@example.org",
        },
    },
]


# The theme whose sequence opens on the cover on a picture.
IMAGE_COVER_THEME = "contrast"


def sequence_slides(theme_id: str) -> list[dict[str, Any]]:
    slides = [dict(s) for s in SEQUENCE]
    if theme_id == IMAGE_COVER_THEME:
        cover = slides[0]
        slots = {k: v for k, v in cover["slots"].items() if k != "picture"}
        slots["picture"] = {"src": LANDSCAPE_PATH, "alt": "Ridges under a pale sky"}
        slides[0] = {**cover, "layout": "cover-image", "slots": slots}
    return slides


def sequence_html(theme_id: str) -> str:
    deck = {"version": 1, "theme": theme_id, "slides": sequence_slides(theme_id)}
    theme = gallery_theme(theme_id)
    slides = render_slides(
        deck,
        theme,
        assets=gallery_assets,
        options=RenderOptions(confidentiality=CONFIDENTIALITY),
    )
    return render_document(slides, theme, title="Sequence")


# --- captures ------------------------------------------------------------------------


def _shoot_slides(
    page: Any, html_text: str, ids: list[str], folder: Path, prefix: str = ""
) -> dict[str, Path]:
    scale = CAPTURE_WIDTH / CANVAS_WIDTH
    load(page, html_text)
    page.add_style_tag(
        content=(
            "html,body{background:none}"
            f".deck{{display:block;padding:0;transform:scale({scale});transform-origin:0 0}}"
        )
    )
    page.evaluate(
        "() => { const s = document.createElement('style'); s.id = 'only'; document.head.append(s); }"
    )
    shots = {}
    for slide_id in ids:
        page.evaluate(
            "(id) => { document.getElementById('only').textContent ="
            ' `.slide{display:none}.slide[data-slide-id="${id}"]{display:block}`; }',
            slide_id,
        )
        path = folder / f"{prefix}{slide_id}.png"
        page.screenshot(path=str(path))
        shots[slide_id] = path
    return shots


def capture(
    theme_id: str, out: Path, catalog: LayoutCatalog | None = None
) -> list[Path]:
    """``<out>/<theme>/<layout>.png`` at 1440 px wide (device scale 2), the contact
    sheet ``_sheet.png`` and the sequence ``_sequence.png``."""
    catalog = catalog if catalog is not None else load_catalog()
    folder = out / theme_id
    folder.mkdir(parents=True, exist_ok=True)
    height = round(CANVAS_HEIGHT * CAPTURE_WIDTH / CANVAS_WIDTH)
    written = []
    with chromium_page(CAPTURE_WIDTH, height, scale=2) as page:
        html_text = stress_html(theme_id, catalog=catalog, every_preset=False)
        load(page, html_text)
        problems = overflows(page)
        if problems:
            print(f"{theme_id}: boxes overflow: {problems}", file=sys.stderr)
        order = _sheet_order(catalog)
        shots = _shoot_slides(page, html_text, order, folder)
        labels = {lid: catalog[lid.split("--")[0]].name for lid in order}
        labels.update(
            {
                lid: f"{labels[lid]}, light picture"
                for lid in order
                if lid.endswith("--light")
            }
        )
        written += shots.values()
        parts = folder / "_sequence"
        parts.mkdir(exist_ok=True)
        sequence = _shoot_slides(
            page, sequence_html(theme_id), [s["id"] for s in SEQUENCE], parts
        )
        page.set_viewport_size({"width": CAPTURE_WIDTH, "height": 400})
        sheets = {
            "_sheet.png": (
                _grid_html(theme_id, [(labels[lid], shots[lid]) for lid in order], 4)
            ),
            "_sequence.png": (
                _grid_html(
                    theme_id,
                    [
                        (f"{i}. {catalog[s['layout']].name}", sequence[s["id"]])
                        for i, s in enumerate(sequence_slides(theme_id), start=1)
                    ],
                    4,
                )
            ),
        }
        for name, sheet in sheets.items():
            load(page, sheet)
            path = folder / name
            page.screenshot(path=str(path), full_page=True)
            written.append(path)
    return written


def _sheet_order(catalog: LayoutCatalog) -> list[str]:
    """The layouts in a deck's order, each backdrop layout followed by its light
    picture variant."""
    rank = {lid: i for i, lid in enumerate(SHEET_ORDER)}
    ids = list(catalog) + [
        f"{lid}--light" for lid, spec in catalog.items() if spec.backdrop
    ]
    return sorted(ids, key=lambda lid: (rank.get(lid, len(rank)), lid))


def _grid_html(theme_id: str, shots: list[tuple[str, Path]], columns: int) -> str:
    variables = css_variables(as_theme(theme_id))
    root = "".join(f"{k}:{v};" for k, v in variables.items())
    cells = "".join(
        f'<figure><img src="data:image/png;base64,{base64.b64encode(p.read_bytes()).decode()}">'
        f"<figcaption>{html.escape(name)}</figcaption></figure>"
        for name, p in shots
    )
    return (
        f"<!DOCTYPE html><html><head><meta charset='utf-8'><style>:root{{{root}}}"
        "body{margin:0;padding:40px;background:var(--slide-surface);"
        "font-family:var(--slide-font-body);color:var(--slide-ink-muted);font-size:13px}"
        f"main{{display:grid;grid-template-columns:repeat({columns},1fr);gap:28px 24px}}"
        "figure{margin:0}img{display:block;width:100%;box-shadow:0 0 0 1px rgba(0,0,0,.08)}"
        "figcaption{margin-top:8px}</style></head><body><main>"
        f"{cells}</main></body></html>"
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--theme", action="append")
    args = parser.parse_args(argv)
    for theme_id in args.theme or list(BUILTIN_THEMES):
        for path in capture(theme_id, args.out):
            print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())

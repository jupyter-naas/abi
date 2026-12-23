"""``deck.json`` and a theme to one sealed HTML document.

    html = render_deck_html(deck, "default")                     # a built-in theme id
    html = render_deck_html(deck, theme, assets=resolve, options=RenderOptions(
        confidentiality="Confidential"))                       # a slides.theme Theme

The one render the editor (#2207), the render check (#2205) and the HTML export
(#2208) share. Each slide is a ``<section class="slide">`` of 1280×720 px in
``<main class="deck">``. Its layout's template (``layouts/<id>/slide.html``) places
elements (``elements/elements.html``) in the boxes of the layout's spec, one box per
filled slot (``data-slot``, ``data-kind``, ``data-fit``), and the master chrome
(``chrome.py``) adds the footer, the logo, the tab bar and the section number. The
theme reaches the page only as the ``--slide-*`` custom properties
(``slides.theme.to_css_variables``, #2203).

The document is self-contained: no script, no stylesheet or font to fetch, and images
only as the ``assets`` resolver gives them (a ``data:`` URI). An image it cannot
resolve is drawn as an empty tile with its alt text.

What is derived from the section dividers, never written: their numbers (01, 02…),
the agenda's entries and the tab bar of the content slides. A structured slot (a
workflow's steps, a graph's boxes, an organization chart, experiences) is placed by the
preset of its count or shape, its links drawn by ``connectors.py``.
"""

from __future__ import annotations

import html
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from markupsafe import Markup
from naas_abi.apps.nexus.slides.chrome import (
    FIELD_GAP,
    FOOTER,
    ITEM_PADDING,
    LOGO,
    MAX_TABS,
    SCRIM,
    SCRIM_TEXT_TOP,
    SCRIM_TOP_RATIO,
    SECTION_NUMBER,
    TAB_BAR,
    box_style,
    chrome_for,
    scrim_alpha,
    scrim_roles,
    tab_box,
)
from naas_abi.apps.nexus.slides.connectors import preset_links
from naas_abi.apps.nexus.slides.markdown import block_html, inline_html, plain_text
from naas_abi.apps.nexus.slides.schema_check import chosen, placed_items
from naas_abi.apps.nexus.slides.spec import (
    LAYOUTS_DIR,
    STRUCTURED_KINDS,
    Box,
    LayoutCatalog,
    LayoutRole,
    LayoutSpec,
    SlotKind,
    load_catalog,
)
from naas_abi.apps.nexus.slides.theme import Theme, to_css_variables
from naas_abi.apps.nexus.slides.themes import ThemeInput, as_theme, theme_logo

ELEMENTS_DIR = Path(__file__).resolve().parent / "elements"
SLIDE_TEMPLATE = "slide.html"
# The element stylesheets, the base first; any other one in the folder follows.
_CSS_FIRST = ("base", "title", "lead", "text", "heading", "figure", "caption")

# A drive path or URL to the ``src`` a sealed document can show (a data: URI), or
# None when it cannot be read.
AssetResolver = Callable[[str], str | None]


@dataclass(frozen=True)
class RenderOptions:
    # The mention in every slide's footer ("Confidential"), or none.
    confidentiality: str | None = None
    # The document's language, and its <title> (the cover's title by default).
    lang: str = "en"
    title: str | None = None
    # The editor's preview (#2207): every slot the layout places is drawn, an empty one
    # as an empty box marked ``data-empty`` (and an item's empty field too), so that it
    # can be filled where it sits. Never for a check or an export.
    editing: bool = False


def sealed_assets(src: str) -> str | None:
    """The default resolver: only what is already inside the document."""
    return src if src.startswith("data:") else None


def render_deck_html(
    deck: Mapping[str, Any],
    theme: ThemeInput,
    *,
    catalog: LayoutCatalog | None = None,
    layout_dirs: Sequence[Path] = (LAYOUTS_DIR,),
    assets: AssetResolver = sealed_assets,
    options: RenderOptions | None = None,
) -> str:
    """The whole deck, one HTML document."""
    options = options or RenderOptions()
    theme = as_theme(theme)
    slides = render_slides(
        deck,
        theme,
        catalog=catalog,
        layout_dirs=layout_dirs,
        assets=assets,
        options=options,
    )
    return render_document(
        slides, theme, title=options.title or _deck_title(deck), lang=options.lang
    )


def render_document(
    slides: Sequence[str],
    theme: ThemeInput,
    *,
    title: str | None = None,
    lang: str = "en",
) -> str:
    """Rendered slides (``render_slides``) in one HTML document, with the theme's
    custom properties and the element stylesheets."""
    theme = as_theme(theme)
    return (
        f'<!DOCTYPE html>\n<html lang="{html.escape(lang)}"'
        f' data-slides-theme="{html.escape(theme.id)}">\n<head>\n'
        '<meta charset="utf-8">\n<meta name="viewport" content="width=1280">\n'
        '<meta name="generator" content="Nexus Slides">\n'
        f"<title>{html.escape(title or 'Presentation')}</title>\n"
        f"<style>\n{to_css_variables(theme)}</style>\n"
        f"<style>{stylesheet()}</style>\n</head>\n<body>\n"
        f'<main class="deck">\n{"".join(slides)}</main>\n</body>\n</html>\n'
    )


def render_slides(
    deck: Mapping[str, Any],
    theme: ThemeInput,
    *,
    catalog: LayoutCatalog | None = None,
    layout_dirs: Sequence[Path] = (LAYOUTS_DIR,),
    assets: AssetResolver = sealed_assets,
    options: RenderOptions | None = None,
    start: int = 1,
) -> list[str]:
    """Each slide's ``<section>``, in deck order, numbered from ``start``."""
    options = options or RenderOptions()
    theme = as_theme(theme)
    catalog = catalog if catalog is not None else _builtin_catalog(tuple(layout_dirs))
    env = _environment(tuple(str(d) for d in layout_dirs))
    elements = env.get_template("elements.html").module
    slides = [s for s in deck.get("slides") or [] if isinstance(s, Mapping)]
    numbers = section_numbers(slides, catalog)
    agenda = agenda_entries(slides, catalog)
    tabs = tab_entries(slides, catalog)
    logo = _logo_src(theme, assets)
    logo_on_ink = _logo_src(theme, assets, on_ink=True)
    scrim = _scrim(theme)
    out = []
    current: int | None = None
    for index, slide in enumerate(slides, start=start):
        spec = catalog.get(str(slide.get("layout")))
        if spec is None:
            out.append(_unknown_slide(slide, index))
            continue
        if spec.role is LayoutRole.SECTION:
            current = 0 if current is None else current + 1
        values = slide.get("slots") if isinstance(slide.get("slots"), Mapping) else {}
        body = env.get_template(f"{spec.id}/{SLIDE_TEMPLATE}").render(
            slot=_slot_placer(
                slide, spec, values, elements, assets, logo, editing=options.editing
            ),
            spec=spec,
            agenda=agenda,
            scrim=lambda: scrim,
        )
        out.append(
            _section(
                slide,
                spec,
                index,
                body.strip(),
                logo_on_ink if spec.backdrop else logo,
                options,
                tabs=tabs if spec.tabs else [],
                active=current,
                number=numbers.get(str(slide.get("id"))),
                theme=theme,
            )
        )
    return out


def stylesheet() -> str:
    """Every element's stylesheet, the base first."""
    return _stylesheet(str(ELEMENTS_DIR))


@lru_cache(maxsize=4)
def _stylesheet(directory: str) -> str:
    files = {path.stem: path for path in Path(directory).glob("*.css")}
    order = [n for n in _CSS_FIRST if n in files] + sorted(set(files) - set(_CSS_FIRST))
    return "\n".join(files[name].read_text(encoding="utf-8").strip() for name in order)


# --- the deck's structure: section numbers, the agenda, the tabs -------------------------


def _spec_of(slide: Mapping[str, Any], catalog: LayoutCatalog) -> LayoutSpec | None:
    return catalog.get(str(slide.get("layout")))


def _sections(
    slides: Iterable[Mapping[str, Any]], catalog: LayoutCatalog
) -> list[tuple[Mapping[str, Any], LayoutSpec]]:
    found = []
    for slide in slides:
        spec = _spec_of(slide, catalog)
        if spec is not None and spec.role is LayoutRole.SECTION:
            found.append((slide, spec))
    return found


def _value(slide: Mapping[str, Any], name: str | None) -> str:
    values = slide.get("slots")
    value = values.get(name) if isinstance(values, Mapping) and name else None
    return str(value) if isinstance(value, str) else ""


def section_numbers(
    slides: Iterable[Mapping[str, Any]], catalog: LayoutCatalog
) -> dict[str, str]:
    """Each section divider's number, by slide id: its rank in the deck (01, 02…)."""
    return {
        str(slide.get("id")): f"{rank:02d}"
        for rank, (slide, _) in enumerate(_sections(slides, catalog), start=1)
    }


def agenda_entries(
    slides: Iterable[Mapping[str, Any]], catalog: LayoutCatalog
) -> list[dict[str, str]]:
    """What an agenda lists: the section dividers' numbers and titles, in order; a
    deck without one lists its first agenda's own entries."""
    slides = list(slides)
    entries = [
        {"number": f"{rank:02d}", "text": _value(slide, spec.title_slot)}
        for rank, (slide, spec) in enumerate(_sections(slides, catalog), start=1)
    ]
    if entries:
        return entries
    for slide in slides:
        spec = _spec_of(slide, catalog)
        if spec is not None and spec.entries_slot:
            items = (slide.get("slots") or {}).get(spec.entries_slot) or []
            return [
                {"number": f"{rank:02d}", "text": str(item)}
                for rank, item in enumerate(items, start=1)
            ]
    return []


def tab_entries(
    slides: Iterable[Mapping[str, Any]], catalog: LayoutCatalog
) -> list[dict[str, str]]:
    """The tab bar: one tab per section divider, at most MAX_TABS, labelled by its
    tab label, else its title."""
    tabs = []
    for rank, (slide, spec) in enumerate(_sections(slides, catalog), start=1):
        label_slot = next((n for n, s in spec.slots.items() if s.shown == "tabs"), None)
        label = _value(slide, label_slot) or _value(slide, spec.title_slot)
        tabs.append({"number": f"{rank:02d}", "label": label})
    return tabs[:MAX_TABS]


def sync_agenda(
    deck: Mapping[str, Any], catalog: LayoutCatalog | None = None
) -> dict[str, Any]:
    """The deck with every agenda's entries set to the section dividers' titles, the
    rule of the structure check: what a writer calls after moving sections."""
    catalog = catalog if catalog is not None else load_catalog()
    slides = [dict(s) for s in deck.get("slides") or [] if isinstance(s, Mapping)]
    if not _sections(slides, catalog):
        return {**deck, "slides": slides}
    titles = [e["text"] for e in agenda_entries(slides, catalog)]
    for slide in slides:
        spec = _spec_of(slide, catalog)
        if spec is not None and spec.entries_slot:
            slide["slots"] = {**(slide.get("slots") or {}), spec.entries_slot: titles}
    return {**deck, "slides": slides}


# --- one slide --------------------------------------------------------------------------


def _empty(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, Mapping):
        return not value
    if isinstance(value, (list, tuple)):
        return not value
    return False


def _relative(box: Box, area: Box) -> str:
    return box_style(Box(x=box.x - area.x, y=box.y - area.y, w=box.w, h=box.h))


def _structured(
    slide: Mapping[str, Any],
    spec: LayoutSpec,
    name: str,
    value: Any,
    *,
    editing: bool = False,
) -> dict[str, Any] | None:
    """What a structured element draws: its preset, each item's box (relative to the
    slot's area), its number and fields, and its links as SVG paths. ``editing`` draws
    an item's empty fields too, marked ``empty``."""
    slot = spec.slots[name]
    preset = slot.preset_for(value, chosen(slide, spec, name))
    if preset is None or slot.box is None:
        return None
    area = slot.box
    items = []
    for number, (key, item) in enumerate(placed_items(value), start=1):
        fields = []
        for f, fs in (slot.fields or {}).items():
            text = item.get(f)
            filled = isinstance(text, str) and bool(text.strip())
            if filled or editing:
                fields.append(
                    {
                        "name": f,
                        "kind": fs.kind.value,
                        "value": text if filled else "",
                        "empty": not filled,
                    }
                )
        items.append(
            {
                "key": key,
                "number": f"{number:02d}",
                "depth": 0 if key == "root" else key.count(".") + 1,
                "style": _relative(preset.boxes[key], area),
                "fields": fields,
            }
        )
    directed = spec.id == "workflow"
    paths, heads = [], []
    for link in preset_links(preset, slot.kind):
        points = [(x - area.x, y - area.y) for x, y in link["points"]]
        if directed:
            points, head = _arrowhead(points)
            heads.append(head)
        paths.append(" ".join(f"{x:g},{y:g}" for x, y in points))
    return {
        "preset": preset.id,
        "items": items,
        "links": paths,
        "heads": heads,
        "directed": directed,
        "width": area.w,
        "height": area.h,
    }


ARROW_LENGTH = 9
ARROW_HALF_WIDTH = 4.5


def _arrowhead(
    points: list[tuple[float, float]],
) -> tuple[list[tuple[float, float]], str]:
    """The line shortened by the head's length, and the head: a triangle whose tip is
    the line's end."""
    (x0, y0), (x1, y1) = points[-2], points[-1]
    length = ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5 or 1
    ux, uy = (x1 - x0) / length, (y1 - y0) / length
    bx, by = x1 - ux * ARROW_LENGTH, y1 - uy * ARROW_LENGTH
    left = (bx - uy * ARROW_HALF_WIDTH, by + ux * ARROW_HALF_WIDTH)
    right = (bx + uy * ARROW_HALF_WIDTH, by - ux * ARROW_HALF_WIDTH)
    head = " ".join(f"{x:.1f},{y:.1f}" for x, y in ((x1, y1), left, right))
    return [*points[:-1], (bx, by)], head


def _slot_placer(
    slide: Mapping[str, Any],
    spec: LayoutSpec,
    values: Mapping[str, Any],
    elements: Any,
    assets: AssetResolver,
    logo: str | None,
    *,
    editing: bool = False,
) -> Callable[..., Markup]:
    missing = object()

    def slot(
        name: str,
        element: str,
        *,
        value: Any = missing,
        anchor: str = "top",
        align: str = "start",
        tone: str = "ink",
        **options: Any,
    ) -> Markup:
        slot_spec = spec.slots[name]
        if value is missing:
            value = values.get(name)
        extra = ""
        empty = _empty(value) and element not in ("logo", "entries")
        if empty and editing:
            # The editor's empty box: the element with nothing in it, where it sits.
            extra = " data-empty"
            if slot_spec.kind in STRUCTURED_KINDS:
                inner = Markup("")
            elif element == "picture":
                inner = macro_call(elements, element, {}, src=None)
            elif element == "bullets":
                inner = macro_call(elements, element, [""], **options)
            else:
                inner = macro_call(elements, element, "", **options)
        elif element == "logo":
            src = (
                assets(str(value.get("src")))
                if isinstance(value, Mapping) and value.get("src")
                else logo
            )
            if not src:
                return Markup("")
            inner = macro_call(elements, element, value or {}, src=src)
        elif _empty(value):
            return Markup("")
        elif slot_spec.kind in STRUCTURED_KINDS:
            drawn = _structured(slide, spec, name, value, editing=editing)
            if drawn is None:
                return Markup("")
            inner = macro_call(elements, element, drawn)
            extra = f' data-preset="{drawn["preset"]}"'
        elif element == "picture":
            src = str(value.get("src") or "")
            inner = macro_call(
                elements, element, value, src=assets(src) if src else None
            )
        elif element == "entries":
            inner = macro_call(elements, element, value, options["rows"])
        else:
            inner = macro_call(elements, element, value, **options)
        classes = ["slot", f"slot--{name.replace('_', '-')}"]
        if anchor != "top":
            classes.append(f"slot--{anchor}")
        if align != "start":
            classes.append(f"slot--{align}")
        if tone != "ink":
            classes.append(f"slot--{tone}")
        structured = slot_spec.kind in STRUCTURED_KINDS
        if structured:
            classes.append("slot--structured")
        fit = "" if structured else " data-fit"
        assert slot_spec.box is not None
        # The slot's name and options come from the locked template, its box from the
        # spec, and ``inner`` from an autoescaped macro: no deck text is unescaped.
        return Markup(  # nosec B704
            f'<div class="{" ".join(classes)}" data-slot="{name}"'
            f' data-kind="{slot_spec.kind.value}"{fit}{extra}'
            f' style="{box_style(slot_spec.box)}">{inner}</div>'
        )

    return slot


def macro_call(elements: Any, element: str, *args: Any, **kwargs: Any) -> Markup:
    return getattr(elements, element)(*args, **kwargs)


def _tab_bar(tabs: list[dict[str, str]], active: int | None) -> str:
    """The deck's sections as tabs; the current section's the active one."""
    if not tabs:
        return ""
    cells = []
    for index, tab in enumerate(tabs):
        on = index == active
        state = ' aria-current="true"' if on else ""
        classes = "chrome-tab chrome-tab--active" if on else "chrome-tab"
        cells.append(
            f'<li class="{classes}" data-tab="{index + 1}" data-fit{state}'
            f' style="{box_style(tab_box(index))}">'
            f'<span class="chrome-tab__label" data-fill>{inline_html(tab["label"])}</span></li>'
        )
    return (
        f'<nav class="chrome-tabs" data-chrome="tabs" style="{box_style(TAB_BAR)}"'
        f' aria-label="Sections"><ol>{"".join(cells)}</ol></nav>'
    )


def _section(
    slide: Mapping[str, Any],
    spec: LayoutSpec,
    index: int,
    body: str,
    logo: str | None,
    options: RenderOptions,
    *,
    tabs: list[dict[str, str]],
    active: int | None,
    number: str | None,
    theme: Theme,
) -> str:
    slide_id = html.escape(str(slide.get("id") or index))
    chrome = chrome_for(spec.role)
    parts = []
    bar = _tab_bar(tabs, active)
    if bar:
        parts.append(bar)
    if number is not None:
        parts.append(
            f'<div class="chrome-number" data-chrome="section-number"'
            f' style="{box_style(SECTION_NUMBER)}"><p class="el-figure">{number}</p></div>'
        )
    if body:
        parts.append(body)
    if chrome.logo and logo:
        parts.append(
            f'<div class="chrome-logo" data-chrome="logo" style="{box_style(LOGO)}">'
            f'<img src="{html.escape(logo)}" alt=""></div>'
        )
    footer = _footer(chrome, index, logo, options, inverse=spec.backdrop)
    if footer:
        parts.append(footer)
    variables = f"--el-item-padding:{ITEM_PADDING}px;--el-field-gap:{FIELD_GAP}px"
    if spec.backdrop:
        scrim_role, text_role = scrim_roles(theme)
        variables += (
            f";--el-scrim-tone:var({scrim_role});--el-on-scrim:var({text_role})"
        )
    return (
        f'<section class="slide slide--{spec.id}" id="slide-{slide_id}"'
        f' data-slide-id="{slide_id}" data-layout="{spec.id}"'
        f' data-role="{spec.role.value}" aria-label="Slide {index}"'
        f' style="{variables}">\n' + "\n".join(parts) + "\n</section>\n"
    )


def _footer(
    chrome: Any,
    index: int,
    logo: str | None,
    options: RenderOptions,
    *,
    inverse: bool = False,
) -> str:
    start = (
        f'<span class="chrome-footer__logo" data-chrome="footer-logo">'
        f'<img src="{html.escape(logo)}" alt=""></span>'
        if chrome.footer_logo and logo
        else ""
    )
    end = []
    if options.confidentiality:
        end.append(
            f'<span data-chrome="confidentiality">{html.escape(options.confidentiality)}</span>'
        )
    if chrome.slide_number:
        end.append(
            f'<span class="chrome-footer__number" data-chrome="slide-number">{index}</span>'
        )
    if not (chrome.footer and (start or end)):
        return ""
    return (
        f'<footer class="chrome-footer{" chrome-footer--inverse" if inverse else ""}"'
        f' data-chrome="footer" style="{box_style(FOOTER)}">'
        f'{start}<span class="chrome-footer__end">{"".join(end)}</span></footer>'
    )


def _unknown_slide(slide: Mapping[str, Any], index: int) -> str:
    slide_id = html.escape(str(slide.get("id") or index))
    layout = html.escape(str(slide.get("layout")))
    return (
        f'<section class="slide" id="slide-{slide_id}" data-slide-id="{slide_id}"'
        f' data-layout="{layout}" data-unknown-layout aria-label="Slide {index}"></section>\n'
    )


def _deck_title(deck: Mapping[str, Any]) -> str | None:
    for slide in deck.get("slides") or []:
        if isinstance(slide, Mapping) and str(slide.get("layout", "")).startswith(
            "cover"
        ):
            title = (slide.get("slots") or {}).get("title")
            if isinstance(title, str) and title.strip():
                return plain_text(title)
    return None


def _scrim(theme: Theme) -> Markup:
    """The dark scrim over a full-bleed picture: its role and opacity from the theme
    (``chrome.scrim_roles``, ``chrome.scrim_alpha``)."""
    variables = (
        f"--el-scrim:{scrim_alpha(theme):g};--el-scrim-top:{SCRIM_TOP_RATIO:g};"
        f"--el-scrim-from:{SCRIM_TEXT_TOP / SCRIM.h * 100:g}%"
    )
    return Markup(  # nosec B704 - numbers and the chrome's box only
        f'<div class="chrome-scrim" data-chrome="scrim" aria-hidden="true"'
        f' style="{box_style(SCRIM)};{variables}"></div>'
    )


def _logo_src(
    theme: Theme, assets: AssetResolver, *, on_ink: bool = False
) -> str | None:
    """The theme's logo for its background, or, ``on_ink``, for the dark scrim of a
    full-bleed picture: the dark logo, falling back to the light one."""
    if on_ink:
        logo = theme.logos.dark or theme.logos.light
    else:
        logo = theme_logo(theme)
    if not logo:
        return None
    return logo if logo.startswith("data:") else assets(logo)


def layout_catalog(layout_dirs: Sequence[Path] = (LAYOUTS_DIR,)) -> LayoutCatalog:
    """The layouts the render reads from ``layout_dirs``: the first one's win."""
    return _builtin_catalog(tuple(layout_dirs))


def logo_src(
    theme: ThemeInput, assets: AssetResolver = sealed_assets, *, on_ink: bool = False
) -> str | None:
    """The logo the chrome draws: ``src`` of the theme's logo, or None."""
    return _logo_src(as_theme(theme), assets, on_ink=on_ink)


@lru_cache(maxsize=8)
def _builtin_catalog(layout_dirs: tuple[Path, ...]) -> LayoutCatalog:
    specs = {}
    for directory in reversed(layout_dirs):
        specs.update(dict(load_catalog(directory)))
    return LayoutCatalog(specs)


@lru_cache(maxsize=8)
def _environment(layout_dirs: tuple[str, ...]) -> Environment:
    env = Environment(
        loader=FileSystemLoader([*layout_dirs, str(ELEMENTS_DIR)]),
        autoescape=True,
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    # inline_html and block_html escape the text and emit only the subset's tags.
    env.filters["inline"] = lambda value: Markup(inline_html(str(value)))  # nosec B704
    env.filters["block"] = lambda value: Markup(block_html(str(value)))  # nosec B704
    return env


__all__ = [
    "AssetResolver",
    "RenderOptions",
    "SlotKind",
    "agenda_entries",
    "layout_catalog",
    "logo_src",
    "render_deck_html",
    "render_document",
    "render_slides",
    "section_numbers",
    "stylesheet",
    "sync_agenda",
    "tab_entries",
]

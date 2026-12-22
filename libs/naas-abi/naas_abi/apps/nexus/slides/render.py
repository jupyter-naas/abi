"""``deck.json`` and a theme to one sealed HTML document.

    html = render_deck_html(deck, "default")                       # a theme id
    html = render_deck_html(deck, theme_json, assets=resolve, options=RenderOptions(
        confidentiality="Confidential"))

The one render the editor (#2207), the render check (#2205) and the HTML export
(#2208) share. Each slide is a ``<section class="slide">`` of 1280×720 px in
``<main class="deck">``. Its layout's template (``layouts/<id>/slide.html``) places
elements (``elements/elements.html``) in the boxes of the layout's spec, one box per
filled slot (``data-slot``, ``data-kind``, ``data-fit``), and the master chrome
(``chrome.py``) adds the footer and the logo. The theme reaches the page only as the
``--slide-*`` custom properties (``_theme.py``, then ``slides.theme``, #2203).

The document is self-contained: no script, no stylesheet or font to fetch, and images
only as the ``assets`` resolver gives them (a ``data:`` URI). An image it cannot
resolve is drawn as an empty tile with its alt text.

Section dividers are numbered (01, 02…) when their ``number`` slot is empty, and an
agenda lists the deck's section dividers, as the structure rule requires; a deck
without one lists the agenda's own entries.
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
from naas_abi.apps.nexus.slides import _theme
from naas_abi.apps.nexus.slides.chrome import FOOTER, LOGO, box_style, chrome_for
from naas_abi.apps.nexus.slides.markdown import block_html, inline_html, plain_text
from naas_abi.apps.nexus.slides.spec import (
    LAYOUTS_DIR,
    LayoutCatalog,
    LayoutRole,
    LayoutSpec,
    load_catalog,
)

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


def sealed_assets(src: str) -> str | None:
    """The default resolver: only what is already inside the document."""
    return src if src.startswith("data:") else None


def render_deck_html(
    deck: Mapping[str, Any],
    theme: str | Mapping[str, Any],
    *,
    catalog: LayoutCatalog | None = None,
    layout_dirs: Sequence[Path] = (LAYOUTS_DIR,),
    assets: AssetResolver = sealed_assets,
    options: RenderOptions | None = None,
) -> str:
    """The whole deck, one HTML document."""
    options = options or RenderOptions()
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
    theme: str | Mapping[str, Any],
    *,
    title: str | None = None,
    lang: str = "en",
) -> str:
    """Rendered slides (``render_slides``) in one HTML document, with the theme's
    custom properties and the element stylesheets."""
    theme_id = str(_theme.load_theme(theme).get("id") or "")
    return (
        f'<!DOCTYPE html>\n<html lang="{html.escape(lang)}"'
        f' data-slides-theme="{html.escape(theme_id)}">\n<head>\n'
        '<meta charset="utf-8">\n<meta name="viewport" content="width=1280">\n'
        '<meta name="generator" content="Nexus Slides">\n'
        f"<title>{html.escape(title or 'Presentation')}</title>\n"
        f"<style>{_theme.to_css_variables(theme)}</style>\n"
        f"<style>{stylesheet()}</style>\n</head>\n<body>\n"
        f'<main class="deck">\n{"".join(slides)}</main>\n</body>\n</html>\n'
    )


def render_slides(
    deck: Mapping[str, Any],
    theme: str | Mapping[str, Any],
    *,
    catalog: LayoutCatalog | None = None,
    layout_dirs: Sequence[Path] = (LAYOUTS_DIR,),
    assets: AssetResolver = sealed_assets,
    options: RenderOptions | None = None,
    start: int = 1,
) -> list[str]:
    """Each slide's ``<section>``, in deck order, numbered from ``start``."""
    options = options or RenderOptions()
    catalog = catalog if catalog is not None else _builtin_catalog(tuple(layout_dirs))
    env = _environment(tuple(str(d) for d in layout_dirs))
    elements = env.get_template("elements.html").module
    slides = [s for s in deck.get("slides") or [] if isinstance(s, Mapping)]
    numbers = section_numbers(slides, catalog)
    agenda = agenda_entries(slides, catalog)
    logo = _logo_src(theme, assets)
    out = []
    for index, slide in enumerate(slides, start=start):
        spec = catalog.get(str(slide.get("layout")))
        if spec is None:
            out.append(_unknown_slide(slide, index))
            continue
        values = slide.get("slots") if isinstance(slide.get("slots"), Mapping) else {}
        body = env.get_template(f"{spec.id}/{SLIDE_TEMPLATE}").render(
            slot=_slot_placer(spec, values, elements, assets),
            spec=spec,
            agenda=agenda,
            section_number=numbers.get(str(slide.get("id"))),
        )
        out.append(_section(slide, spec, index, body.strip(), logo, options))
    return out


def stylesheet() -> str:
    """Every element's stylesheet, the base first."""
    return _stylesheet(str(ELEMENTS_DIR))


@lru_cache(maxsize=4)
def _stylesheet(directory: str) -> str:
    files = {path.stem: path for path in Path(directory).glob("*.css")}
    order = [n for n in _CSS_FIRST if n in files] + sorted(set(files) - set(_CSS_FIRST))
    return "\n".join(files[name].read_text(encoding="utf-8").strip() for name in order)


# --- the deck's structure: section numbers and the agenda ---------------------------


def _role(slide: Mapping[str, Any], catalog: LayoutCatalog) -> LayoutRole | None:
    spec = catalog.get(str(slide.get("layout")))
    return spec.role if spec else None


def section_numbers(
    slides: Iterable[Mapping[str, Any]], catalog: LayoutCatalog
) -> dict[str, str]:
    """Each section divider's number, by slide id: its own, else its rank (01, 02…)."""
    numbers: dict[str, str] = {}
    rank = 0
    for slide in slides:
        if _role(slide, catalog) is not LayoutRole.SECTION:
            continue
        rank += 1
        values = slide.get("slots") or {}
        own = values.get("number") if isinstance(values, Mapping) else None
        numbers[str(slide.get("id"))] = str(own).strip() if own else f"{rank:02d}"
    return numbers


def agenda_entries(
    slides: Iterable[Mapping[str, Any]], catalog: LayoutCatalog
) -> list[dict[str, str]]:
    """What an agenda lists: the section dividers' numbers and titles, in order; a
    deck without one lists its first agenda's own entries."""
    slides = list(slides)
    numbers = section_numbers(slides, catalog)
    entries = []
    for slide in slides:
        spec = catalog.get(str(slide.get("layout")))
        if spec is None or spec.role is not LayoutRole.SECTION or not spec.title_slot:
            continue
        values = slide.get("slots") or {}
        title = values.get(spec.title_slot) if isinstance(values, Mapping) else None
        entries.append(
            {"number": numbers[str(slide.get("id"))], "text": str(title or "")}
        )
    if entries:
        return entries
    for slide in slides:
        spec = catalog.get(str(slide.get("layout")))
        if spec is not None and spec.entries_slot:
            items = (slide.get("slots") or {}).get(spec.entries_slot) or []
            return [
                {"number": f"{rank:02d}", "text": str(item)}
                for rank, item in enumerate(items, start=1)
            ]
    return []


def sync_agenda(
    deck: Mapping[str, Any], catalog: LayoutCatalog | None = None
) -> dict[str, Any]:
    """The deck with every agenda's entries set to the section dividers' titles, the
    rule of the structure check: what a writer calls after moving sections."""
    catalog = catalog if catalog is not None else load_catalog()
    slides = [dict(s) for s in deck.get("slides") or [] if isinstance(s, Mapping)]
    titles = [e["text"] for e in agenda_entries(slides, catalog)]
    for slide in slides:
        spec = catalog.get(str(slide.get("layout")))
        if (
            spec is not None
            and spec.entries_slot
            and any(_role(s, catalog) is LayoutRole.SECTION for s in slides)
        ):
            slide["slots"] = {**(slide.get("slots") or {}), spec.entries_slot: titles}
    return {**deck, "slides": slides}


# --- one slide --------------------------------------------------------------------------


def _empty(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, Mapping):
        return not value.get("src")
    if isinstance(value, (list, tuple)):
        return not value
    return False


def _slot_placer(
    spec: LayoutSpec, values: Mapping[str, Any], elements: Any, assets: AssetResolver
) -> Callable[..., Markup]:
    missing = object()

    def slot(
        name: str,
        element: str,
        *,
        value: Any = missing,
        anchor: str = "top",
        align: str = "start",
        **options: Any,
    ) -> Markup:
        slot_spec = spec.slots[name]
        if value is missing:
            value = values.get(name)
        if _empty(value):
            return Markup("")
        macro = getattr(elements, element)
        if element == "picture":
            src = str(value.get("src") or "")
            inner = macro(value, src=assets(src) if src else None)
        elif element == "entries":
            inner = macro(value, options["rows"])
        else:
            inner = macro(value, **options)
        classes = ["slot", f"slot--{name.replace('_', '-')}"]
        if anchor != "top":
            classes.append(f"slot--{anchor}")
        if align != "start":
            classes.append(f"slot--{align}")
        # The slot's name and options come from the locked template, its box from the
        # spec, and ``inner`` from an autoescaped macro: no deck text is unescaped.
        return Markup(  # nosec B704
            f'<div class="{" ".join(classes)}" data-slot="{name}"'
            f' data-kind="{slot_spec.kind.value}" data-fit'
            f' style="{box_style(slot_spec.box)}">{inner}</div>'
        )

    return slot


def _section(
    slide: Mapping[str, Any],
    spec: LayoutSpec,
    index: int,
    body: str,
    logo: str | None,
    options: RenderOptions,
) -> str:
    slide_id = html.escape(str(slide.get("id") or index))
    chrome = chrome_for(spec.role)
    parts = [body] if body else []
    if chrome.logo and logo:
        parts.append(
            f'<div class="chrome-logo" data-chrome="logo" style="{box_style(LOGO)}">'
            f'<img src="{html.escape(logo)}" alt=""></div>'
        )
    footer = _footer(chrome, index, logo, options)
    if footer:
        parts.append(footer)
    return (
        f'<section class="slide slide--{spec.id}" id="slide-{slide_id}"'
        f' data-slide-id="{slide_id}" data-layout="{spec.id}"'
        f' data-role="{spec.role.value}" aria-label="Slide {index}">\n'
        + "\n".join(parts)
        + "\n</section>\n"
    )


def _footer(chrome: Any, index: int, logo: str | None, options: RenderOptions) -> str:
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
        f'<footer class="chrome-footer" data-chrome="footer" style="{box_style(FOOTER)}">'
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
        if isinstance(slide, Mapping) and slide.get("layout") == "cover":
            title = (slide.get("slots") or {}).get("title")
            if isinstance(title, str) and title.strip():
                return plain_text(title)
    return None


def _logo_src(theme: str | Mapping[str, Any], assets: AssetResolver) -> str | None:
    logo = _theme.theme_logo(theme)
    if not logo:
        return None
    return logo if logo.startswith("data:") else assets(logo)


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

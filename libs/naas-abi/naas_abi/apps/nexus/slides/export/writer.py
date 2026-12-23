"""``deck.json`` to a native PPTX, on the themed master.

    pptx = deck_to_pptx(deck, theme, assets=resolve, facts=render_facts(browser, html))

Each slide is added on its layout's slide layout (``spec.pptx_layout``) and each slot
filled in the placeholder of its idx (``spec.slots[name].pptx.idx``): text as runs
(bold, italic, links, bullets; ``runs.py``) that inherit the placeholder's theme font,
size and scheme colour, a picture cropped to its box with its alt text. An empty
optional slot leaves no placeholder behind, as the HTML draws nothing there.

What has no placeholder is drawn per slide in native shapes, every one a square
rectangle (no rounded corner), its colours scheme colours:

- the tab bar of the content slides (``chrome.TAB_BAR``, ``chrome.tab_box``): the band
  on the surface, the active tab filled with the background under an accent rule;
- a section divider's number (``chrome.SECTION_NUMBER``);
- a structured slot's items at their preset's boxes, their fields at the boxes the
  render gives (``facts.py``), and the links of ``connectors.preset_links``: straight
  connectors, an organization chart's elbows as open freeforms, arrowheads on a
  workflow's only;
- the dark scrim of a cover on a picture: a gradient of the scrim's role at
  ``chrome.scrim_stops``.

The footer (confidentiality, slide number field) fills the layout's footer
placeholders; the logos are pictures of the master and of the cover layouts. The
shapes follow the slots' order, which is the reading order.
"""

from __future__ import annotations

import base64
import io
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from html import escape
from typing import Any

from lxml import etree
from naas_abi.apps.nexus.slides.chrome import (
    FOOTER,
    LOGO,
    SCRIM,
    SECTION_NUMBER,
    TAB_BAR,
    TAB_RULE,
    chrome_for,
    scrim_stops,
    tab_box,
    tab_label_box,
)
from naas_abi.apps.nexus.slides.connectors import preset_links
from naas_abi.apps.nexus.slides.export.facts import RenderFacts, TextFact
from naas_abi.apps.nexus.slides.export.master import (
    agenda_tab,
    body_pr,
    fill,
    font_ref,
    footer_placeholder,
    level_ppr,
    pt100,
    px,
    slide_number_paragraph,
    themed_package,
    xfrm,
)
from naas_abi.apps.nexus.slides.export.runs import (
    Paragraph,
    Run,
    block_paragraphs,
    inline_runs,
    line_starts,
    list_paragraphs,
    runs_xml,
)
from naas_abi.apps.nexus.slides.export.styles import (
    SchemeColour,
    TextStyle,
    role_of_colour,
    scheme_colour,
    size_pt,
    slot_elements,
    slot_style,
)
from naas_abi.apps.nexus.slides.render import (
    AssetResolver,
    RenderOptions,
    agenda_entries,
    layout_catalog,
    sealed_assets,
    section_numbers,
    tab_entries,
)
from naas_abi.apps.nexus.slides.schema_check import chosen, placed_items
from naas_abi.apps.nexus.slides.spec import (
    LAYOUTS_DIR,
    STRUCTURED_KINDS,
    Box,
    LayoutCatalog,
    LayoutRole,
    LayoutSpec,
    SlotKind,
)
from naas_abi.apps.nexus.slides.theme import Theme
from naas_abi.apps.nexus.slides.themes import ThemeInput, as_theme, theme_logo

NSMAP = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
}
_XMLNS = " ".join(f'xmlns:{k}="{v}"' for k, v in NSMAP.items())
RT_HYPERLINK = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink"
)

LINK_WIDTH_PX = 1.5
# What the CSS puts between blocks of a text slot and between bullets (em).
BLOCK_GAP_EM = 0.6
ITEM_GAP_EM = 0.4
# A picture the render cannot show: a tile on the surface, its alt text 24 px in.
EMPTY_PICTURE_PADDING = 24

# Raster formats a PPTX holds as they are; anything else is rasterized.
RASTER = {"image/png", "image/jpeg", "image/gif", "image/bmp", "image/tiff"}

# ``rasterize(data_uri, width_px, height_px, fit)``: a PNG of a picture PowerPoint
# cannot show (an SVG), drawn at twice its box, ``fit`` "cover" or "contain".
Rasterizer = Callable[[str, int, int, str], bytes | None]


@dataclass(frozen=True)
class SlideContext:
    """What the render derives for one slide: its number, the tab bar and its active
    tab, a section's number, the agenda's entries."""

    number: int
    tabs: list[dict[str, str]] = field(default_factory=list)
    active: int | None = None
    section_number: str | None = None
    agenda: list[dict[str, str]] = field(default_factory=list)


def slide_contexts(
    slides: Sequence[Mapping[str, Any]], catalog: LayoutCatalog, start: int = 1
) -> list[SlideContext]:
    """Each slide's context, as ``render.render_slides`` computes it."""
    numbers = section_numbers(slides, catalog)
    agenda = agenda_entries(slides, catalog)
    tabs = tab_entries(slides, catalog)
    out = []
    current: int | None = None
    for index, slide in enumerate(slides, start=start):
        spec = catalog.get(str(slide.get("layout")))
        if spec is not None and spec.role is LayoutRole.SECTION:
            current = 0 if current is None else current + 1
        out.append(
            SlideContext(
                number=index,
                tabs=tabs if spec is not None and spec.tabs else [],
                active=current,
                section_number=numbers.get(str(slide.get("id"))),
                agenda=agenda,
            )
        )
    return out


# --- pictures ----------------------------------------------------------------------------

_DATA_URI = re.compile(
    r"^data:(?P<mime>[\w/+.-]+)(?P<params>(;[\w=.-]+)*?)(?P<b64>;base64)?,(?P<data>.*)$",
    re.DOTALL,
)


@dataclass(frozen=True)
class Picture:
    data: bytes
    width: int
    height: int


def decode_data_uri(src: str) -> tuple[str, bytes] | None:
    match = _DATA_URI.match(src or "")
    if not match:
        return None
    payload = match.group("data")
    if match.group("b64"):
        try:
            return match.group("mime"), base64.b64decode(payload)
        except ValueError:
            return None
    from urllib.parse import unquote_to_bytes

    return match.group("mime"), unquote_to_bytes(payload)


def _size(data: bytes) -> tuple[int, int] | None:
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as image:
            return image.size
    except Exception:  # noqa: BLE001 - an unreadable picture is not drawn
        return None


# --- shapes -------------------------------------------------------------------------------


def _element(xml: str) -> etree._Element:
    return etree.fromstring(f"<p:wrap {_XMLNS}>{xml}</p:wrap>")[0]


def rect_xml(
    shape_id: int, name: str, box: Box, colour: SchemeColour | None, *, descr: str = ""
) -> str:
    fill_xml = fill(colour) if colour else "<a:noFill/>"
    hidden = f' descr="{escape(descr)}"' if descr else ""
    return (
        f'<p:sp><p:nvSpPr><p:cNvPr id="{shape_id}" name="{escape(name)}"{hidden}/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
        f'<p:spPr>{xfrm(box)}<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>{fill_xml}<a:ln><a:noFill/></a:ln></p:spPr>'
        f'<p:txBody>{body_pr("t")}<a:lstStyle/><a:p><a:endParaRPr lang="en-US"/></a:p></p:txBody></p:sp>'
    )


def textbox_xml(
    shape_id: int,
    name: str,
    box: Box,
    theme: Theme,
    style: TextStyle,
    paragraphs: str,
    *,
    wrap: bool = True,
    size_override: float | None = None,
) -> str:
    ppr = level_ppr(theme, style, 1, bulleted=False)
    if size_override is not None:
        ppr = re.sub(r'sz="\d+"', f'sz="{pt100(size_override)}"', ppr, count=1)
    return (
        f'<p:sp><p:nvSpPr><p:cNvPr id="{shape_id}" name="{escape(name)}"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
        f'<p:spPr>{xfrm(box, align=style.align if wrap else None)}<a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/></p:spPr>'
        f"<p:txBody>{body_pr(style.anchor, wrap=wrap)}<a:lstStyle>{ppr}</a:lstStyle>{paragraphs}</p:txBody></p:sp>"
    )


def _line_props(theme: Theme, *, arrow: bool) -> str:
    head = '<a:tailEnd type="triangle" w="lg" len="lg"/>' if arrow else ""
    return (
        f'<a:ln w="{px(LINK_WIDTH_PX)}" cap="flat"><a:solidFill>{scheme_colour(theme, "ink_muted").xml()}'
        f'</a:solidFill><a:prstDash val="solid"/><a:miter lim="800000"/>{head}</a:ln>'
    )


def connector_xml(
    shape_id: int,
    name: str,
    start: tuple[float, float],
    end: tuple[float, float],
    theme: Theme,
    *,
    arrow: bool,
) -> str:
    """A straight connector from ``start`` to ``end`` (canvas px)."""
    x0, y0 = start
    x1, y1 = end
    flips = ""
    if x1 < x0:
        flips += ' flipH="1"'
    if y1 < y0:
        flips += ' flipV="1"'
    left, top = min(x0, x1), min(y0, y1)
    return (
        f'<p:cxnSp><p:nvCxnSpPr><p:cNvPr id="{shape_id}" name="{escape(name)}"/><p:cNvCxnSpPr/><p:nvPr/></p:nvCxnSpPr>'
        f'<p:spPr><a:xfrm{flips}><a:off x="{px(left)}" y="{px(top)}"/>'
        f'<a:ext cx="{px(abs(x1 - x0))}" cy="{px(abs(y1 - y0))}"/></a:xfrm>'
        f'<a:prstGeom prst="straightConnector1"><a:avLst/></a:prstGeom>{_line_props(theme, arrow=arrow)}</p:spPr></p:cxnSp>'
    )


def polyline_xml(
    shape_id: int,
    name: str,
    points: Sequence[tuple[float, float]],
    theme: Theme,
    *,
    arrow: bool,
) -> str:
    """An open freeform through ``points`` (canvas px): an elbow link."""
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    left, top = min(xs), min(ys)
    width, height = max(max(xs) - left, 1 / 9525), max(max(ys) - top, 1 / 9525)
    w, h = px(width), px(height)
    path = "".join(
        f'<a:{"moveTo" if i == 0 else "lnTo"}><a:pt x="{px(x - left)}" y="{px(y - top)}"/></a:{"moveTo" if i == 0 else "lnTo"}>'
        for i, (x, y) in enumerate(points)
    )
    return (
        f'<p:sp><p:nvSpPr><p:cNvPr id="{shape_id}" name="{escape(name)}"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
        f'<p:spPr><a:xfrm><a:off x="{px(left)}" y="{px(top)}"/><a:ext cx="{w}" cy="{h}"/></a:xfrm>'
        f'<a:custGeom><a:avLst/><a:gdLst/><a:ahLst/><a:cxnLst/><a:rect l="0" t="0" r="r" b="b"/>'
        f'<a:pathLst><a:path w="{w}" h="{h}" fill="none">{path}</a:path></a:pathLst></a:custGeom>'
        f"<a:noFill/>{_line_props(theme, arrow=arrow)}</p:spPr>"
        f'<p:txBody>{body_pr("t")}<a:lstStyle/><a:p><a:endParaRPr lang="en-US"/></a:p></p:txBody></p:sp>'
    )


def gradient_rect_xml(
    shape_id: int,
    name: str,
    box: Box,
    colour: SchemeColour,
    stops: Sequence[tuple[float, float]],
) -> str:
    gs = "".join(
        f'<a:gs pos="{round(position * 100_000)}">{colour.with_alpha(alpha).xml()}</a:gs>'
        for position, alpha in stops
    )
    return (
        f'<p:sp><p:nvSpPr><p:cNvPr id="{shape_id}" name="{escape(name)}"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
        f'<p:spPr>{xfrm(box)}<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
        f'<a:gradFill flip="none" rotWithShape="1"><a:gsLst>{gs}</a:gsLst><a:lin ang="5400000" scaled="0"/></a:gradFill>'
        f"<a:ln><a:noFill/></a:ln></p:spPr>"
        f'<p:txBody>{body_pr("t")}<a:lstStyle/><a:p><a:endParaRPr lang="en-US"/></a:p></p:txBody></p:sp>'
    )


def picture_xml(shape_id: int, name: str, rid: str, box: Box, descr: str) -> str:
    return (
        f'<p:pic><p:nvPicPr><p:cNvPr id="{shape_id}" name="{escape(name)}" descr="{escape(descr)}"/>'
        '<p:cNvPicPr><a:picLocks noChangeAspect="1"/></p:cNvPicPr><p:nvPr/></p:nvPicPr>'
        f'<p:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></p:blipFill>'
        f'<p:spPr>{xfrm(box)}<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr></p:pic>'
    )


def contain(box: Box, width: int, height: int, *, valign: str = "top") -> Box:
    """The picture's box inside ``box``, its aspect kept, from the left."""
    if width <= 0 or height <= 0:
        return box
    scale = min(box.w / width, box.h / height)
    w, h = max(1, round(width * scale)), max(1, round(height * scale))
    y = box.y if valign == "top" else box.y + (box.h - h) // 2
    return Box(x=box.x, y=y, w=w, h=h)


# --- the writer ----------------------------------------------------------------------------


class PptxWriter:
    """Slides added one at a time on the themed master; ``finish`` gives the bytes."""

    def __init__(
        self,
        theme: ThemeInput,
        *,
        catalog: LayoutCatalog | None = None,
        layout_dirs: Sequence[Any] = (LAYOUTS_DIR,),
        assets: AssetResolver = sealed_assets,
        options: RenderOptions | None = None,
        facts: RenderFacts | None = None,
        rasterize: Rasterizer | None = None,
    ) -> None:
        from pptx import Presentation

        self.theme = as_theme(theme)
        self.catalog = (
            catalog if catalog is not None else layout_catalog(tuple(layout_dirs))
        )
        self.layout_dirs = tuple(layout_dirs)
        self.assets = assets
        self.options = options or RenderOptions()
        self.facts = facts or RenderFacts()
        self.rasterize = rasterize
        self.prs = Presentation(io.BytesIO(themed_package(self.theme, self.catalog)))
        self.layouts = {layout.name: layout for layout in self.prs.slide_layouts}
        self.lang = (
            self.options.lang
            if "-" in self.options.lang
            else {"en": "en-US", "fr": "fr-FR"}.get(
                self.options.lang, self.options.lang
            )
        )
        self._pictures: dict[tuple[str, int, int, str], Picture | None] = {}
        self._elements = {
            spec.id: slot_elements(spec, self.layout_dirs)
            for spec in self.catalog.values()
        }
        self._logos()

    # -- pictures --------------------------------------------------------------------------

    def picture(
        self, src: str | None, width: int, height: int, fit: str = "cover"
    ) -> Picture | None:
        """The bytes of a picture the deck names, as the render resolves it."""
        if not src:
            return None
        key = (src, width, height, fit)
        if key not in self._pictures:
            self._pictures[key] = self._picture(src, width, height, fit)
        return self._pictures[key]

    def _picture(self, src: str, width: int, height: int, fit: str) -> Picture | None:
        resolved = src if src.startswith("data:") else self.assets(src)
        if not resolved:
            return None
        decoded = decode_data_uri(resolved)
        if decoded is None:
            return None
        mime, data = decoded
        if mime not in RASTER:
            if self.rasterize is None:
                return None
            data = self.rasterize(resolved, width, height, fit)
            if not data:
                return None
        size = _size(data)
        if size is None:
            return None
        return Picture(data, *size)

    def _logos(self) -> None:
        """The footer logo of the content slides, on the master; the layouts of the
        cover and the closing slide hide it (``showMasterSp="0"``)."""
        footer = Box(x=FOOTER.x, y=FOOTER.y, w=480, h=FOOTER.h)
        self.add_logo(
            self.prs.slide_master, theme_logo(self.theme), footer, "Footer logo"
        )

    def add_logo(
        self, owner: Any, src: str | None, box: Box, name: str, tree: Any = None
    ) -> Any:
        """The logo at ``src`` contained in ``box``, from its top left, on ``owner``
        (the master or a slide); the picture element, or None."""
        picture = self.picture(src, box.w, box.h, "contain")
        if picture is None:
            return None
        _, rid = owner.part.get_or_add_image_part(io.BytesIO(picture.data))
        tree = tree if tree is not None else owner.shapes._spTree
        placed = contain(box, picture.width, picture.height)
        element = _element(
            picture_xml(_next_id(tree), name, rid, placed, f"{self.theme.name} logo")
        )
        tree.append(element)
        return element

    # -- slides ----------------------------------------------------------------------------

    def add_deck(self, deck: Mapping[str, Any], start: int = 1) -> None:
        slides = [s for s in deck.get("slides") or [] if isinstance(s, Mapping)]
        for slide, context in zip(
            slides, slide_contexts(slides, self.catalog, start), strict=True
        ):
            self.add(slide, context)

    def add(self, slide: Mapping[str, Any], context: SlideContext) -> Any:
        spec = self.catalog.get(str(slide.get("layout")))
        if spec is None:
            raise KeyError(f"unknown layout {slide.get('layout')!r}")
        layout = self.layouts[spec.pptx_layout]
        page = self.prs.slides.add_slide(layout)
        builder = _SlideBuilder(self, page, slide, spec, context)
        builder.build()
        notes = slide.get("notes")
        if isinstance(notes, str) and notes.strip():
            page.notes_slide.notes_text_frame.text = notes
        return page

    def finish(self, *, title: str | None = None) -> bytes:
        if title:
            self.prs.core_properties.title = title
        out = io.BytesIO()
        self.prs.save(out)
        return out.getvalue()


def _next_id(tree: Any) -> int:
    ids = [
        int(e.get("id"))
        for e in tree.iter(f"{{{NSMAP['p']}}}cNvPr")
        if str(e.get("id") or "").isdigit()
    ]
    return max(ids, default=1) + 1


class _SlideBuilder:
    def __init__(
        self,
        writer: PptxWriter,
        page: Any,
        slide: Mapping[str, Any],
        spec: LayoutSpec,
        context: SlideContext,
    ):
        self.w = writer
        self.theme = writer.theme
        self.page = page
        self.slide = slide
        self.spec = spec
        self.ctx = context
        self.values: Mapping[str, Any] = (
            slide.get("slots") if isinstance(slide.get("slots"), Mapping) else {}
        )
        self.tree = page.shapes._spTree
        self.placeholders = {ph.placeholder_format.idx: ph for ph in page.placeholders}
        # The slide's shapes in reading order, appended to the tree at the end.
        self.order: list[Any] = []
        self.next_id = max(_next_id(self.tree), 100)

    def new_id(self) -> int:
        self.next_id += 1
        return self.next_id

    def add_xml(self, xml: str) -> Any:
        element = _element(xml)
        self.order.append(element)
        return element

    def link(self, url: str) -> str:
        return self.page.part.relate_to(url, RT_HYPERLINK, is_external=True)

    def build(self) -> None:
        self.tab_bar()
        self.section_number()
        elements = self.w._elements.get(self.spec.id, {})
        for name, slot in self.spec.slots.items():
            if slot.shown == "tabs" or slot.kind is SlotKind.CHOICE:
                continue
            value = self.values.get(name)
            element = elements.get(name)
            if slot.kind in STRUCTURED_KINDS:
                self.structured(name, value)
            elif element is not None and element.element == "entries":
                self.agenda(name)
            elif slot.kind is SlotKind.IMAGE:
                self.image(name, value, element.element if element else "picture")
            elif not _empty(value):
                self.text(name, value, element)
            if self.spec.backdrop and slot.kind is SlotKind.IMAGE:
                self.scrim()
        self.cover_logo()
        self.footer()
        # Unused placeholders go: the HTML draws nothing there.
        for ph in self.placeholders.values():
            if ph._element is None:  # a picture took its place
                continue
            parent = ph._element.getparent()
            if parent is not None and ph._element not in self.order:
                parent.remove(ph._element)
        for element in self.order:
            self.tree.append(element)

    # -- placeholders ---------------------------------------------------------------------

    def placeholder(self, name: str) -> Any:
        slot = self.spec.slots[name]
        if slot.pptx is None:
            return None
        return self.placeholders.get(slot.pptx.idx)

    def fill_paragraphs(self, ph: Any, paragraphs: str, name: str) -> None:
        """The placeholder's text, and its name: the slot's, as PowerPoint's selection
        pane lists it."""
        ph._element.nvSpPr.cNvPr.set("name", _title(name))
        body = ph._element.txBody
        for p in body.findall(f"{{{NSMAP['a']}}}p"):
            body.remove(p)
        for p in etree.fromstring(f"<a:w {_XMLNS}>{paragraphs}</a:w>"):
            body.append(p)
        self.order.append(ph._element)

    def text(self, name: str, value: Any, element: Any) -> None:
        ph = self.placeholder(name)
        if ph is None:
            return
        style = slot_style(element) if element is not None else TextStyle()
        style = style or TextStyle()
        slot = self.spec.slots[name]
        if slot.kind is SlotKind.TEXT:
            paragraphs = block_paragraphs(str(value))
        elif slot.kind in (SlotKind.BULLETS, SlotKind.TABLE):
            paragraphs = list_paragraphs([str(v) for v in value or []])
        else:
            paragraphs = [Paragraph(inline_runs(str(value)))]
        lines = self.w.facts.lines(str(self.slide.get("id")), name)
        self.fill_paragraphs(ph, self.paragraphs_xml(paragraphs, style, lines), name)

    def paragraphs_xml(
        self,
        paragraphs: Sequence[Paragraph],
        style: TextStyle,
        lines: Sequence[Sequence[int]] | None = None,
        *,
        size: float | None = None,
    ) -> str:
        """The paragraphs, each with its soft breaks where the render broke its lines
        (``lines``: the words on each line of each paragraph, from ``facts``)."""
        size = size if size is not None else size_pt(self.theme, style.size)
        if lines is not None and len(lines) != len(paragraphs):
            lines = None
        out = []
        for index, paragraph in enumerate(paragraphs):
            breaks = (
                line_starts(list(lines[index])) if lines is not None else frozenset()
            )
            attrs = f' lvl="{paragraph.level}"' if paragraph.level else ""
            gap = {"start": 0.0, "block": BLOCK_GAP_EM, "item": ITEM_GAP_EM}[
                paragraph.after
            ]
            inner = (
                f'<a:spcBef><a:spcPts val="{pt100(gap * size)}"/></a:spcBef>'
                if gap
                else ""
            )
            ppr = f"<a:pPr{attrs}>{inner}</a:pPr>" if attrs or inner else ""
            out.append(
                f"<a:p>{ppr}{runs_xml(paragraph.runs, self.link, lang=self.w.lang, breaks=breaks)}"
                f'<a:endParaRPr lang="{self.w.lang}" dirty="0"/></a:p>'
            )
        return "".join(out)

    def agenda(self, name: str) -> None:
        """The agenda's rows: number, tab, entry; one row per line of the box."""
        ph = self.placeholder(name)
        slot = self.spec.slots[name]
        entries = self.ctx.agenda
        if ph is None or not entries or slot.box is None:
            return
        rows = slot.max_items or len(entries)
        row_pt = slot.box.h / rows * 0.75
        lead = self.theme.type_scale.lead_pt
        line_pt = lead * self.theme.type_scale.line_height_pct.body / 100
        gap = max(row_pt - line_pt, 0)
        number_rpr = (
            f"{fill(scheme_colour(self.theme, 'accent_text'))}{font_ref('heading')}"
        )
        # The tab stop on each paragraph: LibreOffice reads no tab stop from a layout.
        tabs = f'<a:tabLst><a:tab pos="{agenda_tab(self.theme)}" algn="l"/></a:tabLst>'
        out = []
        for i, entry in enumerate(entries):
            before = f'<a:spcBef><a:spcPts val="{pt100(gap)}"/></a:spcBef>' if i else ""
            spacing = (
                f'<a:pPr defTabSz="{agenda_tab(self.theme)}">{before}{tabs}</a:pPr>'
            )
            number = (
                f'<a:r><a:rPr lang="{self.w.lang}" b="1" dirty="0">{number_rpr}</a:rPr>'
                f"<a:t>{escape(entry['number'])}</a:t></a:r>"
                f'<a:r><a:rPr lang="{self.w.lang}" dirty="0"/><a:t>\t</a:t></a:r>'
            )
            out.append(
                f"<a:p>{spacing}{number}{runs_xml(inline_runs(entry['text']), self.link, lang=self.w.lang)}"
                f'<a:endParaRPr lang="{self.w.lang}" dirty="0"/></a:p>'
            )
        self.fill_paragraphs(ph, "".join(out), name)

    def image(self, name: str, value: Any, element: str) -> None:
        slot = self.spec.slots[name]
        ph = self.placeholder(name)
        box = slot.box
        assert box is not None
        if element == "logo":
            src = (
                value.get("src")
                if isinstance(value, Mapping) and value.get("src")
                else theme_logo(self.theme)
            )
            alt = (
                value.get("alt") if isinstance(value, Mapping) else None
            ) or f"{self.theme.name} logo"
            picture = self.w.picture(src, box.w, box.h, "contain")
            if picture is None or ph is None:
                return
            pic = ph.insert_picture(io.BytesIO(picture.data))
            pic.crop_left = pic.crop_right = pic.crop_top = pic.crop_bottom = 0
            placed = contain(box, picture.width, picture.height, valign="center")
            pic.left, pic.top, pic.width, pic.height = (
                px(placed.x),
                px(placed.y),
                px(placed.w),
                px(placed.h),
            )
            pic._element.nvPicPr.cNvPr.set("descr", alt)
            pic._element.nvPicPr.cNvPr.set("name", _title(name))
            self.order.append(pic._element)
            return
        if _empty(value) or not isinstance(value, Mapping):
            return
        alt = str(value.get("alt") or "")
        picture = self.w.picture(str(value.get("src") or ""), box.w, box.h, "cover")
        if picture is None or ph is None:
            # As the render: a quiet tile on the surface, with the alt text.
            self.add_xml(
                rect_xml(
                    self.new_id(),
                    f"{_title(name)} (missing picture)",
                    box,
                    scheme_colour(self.theme, "surface"),
                    descr=alt,
                )
            )
            inner = Box(
                x=box.x + EMPTY_PICTURE_PADDING,
                y=box.y + EMPTY_PICTURE_PADDING,
                w=max(1, box.w - 2 * EMPTY_PICTURE_PADDING),
                h=max(1, box.h - 2 * EMPTY_PICTURE_PADDING),
            )
            style = TextStyle(size="caption", colour="ink_muted", anchor="b")
            self.add_xml(
                textbox_xml(
                    self.new_id(),
                    f"{_title(name)} alt text",
                    inner,
                    self.theme,
                    style,
                    self.paragraphs_xml([Paragraph((Run(alt),))], style),
                )
            )
            return
        pic = ph.insert_picture(io.BytesIO(picture.data))
        pic._element.nvPicPr.cNvPr.set("descr", alt)
        pic._element.nvPicPr.cNvPr.set("name", _title(name))
        self.order.append(pic._element)

    # -- chrome ---------------------------------------------------------------------------

    def tab_bar(self) -> None:
        tabs = self.ctx.tabs
        if not tabs:
            return
        theme = self.theme
        self.add_xml(
            rect_xml(self.new_id(), "Tab bar", TAB_BAR, scheme_colour(theme, "surface"))
        )
        for index, tab in enumerate(tabs):
            active = index == self.ctx.active
            box = tab_box(index)
            if active:
                self.add_xml(
                    rect_xml(
                        self.new_id(),
                        f"Tab {index + 1} (active)",
                        box,
                        scheme_colour(theme, "background"),
                    )
                )
                rule = Box(x=box.x, y=box.y, w=box.w, h=TAB_RULE)
                self.add_xml(
                    rect_xml(
                        self.new_id(),
                        f"Tab {index + 1} rule",
                        rule,
                        scheme_colour(theme, "accent_1"),
                    )
                )
            style = TextStyle(
                size="caption", colour="ink" if active else "ink_muted", anchor="ctr"
            )
            self.add_xml(
                textbox_xml(
                    self.new_id(),
                    f"Tab {index + 1}",
                    tab_label_box(index),
                    theme,
                    style,
                    self.paragraphs_xml([Paragraph(inline_runs(tab["label"]))], style),
                    wrap=False,
                )
            )

    def section_number(self) -> None:
        number = self.ctx.section_number
        if number is None:
            return
        style = TextStyle(
            font="heading",
            size="display",
            bold=True,
            colour="accent_text",
            line="title",
        )
        self.add_xml(
            textbox_xml(
                self.new_id(),
                "Section number",
                SECTION_NUMBER,
                self.theme,
                style,
                self.paragraphs_xml([Paragraph((Run(number),))], style),
            )
        )

    def scrim(self) -> None:
        colour = scheme_colour(self.theme, "scrim")
        self.add_xml(
            gradient_rect_xml(
                self.new_id(), "Scrim", SCRIM, colour, scrim_stops(self.theme)
            )
        )

    def cover_logo(self) -> None:
        """The logo at the top left of a cover: the dark one on a picture."""
        if not chrome_for(self.spec.role).logo:
            return
        theme = self.theme
        src = (
            (theme.logos.dark or theme.logos.light)
            if self.spec.backdrop
            else theme_logo(theme)
        )
        element = self.w.add_logo(self.page, src, LOGO, "Logo", tree=self.tree)
        if element is not None:
            element.getparent().remove(element)
            element.find(f"{{{NSMAP['p']}}}nvPicPr/{{{NSMAP['p']}}}cNvPr").set(
                "id", str(self.new_id())
            )
            self.order.append(element)

    def footer(self) -> None:
        chrome = chrome_for(self.spec.role)
        if not chrome.footer:
            return
        mention = self.w.options.confidentiality
        colour = "on_scrim" if self.spec.backdrop else "ink_muted"
        lang = self.w.lang
        # The run's colour and size are written out too: LibreOffice draws a slide's
        # footer in the master's footer style, whatever the slide's list style says.
        rpr = f'<a:rPr lang="{lang}" sz="{pt100(self.theme.type_scale.footer_pt)}" dirty="0">{fill(scheme_colour(self.theme, colour))}</a:rPr>'
        if mention:
            paragraph = f"<a:p><a:r>{rpr}<a:t>{escape(mention)}</a:t></a:r></a:p>"
            self.add_xml(
                footer_placeholder(
                    self.theme,
                    "ftr",
                    self.new_id(),
                    slide_number=chrome.slide_number,
                    colour=colour,
                    paragraph=paragraph,
                )
            )
        if chrome.slide_number:
            paragraph = slide_number_paragraph(str(self.ctx.number), lang, rpr=rpr)
            self.add_xml(
                footer_placeholder(
                    self.theme,
                    "sldNum",
                    self.new_id(),
                    colour=colour,
                    paragraph=paragraph,
                )
            )

    # -- structured slots ------------------------------------------------------------------

    def structured(self, name: str, value: Any) -> None:
        slot = self.spec.slots[name]
        preset = slot.preset_for(value, chosen(self.slide, self.spec, name))
        if preset is None or _empty(value):
            return
        theme = self.theme
        directed = self.spec.id == "workflow"
        for link in preset_links(preset, slot.kind):
            points = link["points"]
            label = f"{_title(name)} link {link['from']}-{link['to']}"
            if len(points) == 2:
                self.add_xml(
                    connector_xml(
                        self.new_id(),
                        label,
                        points[0],
                        points[1],
                        theme,
                        arrow=directed,
                    )
                )
            else:
                self.add_xml(
                    polyline_xml(self.new_id(), label, points, theme, arrow=directed)
                )
        slide_id = str(self.slide.get("id"))
        for number, (key, item) in enumerate(placed_items(value), start=1):
            box = preset.boxes[key]
            fact = self.w.facts.item(slide_id, name, key)
            if fact is None:
                colour: SchemeColour | None = scheme_colour(theme, "surface")
            elif fact.fill:
                fills = ("surface", "background", *(f"accent_{i}" for i in range(1, 7)))
                colour = scheme_colour(theme, role_of_colour(theme, fact.fill, fills))
            else:
                colour = None
            self.add_xml(rect_xml(self.new_id(), f"{_title(name)} {key}", box, colour))
            if fact is None:
                self._fields_without_facts(name, key, item, box)
                continue
            if fact.number is not None:
                self._fact_text(
                    f"{_title(name)} {key} number",
                    fact.number,
                    (Run(f"{number:02d}"),),
                    heading=True,
                )
            for field_name, field_spec in (slot.fields or {}).items():
                text = item.get(field_name)
                measured = fact.fields.get(field_name)
                if not isinstance(text, str) or not text.strip() or measured is None:
                    continue
                self._fact_text(
                    f"{_title(name)} {key} {field_name}",
                    measured,
                    inline_runs(text),
                    heading=field_spec.kind is SlotKind.HEADING,
                )

    def _fact_text(
        self, label: str, fact: TextFact, runs: tuple[Run, ...], *, heading: bool
    ) -> None:
        theme = self.theme
        roles = (
            "ink",
            "ink_muted",
            "accent_text",
            "background",
            *(f"on_accent_{i}" for i in range(1, 7)),
        )
        colour = role_of_colour(theme, fact.colour, roles) if fact.colour else "ink"
        align = {"center": "ctr", "right": "r", "end": "r"}.get(fact.align, "l")
        style = TextStyle(
            font="heading" if heading else "body",
            bold=fact.bold,
            colour=colour,
            align=align,
            line="body",
        )  # type: ignore[arg-type]
        self.add_xml(
            textbox_xml(
                self.new_id(),
                label,
                fact.box,
                theme,
                style,
                self.paragraphs_xml(
                    [Paragraph(runs)],
                    style,
                    [fact.lines] if fact.lines else None,
                    size=fact.size_px * 0.75,
                ),
                size_override=fact.size_px * 0.75,
            )
        )

    def _fields_without_facts(
        self, name: str, key: str, item: Mapping[str, Any], box: Box
    ) -> None:
        """No render to read the fields from: one text box in the item, a line per field."""
        slot = self.spec.slots[name]
        lines = [
            Paragraph(inline_runs(str(item[f])), 0, "start" if i == 0 else "item")
            for i, f in enumerate(slot.fields or {})
            if isinstance(item.get(f), str) and item[f].strip()
        ]
        if not lines:
            return
        inner = Box(
            x=box.x + 16, y=box.y + 16, w=max(1, box.w - 32), h=max(1, box.h - 32)
        )
        style = TextStyle(size="caption")
        self.add_xml(
            textbox_xml(
                self.new_id(),
                f"{_title(name)} {key} text",
                inner,
                self.theme,
                style,
                self.paragraphs_xml(lines, style),
            )
        )


def _title(name: str) -> str:
    return name.replace("_", " ").capitalize()


def _empty(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (Mapping, list, tuple)):
        return not value
    return False


def deck_to_pptx(
    deck: Mapping[str, Any],
    theme: ThemeInput,
    *,
    catalog: LayoutCatalog | None = None,
    layout_dirs: Sequence[Any] = (LAYOUTS_DIR,),
    assets: AssetResolver = sealed_assets,
    options: RenderOptions | None = None,
    facts: RenderFacts | None = None,
    rasterize: Rasterizer | None = None,
) -> bytes:
    """The deck as a PPTX on the theme's master: its bytes."""
    writer = PptxWriter(
        theme,
        catalog=catalog,
        layout_dirs=layout_dirs,
        assets=assets,
        options=options,
        facts=facts,
        rasterize=rasterize,
    )
    writer.add_deck(deck)
    from naas_abi.apps.nexus.slides.render import _deck_title

    return writer.finish(
        title=(options.title if options else None) or _deck_title(deck)
    )


__all__ = [
    "PptxWriter",
    "Rasterizer",
    "SlideContext",
    "contain",
    "deck_to_pptx",
    "decode_data_uri",
    "slide_contexts",
]

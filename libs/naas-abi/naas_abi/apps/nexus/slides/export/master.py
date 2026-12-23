"""The PPTX master: a neutral package with one slide layout per layout spec, themed per
organization.

    python -m naas_abi.apps.nexus.slides.generate          # writes export/base.pptx too
    package = themed_package(theme)                         # base.pptx on a theme, bytes

``base.pptx`` is generated, never edited by hand: ``master_parts(theme, catalog)``
writes every part from the layout specs (``layouts/<id>/layout.yaml``) and the master
chrome (``chrome.py``), so the package is reproducible and small (no thumbnail, no
printer settings, no picture). ``generate --check`` fails when the committed file is
stale. python-pptx cannot open a ``.potx``, so it stays a ``.pptx``.

What the master holds:

- **The slide master**: its background (``bg1``), the title and body placeholders,
  and the footer's placeholders on the footer row (``chrome.FOOTER``): date (idx 10),
  footer (idx 11) and slide number (idx 12), on every layout. The text styles
  (``p:txStyles``) and the colour map (``p:clrMap``, ``theme.color_map``).
- **A slide layout per spec**, named by its ``pptx_layout``: one placeholder per slot
  that has one, at the slot's box, of the slot's OOXML type and idx, its list style
  the element its template draws (``styles.py``): theme fonts, the type scale's
  sizes, scheme colours. Autofit is off and the insets are zero, as the HTML boxes.
  Cover and closing layouts hide the master's shapes (the footer logo): they draw
  their own logo, or none.
- **The Office defaults** no spec names (Content with Caption, Title and Vertical
  Text, Vertical Title and Text), so a deck edited in PowerPoint keeps them.
- **The theme** (``ppt/theme/theme1.xml``, ``theme.to_theme1_xml``).

``themed_package(theme)`` starts from ``base.pptx`` and rewrites what the theme
changes (theme1.xml, the master, the layouts); the logos are pictures the writer adds
to the master and the cover layouts (``writer.py``).
"""

from __future__ import annotations

import io
import zipfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import lru_cache
from html import escape
from pathlib import Path

from naas_abi.apps.nexus.slides.chrome import (
    FOOTER,
    MARGIN,
    PPTX_FOOTER_PLACEHOLDERS,
)
from naas_abi.apps.nexus.slides.export.styles import (
    SchemeColour,
    TextStyle,
    line_spacing_pct,
    scheme_colour,
    size_pt,
    slot_elements,
    slot_style,
)
from naas_abi.apps.nexus.slides.spec import (
    CANVAS_HEIGHT,
    CANVAS_WIDTH,
    Box,
    LayoutCatalog,
    LayoutRole,
    LayoutSpec,
    SlotSpec,
    load_catalog,
)
from naas_abi.apps.nexus.slides.theme import (
    Theme,
    color_map,
    default_theme,
    to_theme1_xml,
)
from naas_abi.apps.nexus.slides.theme.fonts import BODY_FONT_REF, HEADING_FONT_REF

BASE_PPTX = Path(__file__).resolve().parent / "base.pptx"

EMU_PER_PX = 9525  # 914400 EMU per inch, 96 px per inch
SLIDE_WIDTH = CANVAS_WIDTH * EMU_PER_PX  # 12192000: 13.333 in, 16:9
SLIDE_HEIGHT = CANVAS_HEIGHT * EMU_PER_PX  # 6858000: 7.5 in
# A fixed date for every part of the zip: the package is the same bytes each time.
_ZIP_DATE = (2026, 1, 1, 0, 0, 0)

NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
}
_XMLNS = " ".join(f'xmlns:{k}="{v}"' for k, v in NS.items())
_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'

_CT = "application/vnd.openxmlformats-officedocument"
_RT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_CORE_PROPERTIES = "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties"

# The footer row: the confidentiality mention ends 16 px before the slide number, a
# box of 1.5 em of the footer size at the right margin, as the HTML footer draws them.
FOOTER_GAP = 16


def px(value: float) -> int:
    """CSS px to EMU."""
    return round(value * EMU_PER_PX)


def pt100(value: float) -> int:
    """Points to the hundredths of a point of ``sz``."""
    return round(value * 100)


def _pt_px(value: float) -> float:
    return value * 96 / 72


# --- the footer's boxes ------------------------------------------------------------------


def footer_boxes(theme: Theme, *, slide_number: bool = True) -> dict[str, Box]:
    """The date, the footer and the slide number on the footer row. Without a slide
    number (a cover, a closing slide) the footer ends at the right margin."""
    number_w = round(_pt_px(theme.type_scale.footer_pt) * 1.5 + 0.5)
    right = FOOTER.x + FOOTER.w
    number = Box(x=right - number_w, y=FOOTER.y, w=number_w, h=FOOTER.h)
    end = number.x - FOOTER_GAP if slide_number else right
    footer_w = 520
    return {
        "dt": Box(x=FOOTER.x + 280, y=FOOTER.y, w=200, h=FOOTER.h),
        "ftr": Box(x=end - footer_w, y=FOOTER.y, w=footer_w, h=FOOTER.h),
        "sldNum": number,
    }


# --- XML pieces --------------------------------------------------------------------------


def xfrm(box: Box, *, align: str | None = None) -> str:
    """``a:xfrm`` of ``box``. With ``align``, the box of a text that wraps: wider by
    ``WRAP_SLACK`` on the side its lines do not start from, so that a line Chrome just
    fits is not broken one word earlier by an office suite whose advances add up a
    little longer (LibreOffice, by up to 1 % at small sizes)."""
    x, w = float(box.x), float(box.w)
    if align is not None:
        slack = box.w * WRAP_SLACK
        if align == "ctr":
            x -= slack / 2
        elif align == "r":
            x -= slack
        w += slack
    return (
        f'<a:xfrm><a:off x="{px(x)}" y="{px(box.y)}"/>'
        f'<a:ext cx="{px(w)}" cy="{px(box.h)}"/></a:xfrm>'
    )


WRAP_SLACK = 0.02


def body_pr(anchor: str = "t", *, wrap: bool = True) -> str:
    return (
        f'<a:bodyPr vert="horz" wrap="{"square" if wrap else "none"}" lIns="0" tIns="0"'
        f' rIns="0" bIns="0" anchor="{anchor}" anchorCtr="0" rtlCol="0">'
        "<a:noAutofit/></a:bodyPr>"
    )


def fill(colour: SchemeColour) -> str:
    return f"<a:solidFill>{colour.xml()}</a:solidFill>"


def font_ref(font: str) -> str:
    ref = HEADING_FONT_REF if font == "heading" else BODY_FONT_REF
    east, complex_ = ref.replace("-lt", "-ea"), ref.replace("-lt", "-cs")
    return f'<a:latin typeface="{ref}"/><a:ea typeface="{east}"/><a:cs typeface="{complex_}"/>'


def def_rpr(theme: Theme, style: TextStyle) -> str:
    size = pt100(size_pt(theme, style.size))
    bold = "1" if style.bold else "0"
    return (
        f'<a:defRPr sz="{size}" b="{bold}" i="0" kern="0" baseline="0">'
        f"{fill(scheme_colour(theme, style.colour))}{font_ref(style.font)}</a:defRPr>"
    )


# A bullet: a disc at 90 % of the text, its text 1.1 em in (the CSS list's padding),
# the disc 0.6 em before the text (the marker and its space).
BULLET_CHAR = "•"
BULLET_SIZE_PCT = 100_000
BULLET_TEXT_EM = 1.1
BULLET_MARK_EM = 1.0


def bullet_indent(theme: Theme, style: TextStyle) -> tuple[int, int]:
    """``marL`` and ``indent`` (EMU) of a bulleted level."""
    em = _pt_px(size_pt(theme, style.size))
    return px(BULLET_TEXT_EM * em), -px(BULLET_MARK_EM * em)


def _bullet(theme: Theme) -> str:
    return (
        f"<a:buClr>{scheme_colour(theme, 'ink_muted').xml()}</a:buClr>"
        f'<a:buSzPct val="{BULLET_SIZE_PCT}"/><a:buFontTx/><a:buChar char="{BULLET_CHAR}"/>'
    )


def level_ppr(
    theme: Theme, style: TextStyle, level: int, *, bulleted: bool, extra: str = ""
) -> str:
    algn = style.align
    if bulleted:
        mar, indent = bullet_indent(theme, style)
        mar += (level - 1) * mar if style.bullets == "all" else (level - 2) * mar
        head = f'<a:lvl{level}pPr marL="{max(mar, 0)}" indent="{indent}" algn="{algn}">'
        bullet = _bullet(theme)
    else:
        head = f'<a:lvl{level}pPr marL="0" indent="0" algn="{algn}">'
        bullet = "<a:buNone/>"
    return (
        f'{head}<a:lnSpc><a:spcPct val="{line_spacing_pct(theme, style.line)}"/></a:lnSpc>'
        f'<a:spcBef><a:spcPts val="0"/></a:spcBef>{bullet}{extra}{def_rpr(theme, style)}'
        f"</a:lvl{level}pPr>"
    )


def list_style(theme: Theme, style: TextStyle, *, tabs: str = "") -> str:
    """A placeholder's ``a:lstStyle``: level 1 its paragraphs (or its bullets, for a
    list), level 2 the bullets of a text slot."""
    if style.bullets == "all":
        levels = [level_ppr(theme, style, 1, bulleted=True)]
    elif style.bullets == "text":
        levels = [
            level_ppr(theme, style, 1, bulleted=False),
            level_ppr(theme, style, 2, bulleted=True),
        ]
    else:
        levels = [level_ppr(theme, style, 1, bulleted=False, extra=tabs)]
    return f"<a:lstStyle>{''.join(levels)}</a:lstStyle>"


def _prompt(text: str, levels: int = 1) -> str:
    paragraphs = []
    for level in range(levels):
        attrs = f' lvl="{level}"' if level else ""
        label = text if not level else "Bullet"
        paragraphs.append(
            f'<a:p><a:pPr{attrs}/><a:r><a:rPr lang="en-US"/><a:t>{escape(label)}</a:t></a:r></a:p>'
        )
    return "".join(paragraphs)


def placeholder_sp(
    shape_id: int,
    name: str,
    ph_type: str,
    idx: int,
    *,
    box: Box | None,
    body: str = "",
    lst: str = "<a:lstStyle/>",
    prompt: str = "",
    levels: int = 1,
    align: str | None = None,
) -> str:
    idx_attr = f' idx="{idx}"' if idx else ""
    type_attr = f' type="{ph_type}"' if ph_type != "obj" else ""
    custom = ' hasCustomPrompt="1"' if prompt else ""
    geometry = (
        f'{xfrm(box, align=align)}<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
        if box
        else ""
    )
    text = (
        _prompt(prompt, levels) if prompt else '<a:p><a:endParaRPr lang="en-US"/></a:p>'
    )
    return (
        f'<p:sp><p:nvSpPr><p:cNvPr id="{shape_id}" name="{escape(name)}"/>'
        '<p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
        f"<p:nvPr><p:ph{type_attr}{idx_attr}{custom}/></p:nvPr></p:nvSpPr>"
        f"<p:spPr>{geometry}</p:spPr>"
        f"<p:txBody>{body or body_pr()}{lst}{text}</p:txBody></p:sp>"
    )


def _sp_tree(shapes: Iterable[str]) -> str:
    return (
        '<p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
        '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/>'
        '<a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
        f"{''.join(shapes)}</p:spTree>"
    )


# --- footers ------------------------------------------------------------------------------

FOOTER_STYLE = TextStyle(size="footer", colour="ink_muted", line="single", anchor="ctr")


FOOTER_NAMES = {
    "dt": "Date Placeholder",
    "ftr": "Footer Placeholder",
    "sldNum": "Slide Number Placeholder",
}
SLIDE_NUMBER_FIELD = "{B6F15528-21DE-4FAA-801E-634DDDAF4B2B}"


def slide_number_paragraph(
    text: str = "‹#›", lang: str = "en-US", *, rpr: str | None = None
) -> str:
    rpr = rpr or f'<a:rPr lang="{escape(lang)}"/>'
    return (
        f'<a:p><a:fld id="{SLIDE_NUMBER_FIELD}" type="slidenum">'
        f"{rpr}<a:t>{escape(text)}</a:t></a:fld></a:p>"
    )


def footer_placeholder(
    theme: Theme,
    ph_type: str,
    shape_id: int,
    *,
    slide_number: bool = True,
    colour: str = "ink_muted",
    paragraph: str | None = None,
) -> str:
    """A footer placeholder (date, footer, slide number) on the footer row, with its
    box, insets and list style written out: on the master, each layout, and each
    slide that fills it (LibreOffice reads a slide's footer from the slide only)."""
    idx = PPTX_FOOTER_PLACEHOLDERS[ph_type]
    box = footer_boxes(theme, slide_number=slide_number)[ph_type]
    align = "r" if ph_type in ("ftr", "sldNum") else "l"
    style = TextStyle(
        size="footer", colour=colour, line="single", anchor="ctr", align=align
    )  # type: ignore[arg-type]
    lst = f"<a:lstStyle>{level_ppr(theme, style, 1, bulleted=False)}</a:lstStyle>"
    if paragraph is None:
        paragraph = (
            slide_number_paragraph()
            if ph_type == "sldNum"
            else '<a:p><a:endParaRPr lang="en-US"/></a:p>'
        )
    offset = list(PPTX_FOOTER_PLACEHOLDERS).index(ph_type)
    return (
        f'<p:sp><p:nvSpPr><p:cNvPr id="{shape_id}" name="{FOOTER_NAMES[ph_type]} {offset + 1}"/>'
        '<p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
        f'<p:nvPr><p:ph type="{ph_type}" sz="quarter" idx="{idx}"/></p:nvPr></p:nvSpPr>'
        f"<p:spPr>{xfrm(box)}</p:spPr>"
        f"<p:txBody>{body_pr('ctr', wrap=False)}{lst}{paragraph}</p:txBody></p:sp>"
    )


def _footer_placeholders(
    theme: Theme, first_id: int, *, slide_number: bool, colour: str = "ink_muted"
) -> list[str]:
    return [
        footer_placeholder(
            theme, ph_type, first_id + offset, slide_number=slide_number, colour=colour
        )
        for offset, ph_type in enumerate(PPTX_FOOTER_PLACEHOLDERS)
    ]


# --- the master ----------------------------------------------------------------------------

# The master's own title and body: where a layout without them (a slide added in
# PowerPoint) puts its text.
MASTER_TITLE = Box(x=MARGIN, y=72, w=983, h=88)
MASTER_BODY = Box(x=MARGIN, y=264, w=781, h=352)
TITLE_STYLE = TextStyle(font="heading", size="title", bold=True, line="title")
BODY_STYLE = TextStyle(bullets="text")


def _txstyles(theme: Theme) -> str:
    title = level_ppr(theme, TITLE_STYLE, 1, bulleted=False)
    body = [level_ppr(theme, BODY_STYLE, 1, bulleted=False)] + [
        level_ppr(theme, BODY_STYLE, level, bulleted=True) for level in range(2, 10)
    ]
    other = level_ppr(theme, TextStyle(), 1, bulleted=False)
    return (
        "<p:txStyles>"
        f"<p:titleStyle>{title}</p:titleStyle>"
        f"<p:bodyStyle>{''.join(body)}</p:bodyStyle>"
        f'<p:otherStyle><a:defPPr><a:defRPr lang="en-US"/></a:defPPr>{other}</p:otherStyle>'
        "</p:txStyles>"
    )


def master_xml(theme: Theme, layout_count: int) -> str:
    title = placeholder_sp(
        2,
        "Title Placeholder 1",
        "title",
        0,
        box=MASTER_TITLE,
        body=body_pr("t"),
        prompt="Click to edit the title",
    )
    body = placeholder_sp(
        3,
        "Text Placeholder 2",
        "body",
        1,
        box=MASTER_BODY,
        body=body_pr("t"),
        prompt="Click to edit the text",
        levels=2,
    )
    footers = _footer_placeholders(theme, 4, slide_number=True)
    mapping = " ".join(f'{k}="{v}"' for k, v in color_map(theme).items())
    layouts = "".join(
        f'<p:sldLayoutId id="{2147483649 + i}" r:id="rId{i + 1}"/>'
        for i in range(layout_count)
    )
    return (
        f"{_DECL}<p:sldMaster {_XMLNS}><p:cSld>"
        '<p:bg><p:bgPr><a:solidFill><a:schemeClr val="bg1"/></a:solidFill><a:effectLst/></p:bgPr></p:bg>'
        f"{_sp_tree([title, body, *footers])}</p:cSld>"
        f"<p:clrMap {mapping}/><p:sldLayoutIdLst>{layouts}</p:sldLayoutIdLst>"
        f"{_txstyles(theme)}</p:sldMaster>"
    )


# --- the layouts ---------------------------------------------------------------------------

# OOXML's layout types of the Office defaults, by name; a layout of a spec named
# otherwise is a custom one.
OFFICE_LAYOUT_TYPES = {
    "Title Slide": "title",
    "Title and Content": "obj",
    "Section Header": "secHead",
    "Two Content": "twoObj",
    "Comparison": "twoTxTwoObj",
    "Title Only": "titleOnly",
    "Blank": "blank",
    "Content with Caption": "objTx",
    "Picture with Caption": "picTx",
    "Title and Vertical Text": "vertTx",
    "Vertical Title and Text": "vertTitleAndTx",
}


@dataclass(frozen=True)
class LayoutPart:
    name: str
    xml: str


def _humanize(name: str) -> str:
    return name.replace("_", " ").capitalize()


def slot_prompt(name: str, slot: SlotSpec) -> str:
    return slot.description or _humanize(name)


def layout_xml(theme: Theme, spec: LayoutSpec) -> str:
    elements = slot_elements(spec)
    shapes = []
    shape_id = 2
    for name, slot in spec.slots.items():
        if slot.pptx is None or slot.box is None:
            continue
        element = elements.get(name)
        style = slot_style(element) if element is not None else TextStyle()
        if style is None or slot.pptx.type == "pic":
            shapes.append(
                placeholder_sp(
                    shape_id,
                    _humanize(name),
                    "pic",
                    slot.pptx.idx,
                    box=slot.box,
                    body=body_pr("ctr"),
                    lst=list_style(
                        theme,
                        TextStyle(size="caption", colour="ink_muted", align="ctr"),
                    ),
                    prompt=slot_prompt(name, slot),
                )
            )
        else:
            tabs = ""
            if element is not None and element.element == "entries":
                tabs = (
                    f'<a:tabLst><a:tab pos="{agenda_tab(theme)}" algn="l"/></a:tabLst>'
                )
            shapes.append(
                placeholder_sp(
                    shape_id,
                    _humanize(name),
                    slot.pptx.type,
                    slot.pptx.idx,
                    box=slot.box,
                    body=body_pr(style.anchor),
                    lst=list_style(theme, style, tabs=tabs),
                    prompt=slot_prompt(name, slot),
                    levels=2 if style.bullets == "text" else 1,
                    align=style.align,
                )
            )
        shape_id += 1
    own_chrome = spec.role in (LayoutRole.COVER, LayoutRole.CLOSING)
    colour = "on_scrim" if spec.backdrop else "ink_muted"
    shapes += _footer_placeholders(
        theme, shape_id, slide_number=not own_chrome, colour=colour
    )
    return _layout_document(spec.pptx_layout, shapes, hide_master=own_chrome)


def _layout_document(name: str, shapes: list[str], *, hide_master: bool = False) -> str:
    layout_type = OFFICE_LAYOUT_TYPES.get(name)
    type_attr = f' type="{layout_type}"' if layout_type else ""
    hide = ' showMasterSp="0"' if hide_master else ""
    return (
        f'{_DECL}<p:sldLayout {_XMLNS}{type_attr} preserve="1"{hide}>'
        f'<p:cSld name="{escape(name)}">{_sp_tree(shapes)}</p:cSld>'
        "<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>"
    )


def agenda_tab(theme: Theme) -> int:
    """The agenda's tab stop (EMU): the number's 1.6 em, then the 16 px gap."""
    return px(1.6 * _pt_px(theme.type_scale.lead_pt) + 16)


def _office_default(theme: Theme, name: str) -> str:
    """An Office default no spec names, on the master's grid."""
    title = Box(x=MARGIN, y=72, w=983, h=88)
    shapes: list[str]
    if name == "Content with Caption":
        shapes = [
            placeholder_sp(
                2,
                "Title 1",
                "title",
                0,
                box=Box(x=MARGIN, y=72, w=379, h=136),
                prompt="Click to edit the title",
            ),
            placeholder_sp(
                3,
                "Content Placeholder 2",
                "obj",
                1,
                box=Box(x=451, y=72, w=781, h=544),
                prompt="Click to edit the text",
                levels=2,
            ),
            placeholder_sp(
                4,
                "Text Placeholder 3",
                "body",
                2,
                box=Box(x=MARGIN, y=232, w=379, h=384),
                prompt="Click to edit the text",
            ),
        ]
    elif name == "Title and Vertical Text":
        vertical = body_pr("t").replace('vert="horz"', 'vert="eaVert"')
        shapes = [
            placeholder_sp(
                2, "Title 1", "title", 0, box=title, prompt="Click to edit the title"
            ),
            placeholder_sp(
                3,
                "Vertical Text Placeholder 2",
                "body",
                1,
                box=Box(x=MARGIN, y=264, w=1184, h=352),
                body=vertical,
                prompt="Click to edit the text",
                levels=2,
            ),
        ]
    else:  # Vertical Title and Text
        vertical = body_pr("t").replace('vert="horz"', 'vert="eaVert"')
        shapes = [
            placeholder_sp(
                2,
                "Vertical Title 1",
                "title",
                0,
                box=Box(x=1088, y=72, w=144, h=544),
                body=vertical,
                prompt="Click to edit the title",
            ),
            placeholder_sp(
                3,
                "Vertical Text Placeholder 2",
                "body",
                1,
                box=Box(x=MARGIN, y=72, w=1016, h=544),
                body=vertical,
                prompt="Click to edit the text",
                levels=2,
            ),
        ]
    shapes += _footer_placeholders(theme, 5, slide_number=True)
    return _layout_document(name, shapes)


OFFICE_DEFAULTS = (
    "Content with Caption",
    "Title and Vertical Text",
    "Vertical Title and Text",
)


def layout_parts(theme: Theme, catalog: LayoutCatalog) -> list[LayoutPart]:
    """Every slide layout: the specs', then the Office defaults none of them names."""
    from naas_abi.apps.nexus.slides.gallery import SHEET_ORDER

    rank = {layout_id: i for i, layout_id in enumerate(SHEET_ORDER)}
    specs = sorted(
        catalog.values(), key=lambda spec: (rank.get(spec.id, len(rank)), spec.id)
    )
    parts = [LayoutPart(spec.pptx_layout, layout_xml(theme, spec)) for spec in specs]
    names = {part.name for part in parts}
    parts += [
        LayoutPart(name, _office_default(theme, name))
        for name in OFFICE_DEFAULTS
        if name not in names
    ]
    return parts


# --- the package ------------------------------------------------------------------------------


def _rels(items: Iterable[tuple[str, str, str]]) -> str:
    body = "".join(
        f'<Relationship Id="{rid}" Type="{kind if "://" in kind else f"{_RT}/{kind}"}" Target="{target}"/>'
        for rid, kind, target in items
    )
    return (
        f'{_DECL}<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f"{body}</Relationships>"
    )


def _content_types(layouts: int) -> str:
    overrides = [
        ("/ppt/presentation.xml", f"{_CT}.presentationml.presentation.main+xml"),
        ("/ppt/slideMasters/slideMaster1.xml", f"{_CT}.presentationml.slideMaster+xml"),
        ("/ppt/theme/theme1.xml", f"{_CT}.theme+xml"),
        ("/ppt/presProps.xml", f"{_CT}.presentationml.presProps+xml"),
        ("/ppt/viewProps.xml", f"{_CT}.presentationml.viewProps+xml"),
        ("/ppt/tableStyles.xml", f"{_CT}.presentationml.tableStyles+xml"),
        (
            "/docProps/core.xml",
            "application/vnd.openxmlformats-package.core-properties+xml",
        ),
        ("/docProps/app.xml", f"{_CT}.extended-properties+xml"),
    ] + [
        (
            f"/ppt/slideLayouts/slideLayout{i}.xml",
            f"{_CT}.presentationml.slideLayout+xml",
        )
        for i in range(1, layouts + 1)
    ]
    body = "".join(
        f'<Override PartName="{name}" ContentType="{kind}"/>'
        for name, kind in overrides
    )
    return (
        f'{_DECL}<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Default Extension="png" ContentType="image/png"/>'
        '<Default Extension="jpeg" ContentType="image/jpeg"/>'
        f"{body}</Types>"
    )


def _presentation() -> str:
    text_style = "".join(
        f'<a:lvl{i}pPr marL="0" algn="l" defTabSz="914400" rtl="0" eaLnBrk="1" latinLnBrk="0" hangingPunct="1">'
        f'<a:defRPr sz="1800" kern="1200"><a:solidFill><a:schemeClr val="tx1"/></a:solidFill>'
        f'<a:latin typeface="+mn-lt"/><a:ea typeface="+mn-ea"/><a:cs typeface="+mn-cs"/></a:defRPr></a:lvl{i}pPr>'
        for i in range(1, 10)
    )
    return (
        f'{_DECL}<p:presentation {_XMLNS} saveSubsetFonts="1">'
        '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
        f'<p:sldSz cx="{SLIDE_WIDTH}" cy="{SLIDE_HEIGHT}"/><p:notesSz cx="6858000" cy="9144000"/>'
        f'<p:defaultTextStyle><a:defPPr><a:defRPr lang="en-US"/></a:defPPr>{text_style}</p:defaultTextStyle>'
        "</p:presentation>"
    )


_PRES_PROPS = f"{_DECL}<p:presentationPr {_XMLNS}/>"
_VIEW_PROPS = (
    f'{_DECL}<p:viewPr {_XMLNS}><p:normalViewPr><p:restoredLeft sz="15620"/>'
    '<p:restoredTop sz="94660"/></p:normalViewPr><p:gridSpacing cx="76200" cy="76200"/></p:viewPr>'
)
_TABLE_STYLES = f'{_DECL}<a:tblStyleLst xmlns:a="{NS["a"]}" def="{{5C22544A-7EE6-4342-B048-85BDC9FD1C3A}}"/>'
_CORE = (
    f'{_DECL}<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties"'
    ' xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/"'
    ' xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><dc:title>Presentation</dc:title>'
    "</cp:coreProperties>"
)
_APP = (
    f'{_DECL}<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
    "<Application>Nexus Slides</Application><PresentationFormat>Widescreen</PresentationFormat>"
    "</Properties>"
)


def master_parts(
    theme: Theme | None = None, catalog: LayoutCatalog | None = None
) -> dict[str, bytes]:
    """Every part of the package, by its name in the zip, in order."""
    theme = theme or default_theme()
    catalog = catalog if catalog is not None else load_catalog()
    layouts = layout_parts(theme, catalog)
    parts: dict[str, str | bytes] = {
        "[Content_Types].xml": _content_types(len(layouts)),
        "_rels/.rels": _rels(
            [
                ("rId1", "officeDocument", "ppt/presentation.xml"),
                ("rId2", _CORE_PROPERTIES, "docProps/core.xml"),
                ("rId3", "extended-properties", "docProps/app.xml"),
            ]
        ),
        "docProps/core.xml": _CORE,
        "docProps/app.xml": _APP,
        "ppt/presentation.xml": _presentation(),
        "ppt/_rels/presentation.xml.rels": _rels(
            [
                ("rId1", "slideMaster", "slideMasters/slideMaster1.xml"),
                ("rId2", "theme", "theme/theme1.xml"),
                ("rId3", "presProps", "presProps.xml"),
                ("rId4", "viewProps", "viewProps.xml"),
                ("rId5", "tableStyles", "tableStyles.xml"),
            ]
        ),
        "ppt/presProps.xml": _PRES_PROPS,
        "ppt/viewProps.xml": _VIEW_PROPS,
        "ppt/tableStyles.xml": _TABLE_STYLES,
        "ppt/theme/theme1.xml": to_theme1_xml(theme),
        "ppt/slideMasters/slideMaster1.xml": master_xml(theme, len(layouts)),
        "ppt/slideMasters/_rels/slideMaster1.xml.rels": _rels(
            [
                (f"rId{i}", "slideLayout", f"../slideLayouts/slideLayout{i}.xml")
                for i in range(1, len(layouts) + 1)
            ]
            + [(f"rId{len(layouts) + 1}", "theme", "../theme/theme1.xml")]
        ),
    }
    for i, layout in enumerate(layouts, start=1):
        parts[f"ppt/slideLayouts/slideLayout{i}.xml"] = layout.xml
        parts[f"ppt/slideLayouts/_rels/slideLayout{i}.xml.rels"] = _rels(
            [("rId1", "slideMaster", "../slideMasters/slideMaster1.xml")]
        )
    return {
        name: v if isinstance(v, bytes) else v.encode("utf-8")
        for name, v in parts.items()
    }


def zip_parts(parts: Mapping[str, bytes]) -> bytes:
    """The parts as a zip, the same bytes for the same parts."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in parts.items():
            info = zipfile.ZipInfo(name, date_time=_ZIP_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, data, compresslevel=9)
    return out.getvalue()


def base_package() -> bytes:
    """``base.pptx``: the master on the default theme."""
    return zip_parts(master_parts())


def read_parts(package: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(package)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


# What a theme changes in ``base.pptx``.
THEMED_PARTS = ("ppt/theme/theme1.xml", "ppt/slideMasters/slideMaster1.xml")


@lru_cache(maxsize=16)
def _themed(theme_json: str, catalog_key: tuple[str, ...]) -> bytes:
    from naas_abi.apps.nexus.slides.theme import load_theme

    theme = load_theme(theme_json)
    catalog = _catalogs[catalog_key]
    base = read_parts(BASE_PPTX.read_bytes()) if BASE_PPTX.is_file() else master_parts()
    fresh = master_parts(theme, catalog)
    if set(fresh) != set(base):  # a catalog other than the built-in one
        return zip_parts(fresh)
    themed = dict(base)
    for name in fresh:
        if name in THEMED_PARTS or name.startswith("ppt/slideLayouts/slideLayout"):
            themed[name] = fresh[name]
    return zip_parts(themed)


_catalogs: dict[tuple[str, ...], LayoutCatalog] = {}


def themed_package(theme: Theme, catalog: LayoutCatalog | None = None) -> bytes:
    """``base.pptx`` on ``theme``: its theme1.xml, master and layouts rewritten."""
    catalog = catalog if catalog is not None else load_catalog()
    key = tuple(sorted(f"{s.id}:{hash(s.model_dump_json())}" for s in catalog.values()))
    _catalogs[key] = catalog
    return _themed(theme.model_dump_json(), key)


def write_base(path: Path = BASE_PPTX) -> None:
    path.write_bytes(base_package())


def base_is_current(path: Path = BASE_PPTX) -> bool:
    """Whether the committed ``base.pptx`` holds what the specs generate."""
    if not path.is_file():
        return False
    return read_parts(path.read_bytes()) == master_parts()


__all__ = [
    "BASE_PPTX",
    "EMU_PER_PX",
    "SLIDE_HEIGHT",
    "SLIDE_WIDTH",
    "agenda_tab",
    "base_is_current",
    "base_package",
    "footer_boxes",
    "master_parts",
    "px",
    "themed_package",
    "write_base",
]

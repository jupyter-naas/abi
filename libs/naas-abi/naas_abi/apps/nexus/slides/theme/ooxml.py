"""``ppt/theme/theme1.xml`` of a deck's PPTX, from its theme.

- **Colour scheme** (``a:clrScheme``): the twelve slots shapes reference with
  ``a:schemeClr``, so changing the theme recolours the deck. On a light background
  dk1 is the ink, lt1 the background, dk2 ``deep`` (accent 1 made readable) and lt2 the
  surface; on a dark background the pairs swap (dk1 the background, lt1 the ink, dk2 the
  surface, lt2 ``deep``) and the master maps them back with ``color_map``. accent1-6
  are the palette's accents as chosen (fills), hlink and folHlink the readable links.
- **Font scheme** (``a:fontScheme``): the heading font is the major font, the body font
  the minor one. Text runs name no font: they inherit ``+mj-lt`` / ``+mn-lt``
  (``fonts.HEADING_FONT_REF``, ``fonts.BODY_FONT_REF``).
- **Format scheme**: flat fills and plain lines, no gradient, no shadow.

The master that uses it (layouts, placeholders) is the PPTX export's (#2208).
"""

from __future__ import annotations

import xml.etree.ElementTree as ET

from naas_abi.apps.nexus.slides.theme.model import Theme
from naas_abi.apps.nexus.slides.theme.roles import ThemeRoles, resolve_roles

DRAWINGML = "http://schemas.openxmlformats.org/drawingml/2006/main"
ET.register_namespace("a", DRAWINGML)

_DECLARATION = b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'


def _a(tag: str) -> str:
    return f"{{{DRAWINGML}}}{tag}"


def color_scheme(theme: Theme) -> dict[str, str]:
    """The twelve slots of ``a:clrScheme``, in order, as ``#rrggbb``."""
    roles: ThemeRoles = resolve_roles(theme)
    if roles.light_background:
        pairs = {
            "dk1": roles.ink,
            "lt1": roles.background,
            "dk2": roles.deep,
            "lt2": roles.surface,
        }
    else:
        pairs = {
            "dk1": roles.background,
            "lt1": roles.ink,
            "dk2": roles.surface,
            "lt2": roles.deep,
        }
    scheme = dict(pairs)
    for index, accent in enumerate(roles.accents, start=1):
        scheme[f"accent{index}"] = accent
    scheme["hlink"] = roles.link
    scheme["folHlink"] = roles.followed_link
    return scheme


def color_map(theme: Theme) -> dict[str, str]:
    """The attributes of the slide master's ``p:clrMap``: background 1 is the theme's
    background and text 1 its ink, on a dark background too."""
    light = resolve_roles(theme).light_background
    mapping = (
        {"bg1": "lt1", "tx1": "dk1", "bg2": "lt2", "tx2": "dk2"}
        if light
        else {"bg1": "dk1", "tx1": "lt1", "bg2": "dk2", "tx2": "lt2"}
    )
    mapping.update({f"accent{i}": f"accent{i}" for i in range(1, 7)})
    mapping.update({"hlink": "hlink", "folHlink": "folHlink"})
    return mapping


def _scheme_fill(parent: ET.Element, modifier: tuple[str, str] | None = None) -> None:
    fill = ET.SubElement(parent, _a("solidFill"))
    color = ET.SubElement(fill, _a("schemeClr"), val="phClr")
    if modifier:
        ET.SubElement(color, _a(modifier[0]), val=modifier[1])


def _format_scheme(parent: ET.Element) -> None:
    fmt = ET.SubElement(parent, _a("fmtScheme"), name="Flat")
    fills = ET.SubElement(fmt, _a("fillStyleLst"))
    for modifier in (None, ("tint", "60000"), ("shade", "80000")):
        _scheme_fill(fills, modifier)
    lines = ET.SubElement(fmt, _a("lnStyleLst"))
    for width in ("6350", "12700", "19050"):
        line = ET.SubElement(
            lines, _a("ln"), w=width, cap="flat", cmpd="sng", algn="ctr"
        )
        _scheme_fill(line)
        ET.SubElement(line, _a("prstDash"), val="solid")
        ET.SubElement(line, _a("miter"), lim="800000")
    effects = ET.SubElement(fmt, _a("effectStyleLst"))
    for _ in range(3):
        ET.SubElement(ET.SubElement(effects, _a("effectStyle")), _a("effectLst"))
    backgrounds = ET.SubElement(fmt, _a("bgFillStyleLst"))
    for modifier in (None, ("tint", "95000"), ("shade", "90000")):
        _scheme_fill(backgrounds, modifier)


def _font(parent: ET.Element, tag: str, typeface: str) -> None:
    font = ET.SubElement(parent, _a(tag))
    ET.SubElement(font, _a("latin"), typeface=typeface)
    ET.SubElement(font, _a("ea"), typeface="")
    ET.SubElement(font, _a("cs"), typeface="")


def to_theme1_xml(theme: Theme) -> bytes:
    """``theme1.xml`` of the theme, UTF-8 bytes with the XML declaration."""
    root = ET.Element(_a("theme"), name=theme.name)
    elements = ET.SubElement(root, _a("themeElements"))
    colors = ET.SubElement(elements, _a("clrScheme"), name=theme.name)
    for slot, value in color_scheme(theme).items():
        ET.SubElement(
            ET.SubElement(colors, _a(slot)), _a("srgbClr"), val=value[1:].upper()
        )
    fonts = ET.SubElement(elements, _a("fontScheme"), name=theme.name)
    _font(fonts, "majorFont", theme.fonts.heading)
    _font(fonts, "minorFont", theme.fonts.body)
    _format_scheme(elements)
    ET.SubElement(root, _a("objectDefaults"))
    ET.SubElement(root, _a("extraClrSchemeLst"))
    return _DECLARATION + ET.tostring(root, encoding="unicode").encode("utf-8")

"""Fonts of a theme: office fonts and the stack the HTML render and the PPTX share.

Neither python-pptx nor a browser embeds a font in a deck: PowerPoint substitutes a font it
does not have. A theme therefore names an office font (installed with Microsoft Office),
and the HTML render falls back to faces with the same metrics, so that a line breaks at
the same word in the browser and in PowerPoint (Arial: Liberation Sans, Arimo).

In the PPTX, the theme's fonts are the major (headings) and minor (body) fonts of
``theme1.xml``; text runs carry no font of their own and inherit them through
``HEADING_FONT_REF`` and ``BODY_FONT_REF``.
"""

from __future__ import annotations

HEADING_FONT_REF = "+mj-lt"
BODY_FONT_REF = "+mn-lt"

DEFAULT_FONT = "Arial"

_SANS = '"Liberation Sans", Arimo, sans-serif'
_SERIF = '"Liberation Serif", Tinos, serif'

# Office font -> what follows it in the stack: its metric-compatible faces first.
OFFICE_FONTS: dict[str, str] = {
    "Arial": _SANS,
    "Aptos": f"Arial, {_SANS}",
    "Calibri": f"Carlito, Arial, {_SANS}",
    "Segoe UI": f"Arial, {_SANS}",
    "Tahoma": f"Verdana, Arial, {_SANS}",
    "Trebuchet MS": f"Arial, {_SANS}",
    "Verdana": f'"DejaVu Sans", Arial, {_SANS}',
    "Cambria": f'Caladea, "Times New Roman", {_SERIF}',
    "Georgia": f'Gelasio, "Times New Roman", {_SERIF}',
    "Garamond": f'"EB Garamond", "Times New Roman", {_SERIF}',
    "Times New Roman": _SERIF,
    "Courier New": '"Liberation Mono", Cousine, monospace',
}

_GENERIC = {"serif", "sans-serif", "monospace", "system-ui", "cursive", "fantasy"}


def _family_names(css_stack: str) -> list[str]:
    return [
        part.strip().strip("'\"").strip()
        for part in css_stack.split(",")
        if part.strip()
    ]


def office_font(name: str | None) -> str | None:
    """The office font a name is (case ignored), with its usual spelling; None otherwise."""
    if not name:
        return None
    wanted = name.strip().strip("'\"").lower()
    return next((font for font in OFFICE_FONTS if font.lower() == wanted), None)


def office_font_of_stack(css_stack: str | None) -> str | None:
    """The first office font of a CSS font stack (``"halyard-text, Arial, sans-serif"``:
    Arial), None when it has none. A web font is never chosen: PowerPoint has none."""
    for family in _family_names(css_stack or ""):
        found = office_font(family)
        if found:
            return found
    return None


def font_stack(name: str) -> str:
    """The CSS ``font-family`` of a theme font: the font, then metric-compatible faces.
    A font that is not an office font falls back to Arial's metrics."""
    office = office_font(name)
    family = office or name.strip().strip("'\"")
    quoted = (
        f'"{family}"' if " " in family and family.lower() not in _GENERIC else family
    )
    tail = OFFICE_FONTS[office] if office else f"Arial, {_SANS}"
    return f"{quoted}, {tail}"

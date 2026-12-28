"""How each slot's text looks in the PPTX: the element its layout template draws it
with, read from the template, and the theme's roles that element reads.

A layout template (``layouts/<id>/slide.html``) places one element per slot,
``{{ slot("<slot>", "<element>", anchor=…, align=…, tone=…) }}``; the element's
stylesheet (``elements/<element>.css``) reads the theme's roles only. The PPTX
master writes the same roles into each layout placeholder's list style: the font as
a theme font (``+mj-lt`` for headings, ``+mn-lt`` for the body), the size from the
type scale, the colour as a scheme colour (``schemeClr``), never a hard RGB. So a
change of font or colour in PowerPoint's theme restyles the whole deck.

``ELEMENT_STYLES`` mirrors the stylesheets; ``styles_test.py`` checks it against the
CSS the render computes in Chromium.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Literal

from naas_abi.apps.nexus.slides.chrome import scrim_roles
from naas_abi.apps.nexus.slides.spec import LAYOUTS_DIR, LayoutSpec
from naas_abi.apps.nexus.slides.theme import Theme, resolve_roles

Font = Literal["heading", "body"]
Size = Literal["title", "display", "lead", "body", "caption", "footer"]
Line = Literal["title", "body", "single"]
# A colour role of the theme (``slides.theme.roles``), as the PPTX draws it.
Colour = Literal[
    "ink",
    "ink_muted",
    "background",
    "surface",
    "accent_text",
    "accent_1",
    "on_accent_1",
    "on_scrim",
]
Anchor = Literal["t", "ctr", "b"]
Align = Literal["l", "ctr", "r"]


@dataclass(frozen=True)
class TextStyle:
    font: Font = "body"
    size: Size = "body"
    bold: bool = False
    colour: Colour = "ink"
    line: Line = "body"
    anchor: Anchor = "t"
    align: Align = "l"
    # A text slot: paragraphs on level 1, ``- `` bullets on level 2. A list slot:
    # every item a bullet, on level 1.
    bullets: Literal["none", "text", "all"] = "none"


# Each element of ``elements/elements.html`` with the roles its stylesheet reads.
ELEMENT_STYLES: dict[str, TextStyle] = {
    "title": TextStyle(font="heading", size="title", bold=True, line="title"),
    "display": TextStyle(font="heading", size="display", bold=True, line="title"),
    "lead": TextStyle(size="lead", colour="ink_muted"),
    "text": TextStyle(bullets="text"),
    "bullets": TextStyle(bullets="all"),
    "heading": TextStyle(font="heading", bold=True),
    "figure": TextStyle(
        font="heading", size="display", bold=True, colour="accent_text", line="title"
    ),
    "label": TextStyle(colour="ink_muted"),
    "caption": TextStyle(size="caption", colour="ink_muted"),
    # The agenda's rows: the entry in the lead size, its number in the heading font.
    "entries": TextStyle(size="lead"),
}
# Elements drawn as pictures, never as text.
PICTURE_ELEMENTS = frozenset({"picture", "logo"})

_SLOT_CALL = re.compile(
    r'slot\(\s*"(?P<name>[^"]+)"\s*(?:%\s*\w+\s*)?,\s*"(?P<element>[a-z]+)"(?P<options>[^)]*)\)'
)
_OPTION = re.compile(r'(\w+)\s*=\s*"([^"]*)"')
_LOOP_NAME = re.compile(r"%[ds]")


@dataclass(frozen=True)
class SlotElement:
    """The element a layout template draws a slot with, and its options."""

    element: str
    anchor: str = "top"
    align: str = "start"
    tone: str = "ink"
    size: str = "body"


@lru_cache(maxsize=64)
def _template_calls(path: str) -> tuple[tuple[str, SlotElement], ...]:
    text = Path(path).read_text(encoding="utf-8")
    calls = []
    for match in _SLOT_CALL.finditer(text):
        options = dict(_OPTION.findall(match.group("options")))
        element = SlotElement(
            element=match.group("element"),
            anchor=options.get("anchor", "top"),
            align=options.get("align", "start"),
            tone=options.get("tone", "ink"),
            size=options.get("size", "body"),
        )
        calls.append((match.group("name"), element))
    return tuple(calls)


def slot_elements(
    spec: LayoutSpec, layout_dirs: tuple[Path, ...] = (LAYOUTS_DIR,)
) -> dict[str, SlotElement]:
    """Each slot of the layout and the element its template draws it with. A name
    written ``"body_%d" % i`` in a loop stands for every slot of that pattern."""
    template = next(
        (
            d / spec.id / "slide.html"
            for d in layout_dirs
            if (d / spec.id / "slide.html").is_file()
        ),
        None,
    )
    if template is None:
        return {}
    out: dict[str, SlotElement] = {}
    for name, element in _template_calls(str(template)):
        if _LOOP_NAME.search(name):
            pattern = re.compile(
                "^" + re.escape(name).replace("%d", r"\d+").replace("%s", r"\w+") + "$"
            )
            for slot in spec.slots:
                if pattern.match(slot):
                    out[slot] = element
        elif name in spec.slots:
            out[name] = element
    return out


def slot_style(element: SlotElement) -> TextStyle | None:
    """The text style of a slot drawn with ``element``; None for a picture."""
    if element.element in PICTURE_ELEMENTS:
        return None
    style = ELEMENT_STYLES.get(element.element, TextStyle())
    if element.element == "bullets" and element.size == "caption":
        style = replace(style, size="caption", colour="ink_muted")
    if element.anchor == "bottom":
        style = replace(style, anchor="b")
    elif element.anchor == "center":
        style = replace(style, anchor="ctr")
    if element.align == "center":
        style = replace(style, align="ctr")
    elif element.align == "end":
        style = replace(style, align="r")
    if element.tone == "inverse":
        style = replace(style, colour="on_scrim")
    return style


# --- the theme's values ------------------------------------------------------------------


def size_pt(theme: Theme, size: Size) -> float:
    scale = theme.type_scale
    return {
        "title": scale.title_pt,
        "display": scale.title_pt * 1.5,
        "lead": scale.lead_pt,
        "body": scale.body_pt,
        "caption": scale.caption_pt,
        "footer": scale.footer_pt,
    }[size]


def line_height(theme: Theme, line: Line) -> float:
    """The CSS line height, as a share of the font size."""
    if line == "single":
        return 1.0
    heights = theme.type_scale.line_height_pct
    return (heights.title if line == "title" else heights.body) / 100


# PowerPoint's single line is 1.2 × the font size: a CSS line height is written as a
# share of it (``spcPct``), which PowerPoint and LibreOffice both keep exactly.
SINGLE_LINE = 1.2


def line_spacing_pct(theme: Theme, line: Line) -> int:
    """``a:spcPct`` (thousandths of a percent) of a CSS line height."""
    return round(line_height(theme, line) / SINGLE_LINE * 100_000)


@dataclass(frozen=True)
class SchemeColour:
    """``<a:schemeClr val>`` and its modifiers (``lumMod``, ``lumOff``, ``alpha``)."""

    val: str
    mods: tuple[tuple[str, int], ...] = ()

    def xml(self) -> str:
        inner = "".join(f'<a:{name} val="{value}"/>' for name, value in self.mods)
        return (
            f'<a:schemeClr val="{self.val}">{inner}</a:schemeClr>'
            if inner
            else f'<a:schemeClr val="{self.val}"/>'
        )

    def with_alpha(self, alpha: float) -> SchemeColour:
        return SchemeColour(self.val, (*self.mods, ("alpha", round(alpha * 100_000))))


def _hls(color: str) -> tuple[float, float, float]:
    import colorsys

    r, g, b = (int(color[i : i + 2], 16) / 255 for i in (1, 3, 5))
    return colorsys.rgb_to_hls(r, g, b)


def _toward(base: str, target: str) -> tuple[tuple[str, int], ...]:
    """The modifiers that take the theme colour ``base`` to ``target``, as PowerPoint's
    own variants of a theme colour are written: hue offset, saturation, then
    lightness (``lumMod``, ``lumOff``), applied in that order."""
    h1, l1, s1 = _hls(base)
    h2, l2, s2 = _hls(target)
    mods: list[tuple[str, int]] = []
    if s2 > 0.005 and abs(h2 - h1) > 0.001:
        offset = (h2 - h1) % 1.0
        mods.append(("hueOff", round(offset * 21_600_000)))
    if abs(s2 - s1) > 0.002:
        if s1 > 0.005:
            mods.append(("satMod", round(s2 / s1 * 100_000)))
        else:
            mods.append(("satOff", round(s2 * 100_000)))
    if abs(l2 - l1) > 0.001:
        if l2 > l1:  # lighter: L' = L·(1 - t) + t
            t = (l2 - l1) / (1 - l1) if l1 < 1 else 0
            mods += [
                ("lumMod", round((1 - t) * 100_000)),
                ("lumOff", round(t * 100_000)),
            ]
        else:  # darker: L' = L·(1 - t)
            mods.append(("lumMod", round(l2 / l1 * 100_000) if l1 > 0 else 0))
    return tuple(mods)


def scheme_colour(theme: Theme, role: str) -> SchemeColour:
    """A theme role as a scheme colour of ``theme1.xml`` (through the master's
    ``clrMap``: ``tx1`` is the ink and ``bg1`` the background on any theme, ``bg2``
    the surface, ``tx2`` the deep accent)."""
    roles = resolve_roles(theme)
    if role == "ink":
        return SchemeColour("tx1")
    if role == "background":
        return SchemeColour("bg1")
    if role == "surface":
        return SchemeColour("bg2")
    if role == "deep":
        return SchemeColour("tx2")
    if role == "ink_muted":
        return SchemeColour("tx1", _toward(roles.ink, roles.ink_muted))
    if role == "link":
        return SchemeColour("hlink")
    if role == "accent_text":
        return SchemeColour(
            "accent1" if roles.accent_text == roles.accents[0] else "tx1"
        )
    if role.startswith("accent_"):
        return SchemeColour(f"accent{int(role.rsplit('_', 1)[1])}")
    if role.startswith("on_accent_"):
        index = int(role.rsplit("_", 1)[1]) - 1
        return SchemeColour("tx1" if roles.on_accents[index] == roles.ink else "bg1")
    if role in ("scrim", "on_scrim"):
        scrim, _ = scrim_roles(theme)
        ink_is_scrim = scrim == "--slide-ink"
        if role == "scrim":
            return SchemeColour("tx1" if ink_is_scrim else "bg1")
        return SchemeColour("bg1" if ink_is_scrim else "tx1")
    raise KeyError(f"unknown colour role {role!r}")


def role_of_colour(theme: Theme, rgb: str, candidates: tuple[str, ...]) -> str:
    """The role among ``candidates`` whose colour is nearest ``rgb`` (``#rrggbb``):
    how a colour the render computed is written back as a role."""
    from naas_abi.apps.nexus.slides.theme import css_variables

    variables = css_variables(theme)
    names = {
        "ink": "--slide-ink",
        "ink_muted": "--slide-ink-muted",
        "background": "--slide-background",
        "surface": "--slide-surface",
        "accent_text": "--slide-accent-text",
        "link": "--slide-link",
        **{f"accent_{i}": f"--slide-accent-{i}" for i in range(1, 7)},
        **{f"on_accent_{i}": f"--slide-on-accent-{i}" for i in range(1, 7)},
    }

    def distance(role: str) -> float:
        value = variables[names[role]]
        return sum(
            (int(value[i : i + 2], 16) - int(rgb[i : i + 2], 16)) ** 2
            for i in (1, 3, 5)
        )

    return min(candidates, key=distance)


__all__ = [
    "ELEMENT_STYLES",
    "SINGLE_LINE",
    "SchemeColour",
    "SlotElement",
    "TextStyle",
    "line_height",
    "line_spacing_pct",
    "role_of_colour",
    "scheme_colour",
    "size_pt",
    "slot_elements",
    "slot_style",
]

"""The master chrome: the grid every layout is drawn on, and what every slide shares.

The canvas is 1280×720 px (13.333 × 7.5 in at 96 dpi). The grid has 12 columns
between 48 px side margins, with a 24 px gutter; the layout specs place their boxes
on it. The chrome sits on the master, never in a layout's slots:

- the footer row: the logo on the left, the confidentiality mention and the slide
  number on the right (PowerPoint's ``ftr`` and ``sldNum`` placeholders, idx 11 and 12);
- the logo at the top left of the cover (the closing slide has a logo slot of its own);
- the tab bar at the very top of the content slides whose spec says ``tabs``: the deck's
  section dividers as tabs, the current section's tab drawn like an active browser tab,
  joined to the slide's surface. It is derived from the section dividers, as the agenda
  is, and is never a slot. Before the first section no tab is active: the bar still
  shows, so the title band never moves and the reader sees the deck's map from the
  start. A deck without a section divider has no bar.
- the number of a section divider, generated from the order of the sections (01, 02…).

Which slides carry the footer and the logo follows the layout's role (``chrome_for``).
The PPTX master (#2208) reads the same boxes: the footer and the logo are placeholders,
the tabs and the section number native shapes drawn per slide.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from naas_abi.apps.nexus.slides.spec import CANVAS_WIDTH, Box, LayoutRole

MARGIN = 48
GUTTER = 24
COLUMNS = 12
COLUMN_WIDTH = (CANVAS_WIDTH - 2 * MARGIN - (COLUMNS - 1) * GUTTER) / COLUMNS


def column_x(index: int) -> int:
    """Left edge of column ``index`` (0 to 11)."""
    return round(MARGIN + index * (COLUMN_WIDTH + GUTTER))


def span_width(columns: int) -> int:
    """Width of ``columns`` adjacent columns and the gutters between them."""
    return round(columns * COLUMN_WIDTH + (columns - 1) * GUTTER)


# The footer row, under the body and the source line.
FOOTER = Box(x=MARGIN, y=664, w=CANVAS_WIDTH - 2 * MARGIN, h=24)
# The logo of the cover.
LOGO = Box(x=MARGIN, y=MARGIN, w=240, h=40)
# The section divider's generated number (01, 02…), in the accent.
SECTION_NUMBER = Box(x=MARGIN, y=184, w=177, h=64)

# The tab bar: a band on the surface colour across the top of a content slide, and at
# most MAX_TABS tabs of equal width from the left margin. A tab's label sits inside it,
# TAB_PADDING from each side, on one line. The active tab is filled with the slide's
# background (it joins the slide), with an accent rule TAB_RULE high along its top; the
# others are its label only, quieter.
# Every shape of the slides is square: rectangles in the PPTX, no border radius in
# the CSS (render_test checks it).
TAB_BAR = Box(x=0, y=0, w=CANVAS_WIDTH, h=40)
MAX_TABS = 7
TAB_WIDTH = 160
TAB_GAP = 8
TAB_TOP = 8
TAB_PADDING = 16
TAB_RULE = 2

# The slide's body area: between the side margins, under the tab bar and above the
# footer row. Every box a layout places stays inside it, a full-bleed picture aside
# (the render check measures it, rule ``outside``).
BODY = Box(x=MARGIN, y=TAB_BAR.h, w=CANVAS_WIDTH - 2 * MARGIN, h=FOOTER.y - TAB_BAR.h)


def tab_box(index: int) -> Box:
    """The box of tab ``index`` (0 to MAX_TABS - 1)."""
    return Box(
        x=MARGIN + index * (TAB_WIDTH + TAB_GAP),
        y=TAB_TOP,
        w=TAB_WIDTH,
        h=TAB_BAR.h - TAB_TOP,
    )


def tab_label_box(index: int) -> Box:
    tab = tab_box(index)
    return Box(x=tab.x + TAB_PADDING, y=tab.y, w=tab.w - 2 * TAB_PADDING, h=tab.h)


# Inside the box of an item of a structured slot (a workflow step, a graph box, a
# person of an organization chart): its padding and the gap between its fields. The
# fields' boxes are the element's (``elements/structured.css``), read from the render.
ITEM_PADDING = 16
FIELD_GAP = 4

# PowerPoint's footer placeholders, by OOXML type: their idx on every layout.
PPTX_FOOTER_PLACEHOLDERS = {"dt": 10, "ftr": 11, "sldNum": 12}


@dataclass(frozen=True)
class Chrome:
    footer: bool
    slide_number: bool
    footer_logo: bool
    logo: bool


def chrome_for(role: LayoutRole) -> Chrome:
    if role is LayoutRole.COVER:
        return Chrome(footer=True, slide_number=False, footer_logo=False, logo=True)
    if role is LayoutRole.CLOSING:
        # Its logo is a slot (the theme's logo when empty).
        return Chrome(footer=True, slide_number=False, footer_logo=False, logo=False)
    return Chrome(footer=True, slide_number=True, footer_logo=True, logo=False)


def box_style(box: Box) -> str:
    return f"left:{box.x}px;top:{box.y}px;width:{box.w}px;height:{box.h}px"


# --- the scrim of a full-bleed picture (cover-image) -------------------------------------
#
# A picture covering the slide carries its text on a scrim that is always dark: the
# darker of the theme's ink and background, the text in the lighter of the two
# (``scrim_roles``), and the dark logo. The scrim is a vertical gradient, opaque at
# SCRIM_TEXT_TOP and below (the text zone, from the bottom of the slide), fading to
# SCRIM_TOP_RATIO of that opacity at the top, where the logo sits. Its opacity is the
# least that keeps the text readable over the worst picture, pure white (a black one
# only helps a light text): TEXT_CONTRAST (4.5:1) for the subtitle, the date and the
# footer, LARGE_TEXT_CONTRAST (3:1) for the display title. The PPTX (#2208) draws the
# same rectangle with a gradient fill of the scrim's role, at the same stops.

SCRIM = Box(x=0, y=0, w=CANVAS_WIDTH, h=720)
# Where the full opacity starts, from the top of the slide: above the title's box.
SCRIM_TEXT_TOP = 360
SCRIM_TOP_RATIO = 0.35
SCRIM_STEP = 0.01
SCRIM_FLOOR = 0.5


def _composite(ink: str, picture: str, alpha: float) -> str:
    from naas_abi.apps.nexus.slides.theme.color import mix

    return mix(picture, ink, alpha)


def scrim_roles(theme: Any) -> tuple[str, str]:
    """The scrim's role and the text's, as custom property names: the darker of the
    ink and the background for the scrim, the lighter for the text."""
    from naas_abi.apps.nexus.slides.theme import css_variables
    from naas_abi.apps.nexus.slides.theme.color import luminance

    roles = css_variables(theme)
    ink, background = "--slide-ink", "--slide-background"
    if luminance(roles[ink]) <= luminance(roles[background]):
        return ink, background
    return background, ink


def scrim_colours(theme: Any) -> tuple[str, str]:
    """The scrim's colour and the text's, as the theme resolves them."""
    from naas_abi.apps.nexus.slides.theme import css_variables

    roles = css_variables(theme)
    scrim, text = scrim_roles(theme)
    return roles[scrim], roles[text]


def scrim_contrast(theme: Any, alpha: float) -> float:
    """The text's worst contrast on the scrim at ``alpha``, over a white or a black
    picture."""
    from naas_abi.apps.nexus.slides.theme.color import contrast_ratio

    scrim, text = scrim_colours(theme)
    return min(
        contrast_ratio(text, _composite(scrim, picture, alpha))
        for picture in ("#ffffff", "#000000")
    )


def scrim_alpha(theme: Any, minimum: float = 4.5) -> float:
    """The scrim's opacity in the text zone: the least, by steps of SCRIM_STEP and at
    least SCRIM_FLOOR, at which the text reads at ``minimum`` on any picture."""
    alpha = SCRIM_FLOOR
    while alpha < 1 and scrim_contrast(theme, alpha) < minimum:
        alpha = round(alpha + SCRIM_STEP, 2)
    return min(alpha, 1.0)


def scrim_stops(theme: Any) -> list[tuple[float, float]]:
    """The gradient's stops, (position from the top of the slide, 0 to 1; opacity)."""
    alpha = scrim_alpha(theme)
    top = SCRIM_TEXT_TOP / SCRIM.h
    return [(0.0, round(alpha * SCRIM_TOP_RATIO, 3)), (top, alpha), (1.0, alpha)]

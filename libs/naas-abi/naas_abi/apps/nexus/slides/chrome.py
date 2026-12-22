"""The master chrome: the grid every layout is drawn on, and what every slide shares.

The canvas is 1280×720 px (13.333 × 7.5 in at 96 dpi). The grid has 12 columns
between 48 px side margins, with a 24 px gutter; the layout specs place their boxes
on it. The chrome sits on the master, never in a layout's slots:

- the footer row: the logo on the left, the confidentiality mention and the slide
  number on the right (PowerPoint's ``ftr`` and ``sldNum`` placeholders, idx 11 and 12);
- the logo at the top left of the cover and the closing slide.

Which slides carry which piece follows the layout's role (``chrome_for``): the cover
and the closing slide show the large logo and the confidentiality mention, without a
number; a blank slide shows the footer only; every other slide the whole footer.
The PPTX master (#2208) reads the same boxes.
"""

from __future__ import annotations

from dataclasses import dataclass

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
# The logo of the cover and the closing slide.
LOGO = Box(x=MARGIN, y=MARGIN, w=240, h=40)

# PowerPoint's footer placeholders, by OOXML type: their idx on every layout.
PPTX_FOOTER_PLACEHOLDERS = {"dt": 10, "ftr": 11, "sldNum": 12}


@dataclass(frozen=True)
class Chrome:
    footer: bool
    slide_number: bool
    footer_logo: bool
    logo: bool


def chrome_for(role: LayoutRole) -> Chrome:
    if role in (LayoutRole.COVER, LayoutRole.CLOSING):
        return Chrome(footer=True, slide_number=False, footer_logo=False, logo=True)
    return Chrome(footer=True, slide_number=True, footer_logo=True, logo=False)


def box_style(box: Box) -> str:
    return f"left:{box.x}px;top:{box.y}px;width:{box.w}px;height:{box.h}px"

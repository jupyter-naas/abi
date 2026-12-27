"""A theme from an organization's branding.

``Brand`` holds the branding fields a theme reads, already resolved for a workspace
(its overrides applied by the caller). Each field of the theme is the brand's own when
it sets one, else it is derived from what the branding had before deck themes
(primary, accent and background colours, one font family, logos):

- **background**: the deck background, else the branding's background colour, else white;
- **ink**: the brand's ink, else the house dark ink (light ink on a dark background);
- **accents 1-6**: each one the brand sets; the others are the primary colour, the accent
  colour, then the primary's hue turned away from the colours already there (a grey
  primary gives shades instead);
- **hyperlinks**: accents 1 and 2 made readable on the background;
- **fonts**: the heading and body fonts, else the first office font of the font family,
  else Arial;
- **logos**: the logo for light backgrounds, else the wide logo, else the square one; the
  one for dark backgrounds only when the brand sets it.

No colour is refused here: ``roles.py`` decides what may be drawn where.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from naas_abi.apps.nexus.slides.theme.color import (
    hue_and_saturation,
    is_light,
    mix,
    normalize_hex,
    readable_variant,
    rotate_hue,
)
from naas_abi.apps.nexus.slides.theme.fonts import DEFAULT_FONT, office_font_of_stack
from naas_abi.apps.nexus.slides.theme.model import (
    Fonts,
    Logos,
    Palette,
    Theme,
    TypeScale,
)
from naas_abi.apps.nexus.slides.theme.roles import DARK_INK, LIGHT_INK

ACCENT_COUNT = 6
# The platform's primary colour when a brand sets none.
DEFAULT_PRIMARY = "#22c55e"
# Hue turns tried, in order, for the accents a brand leaves to derive.
_HUE_TURNS = (150, 210, 60, 300, 105, 255, 30, 330, 180, 90, 270, 120)
_MIN_HUE_GAP = 25.0


@dataclass(frozen=True)
class Brand:
    # The branding fields from before deck themes.
    primary_color: str | None = None
    accent_color: str | None = None
    background_color: str | None = None
    font_family: str | None = None
    logo_square_url: str | None = None
    logo_wide_url: str | None = None
    # The deck theme's own fields (#2203): unset means derived.
    ink: str | None = None
    background: str | None = None
    accents: Sequence[str | None] = field(default_factory=tuple)
    heading_font: str | None = None
    body_font: str | None = None
    logo_light_url: str | None = None
    logo_dark_url: str | None = None


def _color(value: str | None) -> str | None:
    return normalize_hex(value) if value else None


def _hue_gap(a: float, b: float) -> float:
    gap = abs(a - b) % 360
    return min(gap, 360 - gap)


def derive_accents(
    primary: str, accent: str | None, chosen: Sequence[str | None], background: str
) -> tuple[str, ...]:
    """Six accents: the chosen ones in place, the others derived."""
    chosen = [_color(c) for c in list(chosen)[:ACCENT_COUNT]]
    chosen += [None] * (ACCENT_COUNT - len(chosen))
    pool: list[str] = [primary]
    if accent and accent != primary:
        pool.append(accent)
    _hue, saturation = hue_and_saturation(primary)
    if saturation < 0.1:
        # A grey brand: shades of the primary toward the background and away from it.
        far = "#000000" if is_light(background) else "#ffffff"
        pool += [mix(primary, background, t) for t in (0.3, 0.55)]
        pool += [mix(primary, far, t) for t in (0.3, 0.55, 0.8)]
    else:
        for turn in _HUE_TURNS:
            candidate = rotate_hue(primary, turn)
            taken = [hue_and_saturation(c)[0] for c in pool + [c for c in chosen if c]]
            if all(
                _hue_gap(hue_and_saturation(candidate)[0], t) >= _MIN_HUE_GAP
                for t in taken
            ):
                pool.append(candidate)
    derived = iter(c for c in pool if c not in chosen)
    return tuple(c if c else next(derived, primary) for c in chosen)


def theme_from_brand(
    brand: Brand, *, id: str, name: str, type_scale: TypeScale | None = None
) -> Theme:
    background = _color(brand.background) or _color(brand.background_color) or "#ffffff"
    ink = _color(brand.ink) or (DARK_INK if is_light(background) else LIGHT_INK)
    primary = _color(brand.primary_color) or DEFAULT_PRIMARY
    accents = derive_accents(
        primary, _color(brand.accent_color), brand.accents, background
    )
    default_font = office_font_of_stack(brand.font_family) or DEFAULT_FONT
    return Theme(
        id=id,
        name=name,
        palette=Palette(
            ink=ink,
            background=background,
            accents=accents,
            hyperlink=readable_variant(accents[0], background),
            followed_hyperlink=readable_variant(accents[1], background),
        ),
        fonts=Fonts(
            heading=(brand.heading_font or "").strip() or default_font,
            body=(brand.body_font or "").strip() or default_font,
        ),
        logos=Logos(
            light=brand.logo_light_url or brand.logo_wide_url or brand.logo_square_url,
            dark=brand.logo_dark_url,
        ),
        type_scale=type_scale or TypeScale(),
    )

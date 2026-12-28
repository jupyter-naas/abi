"""What may be drawn where: a theme's palette under the contrast rules.

The CSS variables and ``theme1.xml`` both read these roles, so the HTML render and the
PPTX make the same choice. Text needs 4.5:1, large text and graphics 3:1 (``color.py``);
below that a colour falls back to the ink or the background:

- ``ink`` is the palette's ink when it reads on the background, else black or white;
- ``ink_muted`` (captions, footers) is the ink moved toward the background, as far as
  it still reads on the background and on the surface;
- ``surface`` is a subtle tint of the background, for cards;
- ``on_accents[i]`` is the text drawn on accent ``i`` used as a fill: the ink or the
  background, whichever contrasts more (``#22c55e`` takes the ink, ``#171c8f`` the
  background);
- ``accent_text`` is accent 1 when it reads as text on the background, else the ink;
- ``link`` and ``followed_link`` are the palette's hyperlinks when they read, else the ink;
- ``deep`` is accent 1 made readable on the background (same hue, darker or lighter):
  ``theme1.xml``'s second text colour;
- ``graphic_accents[i]`` says whether accent ``i`` reaches 3:1 on the background, so a
  chart may draw it alone; an accent that does not is a fill behind text only.
"""

from __future__ import annotations

from dataclasses import dataclass

from naas_abi.apps.nexus.slides.theme.color import (
    GRAPHIC_CONTRAST,
    TEXT_CONTRAST,
    best_of,
    contrast_ratio,
    is_light,
    mix,
    readable_variant,
)
from naas_abi.apps.nexus.slides.theme.model import Theme

DARK_INK = "#1d1d1f"
LIGHT_INK = "#f5f5f7"
SURFACE_TINT = 0.04


@dataclass(frozen=True)
class ThemeRoles:
    ink: str
    ink_muted: str
    background: str
    surface: str
    accents: tuple[str, ...]
    on_accents: tuple[str, ...]
    accent_text: str
    link: str
    followed_link: str
    deep: str
    graphic_accents: tuple[bool, ...]

    @property
    def light_background(self) -> bool:
        return is_light(self.background)


def readable_ink(ink: str, background: str) -> str:
    """The ink when it reads on the background, else the house dark or light ink, else
    black or white (one of which always reaches 4.5:1)."""
    if contrast_ratio(ink, background) >= TEXT_CONTRAST:
        return ink
    house = best_of((DARK_INK, LIGHT_INK), background)
    if contrast_ratio(house, background) >= TEXT_CONTRAST:
        return house
    return best_of(("#000000", "#ffffff"), background)


def _muted(ink: str, background: str, surface: str) -> str:
    amount = 0.45
    while amount > 0:
        candidate = mix(ink, background, amount)
        worst = min(
            contrast_ratio(candidate, background), contrast_ratio(candidate, surface)
        )
        if worst >= TEXT_CONTRAST:
            return candidate
        amount = round(amount - 0.05, 2)
    return ink


def _readable_or(color: str, background: str, fallback: str) -> str:
    return color if contrast_ratio(color, background) >= TEXT_CONTRAST else fallback


def resolve_roles(theme: Theme) -> ThemeRoles:
    palette = theme.palette
    background = palette.background
    ink = readable_ink(palette.ink, background)
    surface = mix(background, ink, SURFACE_TINT)
    if contrast_ratio(ink, surface) < TEXT_CONTRAST:
        surface = background
    accents = tuple(palette.accents)
    return ThemeRoles(
        ink=ink,
        ink_muted=_muted(ink, background, surface),
        background=background,
        surface=surface,
        accents=accents,
        on_accents=tuple(best_of((ink, background), accent) for accent in accents),
        accent_text=_readable_or(accents[0], background, ink),
        link=_readable_or(palette.hyperlink, background, ink),
        followed_link=_readable_or(palette.followed_hyperlink, background, ink),
        deep=readable_variant(accents[0], background),
        graphic_accents=tuple(
            contrast_ratio(accent, background) >= GRAPHIC_CONTRAST for accent in accents
        ),
    )

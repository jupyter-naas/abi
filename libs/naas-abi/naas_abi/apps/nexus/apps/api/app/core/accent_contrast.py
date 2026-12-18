"""Is an accent color readable? The web app draws the accent as text and icons on light
surfaces and as the background of white labels, so an accent needs WCAG AA contrast
(4.5:1) against white. A pale accent (a tint, a bright yellow) is refused where it is
chosen, with a darker one of the same hue offered instead."""

from __future__ import annotations

import colorsys
import re

MIN_ACCENT_CONTRAST = 4.5
_HEX = re.compile(r"^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


class AccentTooLightError(ValueError):
    """An accent that does not reach MIN_ACCENT_CONTRAST on white."""


def _rgb(color: str) -> tuple[int, int, int] | None:
    match = _HEX.match(color.strip())
    if not match:
        return None
    digits = match.group(1)
    if len(digits) == 3:
        digits = "".join(c * 2 for c in digits)
    return int(digits[0:2], 16), int(digits[2:4], 16), int(digits[4:6], 16)


def _luminance(rgb: tuple[int, int, int]) -> float:
    def channel(value: int) -> float:
        v = value / 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(v) for v in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _on_white(rgb: tuple[int, int, int]) -> float:
    return 1.05 / (_luminance(rgb) + 0.05)


def contrast_on_white(color: str) -> float | None:
    """The WCAG contrast ratio of a #rgb / #rrggbb color on white; None for anything else."""
    rgb = _rgb(color)
    return None if rgb is None else _on_white(rgb)


def readable_accent(color: str) -> str | None:
    """The color itself when readable, else the same hue and saturation made darker (HSL
    lightness lowered) until it reaches MIN_ACCENT_CONTRAST. None for a non-hex color."""
    rgb = _rgb(color)
    if rgb is None:
        return None
    hue, lightness, saturation = colorsys.rgb_to_hls(*(v / 255 for v in rgb))
    while _on_white(rgb) < MIN_ACCENT_CONTRAST and lightness > 0:
        lightness = max(0.0, lightness - 0.005)
        rgb = tuple(round(v * 255) for v in colorsys.hls_to_rgb(hue, lightness, saturation))  # type: ignore[assignment]
    return "#{:02X}{:02X}{:02X}".format(*rgb)


def accent_problem(color: str | None) -> str | None:
    """Why an accent cannot be used, or None when it can (no accent, or not a hex color,
    is not judged here)."""
    if not color:
        return None
    ratio = contrast_on_white(color)
    if ratio is None or ratio >= MIN_ACCENT_CONTRAST:
        return None
    return (
        f"Accent color {color.strip()} is too light to read: {ratio:.2f}:1 on white, "
        f"{MIN_ACCENT_CONTRAST}:1 is needed. Try {readable_accent(color)}."
    )


def check_new_accent(new: str | None, current: str | None = None) -> None:
    """Refuse a new accent that is too light. The accent already stored passes unchanged,
    so a save that only resends it (with other changes) is not refused."""
    if new and current and new.strip().lower() == current.strip().lower():
        return
    problem = accent_problem(new)
    if problem:
        raise AccentTooLightError(problem)

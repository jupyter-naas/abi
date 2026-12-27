"""Colours of a theme: hex parsing, WCAG contrast, mixes and readable variants.

WCAG 2.x thresholds (1.4.3 and 1.4.11): text needs 4.5:1 against what is behind it,
large text (18 pt, or 14 pt bold) and graphics (a chart's bars, an icon) 3:1.
"""

from __future__ import annotations

import colorsys
import re

TEXT_CONTRAST = 4.5
LARGE_TEXT_CONTRAST = 3.0
GRAPHIC_CONTRAST = 3.0

HEX_PATTERN = r"^#[0-9a-f]{6}$"
_HEX = re.compile(r"^#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")

RGB = tuple[float, float, float]


def normalize_hex(value: str) -> str | None:
    """``#rrggbb`` in lower case for a ``#rgb`` / ``#rrggbb`` colour, None for anything else."""
    match = _HEX.match(value.strip()) if isinstance(value, str) else None
    if match is None:
        return None
    digits = match.group(1)
    if len(digits) == 3:
        digits = "".join(c * 2 for c in digits)
    return f"#{digits.lower()}"


def _rgb(color: str) -> RGB:
    hex_value = normalize_hex(color)
    if hex_value is None:
        raise ValueError(f"not a hex colour: {color!r}")
    return tuple(int(hex_value[i : i + 2], 16) / 255 for i in (1, 3, 5))  # type: ignore[return-value]


def _hex(rgb: RGB) -> str:
    return "#" + "".join(f"{round(max(0.0, min(1.0, v)) * 255):02x}" for v in rgb)


def luminance(color: str) -> float:
    """WCAG relative luminance, 0 (black) to 1 (white)."""

    def channel(v: float) -> float:
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(v) for v in _rgb(color))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(a: str, b: str) -> float:
    """The WCAG contrast ratio of two colours, 1 to 21."""
    la, lb = luminance(a), luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def is_light(color: str) -> bool:
    """Lighter than mid grey: black text reads better on it than white."""
    return contrast_ratio(color, "#000000") >= contrast_ratio(color, "#ffffff")


def mix(a: str, b: str, amount: float) -> str:
    """``a`` moved ``amount`` (0 to 1) of the way to ``b``, in sRGB."""
    ra, rb = _rgb(a), _rgb(b)
    return _hex(tuple(x + (y - x) * amount for x, y in zip(ra, rb)))  # type: ignore[arg-type]


def rotate_hue(color: str, degrees: float) -> str:
    hue, lightness, saturation = colorsys.rgb_to_hls(*_rgb(color))
    return _hex(colorsys.hls_to_rgb((hue + degrees / 360) % 1.0, lightness, saturation))


def hue_and_saturation(color: str) -> tuple[float, float]:
    """Hue in degrees and HLS saturation (0 for a grey)."""
    hue, _lightness, saturation = colorsys.rgb_to_hls(*_rgb(color))
    return hue * 360, saturation


def readable_variant(color: str, on: str, minimum: float = TEXT_CONTRAST) -> str:
    """The colour itself when it reaches ``minimum`` on ``on``; else the same hue and
    saturation made darker (on a light ``on``) or lighter (on a dark one) until it does.
    Ends at black or white, one of which always reaches 4.5:1."""
    color = normalize_hex(color) or color
    if contrast_ratio(color, on) >= minimum:
        return color
    hue, lightness, saturation = colorsys.rgb_to_hls(*_rgb(color))
    step = -0.01 if is_light(on) else 0.01
    candidate = color
    while 0.0 < lightness < 1.0:
        lightness = max(0.0, min(1.0, lightness + step))
        candidate = _hex(colorsys.hls_to_rgb(hue, lightness, saturation))
        if contrast_ratio(candidate, on) >= minimum:
            return candidate
    return candidate


def best_of(candidates: tuple[str, ...], on: str) -> str:
    """The candidate with the highest contrast on ``on`` (the first on a tie)."""
    return max(candidates, key=lambda c: contrast_ratio(c, on))

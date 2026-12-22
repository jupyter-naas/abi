"""A deck theme read as the CSS custom properties layouts and elements draw with.

Private stand-in for ``slides.theme`` (#2203), which owns the theme's model, its
derivation from the organization's branding and its contrast fallbacks. Until it
lands, the render reads ``theme.json`` (version 1) here and emits exactly the
variables of the theme contract shared with #2203:

- colours: ``--slide-ink``, ``--slide-ink-muted``, ``--slide-background``,
  ``--slide-surface``, ``--slide-accent-1`` … ``-6``, ``--slide-on-accent-1`` … ``-6``,
  ``--slide-accent-text``, ``--slide-link``;
- fonts: ``--slide-font-heading``, ``--slide-font-body``, full stacks with a
  metric-compatible fallback (Arial, then Liberation Sans and Arimo);
- sizes: ``--slide-size-title``, ``-lead``, ``-body``, ``-body-min``, ``-caption``,
  ``-footer``, ``-floor`` (in pt), ``--slide-line-title``, ``--slide-line-body``.

The built-in themes are ``themes_fixtures/<id>.json``: ``default`` (neutral, light)
and ``contrast`` (dark background, serif headings), the second theme every layout is
measured and checked on.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

THEMES_DIR = Path(__file__).resolve().parent / "themes_fixtures"
BUILTIN_THEMES = ("default", "contrast")

# Metric-compatible fallbacks, so that the HTML and the PPTX wrap alike where the
# office font is not installed.
_FALLBACKS = {
    "arial": ('"Liberation Sans"', "Arimo", "Helvetica", "sans-serif"),
    "helvetica": ('"Liberation Sans"', "Arimo", "Arial", "sans-serif"),
    "times new roman": ('"Liberation Serif"', "Tinos", "Times", "serif"),
    "georgia": ("Gelasio", '"Liberation Serif"', "serif"),
    "calibri": ("Carlito", '"Liberation Sans"', "sans-serif"),
    "cambria": ("Caladea", '"Liberation Serif"', "serif"),
    "courier new": ('"Liberation Mono"', "Cousine", "monospace"),
}


def load_theme(theme: str | Mapping[str, Any]) -> dict[str, Any]:
    """A theme by built-in id, or a theme.json object as it is."""
    if isinstance(theme, Mapping):
        return dict(theme)
    path = THEMES_DIR / f"{theme}.json"
    if not path.is_file():
        raise KeyError(f"unknown slides theme {theme!r}")
    return json.loads(path.read_text(encoding="utf-8"))


def font_stack(family: str) -> str:
    name = family.strip().strip("\"'")
    quoted = f'"{name}"' if " " in name else name
    fallback = _FALLBACKS.get(name.lower(), ("sans-serif",))
    return ", ".join((quoted, *fallback))


def _rgb(hex_colour: str) -> tuple[float, float, float]:
    value = hex_colour.lstrip("#")
    if len(value) == 3:
        value = "".join(c * 2 for c in value)
    return tuple(int(value[i : i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]


def _hex(rgb: tuple[float, float, float]) -> str:
    return "#" + "".join(f"{round(max(0.0, min(1.0, c)) * 255):02x}" for c in rgb)


def luminance(hex_colour: str) -> float:
    def channel(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(c) for c in _rgb(hex_colour))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    """WCAG contrast ratio of two colours."""
    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def mix(a: str, b: str, weight: float) -> str:
    """``weight`` of ``a`` over ``b``."""
    return _hex(
        tuple(x * weight + y * (1 - weight) for x, y in zip(_rgb(a), _rgb(b)))  # type: ignore[arg-type]
    )


def is_dark(theme: Mapping[str, Any]) -> bool:
    return luminance(theme["palette"]["background"]) < 0.2


def css_variables(theme: str | Mapping[str, Any]) -> dict[str, str]:
    """The theme contract's custom properties, by name."""
    data = load_theme(theme)
    palette = data["palette"]
    ink, background = palette["ink"], palette["background"]
    accents = list(palette["accents"])[:6]
    while len(accents) < 6:
        accents.append(accents[-1] if accents else ink)
    scale = data["type_scale"]
    lines = scale.get("line_height_pct", {})
    variables = {
        "--slide-ink": ink,
        "--slide-ink-muted": mix(ink, background, 0.62),
        "--slide-background": background,
        "--slide-surface": mix(ink, background, 0.05),
        "--slide-accent-text": (
            accents[0] if contrast(accents[0], background) >= 4.5 else ink
        ),
        "--slide-link": palette.get("hyperlink") or accents[0],
        "--slide-font-heading": font_stack(data["fonts"]["heading"]),
        "--slide-font-body": font_stack(data["fonts"]["body"]),
        "--slide-size-title": f"{scale['title_pt']}pt",
        "--slide-size-lead": f"{scale['lead_pt']}pt",
        "--slide-size-body": f"{scale['body_pt']}pt",
        "--slide-size-body-min": f"{scale['body_min_pt']}pt",
        "--slide-size-caption": f"{scale['caption_pt']}pt",
        "--slide-size-footer": f"{scale['footer_pt']}pt",
        "--slide-size-floor": f"{scale['floor_pt']}pt",
        "--slide-line-title": f"{lines.get('title', 110) / 100:g}",
        "--slide-line-body": f"{lines.get('body', 130) / 100:g}",
    }
    for index, accent in enumerate(accents, start=1):
        variables[f"--slide-accent-{index}"] = accent
        variables[f"--slide-on-accent-{index}"] = (
            ink if contrast(ink, accent) >= contrast(background, accent) else background
        )
    return variables


def to_css_variables(theme: str | Mapping[str, Any]) -> str:
    """``:root { … }`` with the theme contract's custom properties."""
    body = "".join(f"{name}:{value};" for name, value in css_variables(theme).items())
    return f":root{{{body}}}"


def theme_logo(theme: str | Mapping[str, Any]) -> str | None:
    """The logo for the theme's background: ``dark`` on a dark one, else ``light``."""
    data = load_theme(theme)
    logos = data.get("logos") or {}
    if is_dark(data):
        return logos.get("dark") or logos.get("light")
    return logos.get("light") or logos.get("dark")

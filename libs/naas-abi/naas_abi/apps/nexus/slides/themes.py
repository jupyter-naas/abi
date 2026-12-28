"""The built-in themes every layout is measured and checked on, as ``Theme`` models
(``slides.theme``, #2203).

- ``default``: the built-in neutral theme, ``theme/default.json``;
- ``contrast``: a dark background with serif headings, ``themes_fixtures/contrast.json``,
  so that every layout is proven on a second theme.

``as_theme`` reads what a caller hands the render: a ``Theme``, a built-in id, or a
``theme.json`` dict.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from naas_abi.apps.nexus.slides.theme import Theme, default_theme, load_theme
from naas_abi.apps.nexus.slides.theme.color import is_light

FIXTURES_DIR = Path(__file__).resolve().parent / "themes_fixtures"
BUILTIN_THEMES = ("default", "contrast")

ThemeInput = Theme | str | Mapping[str, Any]


def builtin_theme(theme_id: str) -> Theme:
    if theme_id == "default":
        return default_theme()
    path = FIXTURES_DIR / f"{theme_id}.json"
    if theme_id not in BUILTIN_THEMES or not path.is_file():
        raise KeyError(f"unknown built-in slides theme {theme_id!r}")
    return load_theme(path)


def as_theme(theme: ThemeInput) -> Theme:
    if isinstance(theme, Theme):
        return theme
    if isinstance(theme, str):
        return builtin_theme(theme)
    return load_theme(dict(theme))


def is_dark(theme: Theme) -> bool:
    return not is_light(theme.palette.background)


def theme_logo(theme: Theme) -> str | None:
    """The logo for the theme's background: ``dark`` on a dark one, else ``light``."""
    logos = theme.logos
    if is_dark(theme):
        return logos.dark or logos.light
    return logos.light or logos.dark

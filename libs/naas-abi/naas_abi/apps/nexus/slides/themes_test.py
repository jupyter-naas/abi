"""The built-in themes are valid themes, and their capacities are measured for them."""

from __future__ import annotations

import json

import pytest
from naas_abi.apps.nexus.slides.spec import LAYOUTS_DIR
from naas_abi.apps.nexus.slides.theme import (
    Theme,
    capacities_stale,
    css_variables,
)
from naas_abi.apps.nexus.slides.themes import BUILTIN_THEMES, as_theme, is_dark


@pytest.mark.parametrize("theme_id", BUILTIN_THEMES)
def test_the_builtin_themes_are_themes(theme_id: str) -> None:
    theme = as_theme(theme_id)
    assert isinstance(theme, Theme)
    assert theme.id == theme_id
    assert as_theme(theme.to_json()) == theme


def test_the_second_theme_is_dark_with_serif_headings() -> None:
    theme = as_theme("contrast")
    assert is_dark(theme)
    assert "serif" in css_variables(theme)["--slide-font-heading"]
    assert not is_dark(as_theme("default"))


def test_an_unknown_theme_id() -> None:
    with pytest.raises(KeyError):
        as_theme("nope")


@pytest.mark.parametrize("theme_id", BUILTIN_THEMES)
def test_capacities_are_measured_for_the_theme_as_it_is(theme_id: str) -> None:
    """Each capacities file records the measurement fingerprint of its theme: a
    change of fonts or type scale makes it stale (re-measure)."""
    theme = as_theme(theme_id)
    files = sorted(LAYOUTS_DIR.glob(f"*/capacities/{theme_id}.json"))
    assert files
    for path in files:
        assert not capacities_stale(theme, json.loads(path.read_text())), path

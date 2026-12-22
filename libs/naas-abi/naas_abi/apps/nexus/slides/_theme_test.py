"""The private theme adapter emits exactly the theme contract's custom properties."""

from __future__ import annotations

import pytest
from naas_abi.apps.nexus.slides._theme import (
    BUILTIN_THEMES,
    contrast,
    css_variables,
    font_stack,
    load_theme,
    to_css_variables,
)

CONTRACT = {
    "--slide-ink",
    "--slide-ink-muted",
    "--slide-background",
    "--slide-surface",
    *(f"--slide-accent-{i}" for i in range(1, 7)),
    *(f"--slide-on-accent-{i}" for i in range(1, 7)),
    "--slide-accent-text",
    "--slide-link",
    "--slide-font-heading",
    "--slide-font-body",
    *(
        f"--slide-size-{n}"
        for n in ("title", "lead", "body", "body-min", "caption", "footer", "floor")
    ),
    "--slide-line-title",
    "--slide-line-body",
}


@pytest.mark.parametrize("theme", BUILTIN_THEMES)
def test_the_contract_variables_and_nothing_else(theme: str) -> None:
    assert set(css_variables(theme)) == CONTRACT
    assert to_css_variables(theme).startswith(":root{--slide-ink:")


@pytest.mark.parametrize("theme", BUILTIN_THEMES)
def test_text_roles_pass_contrast(theme: str) -> None:
    v = css_variables(theme)
    assert contrast(v["--slide-ink"], v["--slide-background"]) >= 7
    assert contrast(v["--slide-ink-muted"], v["--slide-background"]) >= 4.5
    assert contrast(v["--slide-accent-text"], v["--slide-background"]) >= 4.5
    for i in range(1, 7):
        assert contrast(v[f"--slide-on-accent-{i}"], v[f"--slide-accent-{i}"]) >= 3


def test_the_second_theme_is_dark_with_serif_headings() -> None:
    data = load_theme("contrast")
    assert data["id"] == "contrast"
    v = css_variables(data)
    assert contrast(v["--slide-background"], "#000000") < 2
    assert (
        v["--slide-font-heading"].endswith("serif")
        and "Liberation Serif" in v["--slide-font-heading"]
    )


def test_fonts_fall_back_on_metric_compatible_ones() -> None:
    assert (
        font_stack("Arial") == 'Arial, "Liberation Sans", Arimo, Helvetica, sans-serif'
    )
    assert font_stack("Inter") == "Inter, sans-serif"


def test_an_unknown_theme_id() -> None:
    with pytest.raises(KeyError):
        load_theme("nope")

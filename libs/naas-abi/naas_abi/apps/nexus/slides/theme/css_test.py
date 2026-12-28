from __future__ import annotations

import re

from naas_abi.apps.nexus.slides.theme import css_variables, to_css_variables

# The custom properties of the theme contract (#2203, #2204), and nothing else.
CONTRACT = (
    ["--slide-ink", "--slide-ink-muted", "--slide-background", "--slide-surface"]
    + [f"--slide-accent-{i}" for i in range(1, 7)]
    + [f"--slide-on-accent-{i}" for i in range(1, 7)]
    + [
        "--slide-accent-text",
        "--slide-link",
        "--slide-font-heading",
        "--slide-font-body",
    ]
    + [
        "--slide-size-title",
        "--slide-size-lead",
        "--slide-size-body",
        "--slide-size-body-min",
        "--slide-size-caption",
        "--slide-size-footer",
        "--slide-size-floor",
        "--slide-line-title",
        "--slide-line-body",
    ]
)


def _parse(css: str) -> dict[str, str]:
    return dict(re.findall(r"^\s+(--slide-[a-z0-9-]+): (.+);$", css, re.MULTILINE))


def test_the_light_brand_css(light_theme) -> None:
    css = to_css_variables(light_theme)
    assert css.startswith(":root {\n") and css.endswith("}\n")
    variables = _parse(css)
    assert list(variables) == CONTRACT
    assert variables["--slide-ink"] == "#1d1d1f"
    assert variables["--slide-background"] == "#ffffff"
    assert variables["--slide-accent-1"] == "#171c8f"
    assert variables["--slide-on-accent-1"] == "#ffffff"
    assert variables["--slide-accent-text"] == "#171c8f"
    assert (
        variables["--slide-font-heading"]
        == 'Arial, "Liberation Sans", Arimo, sans-serif'
    )
    assert variables["--slide-size-title"] == "28pt"
    assert variables["--slide-size-body-min"] == "14pt"
    assert variables["--slide-line-title"] == "1.1"
    assert variables["--slide-line-body"] == "1.3"


def test_the_dark_brand_css(dark_theme) -> None:
    variables = _parse(to_css_variables(dark_theme, selector=".deck"))
    assert list(variables) == CONTRACT
    assert variables["--slide-background"] == "#0b1020"
    assert variables["--slide-ink"] == "#f5f5f7"
    assert variables["--slide-accent-1"] == "#22c55e"
    # Green reads on the dark background: it is text there.
    assert variables["--slide-accent-text"] == "#22c55e"
    assert variables["--slide-on-accent-1"] == "#0b1020"
    assert variables["--slide-font-heading"].startswith(
        'Georgia, Gelasio, "Times New Roman"'
    )
    assert variables["--slide-font-body"].startswith("Calibri, Carlito, Arial")


def test_the_css_is_the_variables_in_order(light_theme) -> None:
    assert _parse(to_css_variables(light_theme)) == css_variables(light_theme)

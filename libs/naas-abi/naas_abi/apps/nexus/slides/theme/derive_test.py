from __future__ import annotations

from naas_abi.apps.nexus.slides.theme import (
    Brand,
    contrast_ratio,
    resolve_roles,
    theme_from_brand,
)
from naas_abi.apps.nexus.slides.theme.color import hue_and_saturation


def _readable(theme) -> None:
    roles = resolve_roles(theme)
    for text in (roles.ink, roles.ink_muted, roles.accent_text, roles.link, roles.deep):
        assert contrast_ratio(text, roles.background) >= 4.5
    for accent, on in zip(roles.accents, roles.on_accents):
        assert contrast_ratio(on, accent) >= 3.0


def test_an_organization_with_only_todays_fields_gets_a_readable_theme() -> None:
    for brand in (
        Brand(),
        Brand(primary_color="#22c55e"),
        Brand(
            primary_color="#22c55e", accent_color="#1fa574", background_color="#f0f4f8"
        ),
        Brand(primary_color="#ffd400", background_color="#0b1020", font_family="Inter"),
        Brand(primary_color="#808080"),
    ):
        theme = theme_from_brand(brand, id="org-1", name="Org")
        assert len(set(theme.palette.accents)) == 6
        assert theme.fonts.heading == theme.fonts.body
        _readable(theme)


def test_todays_fields_seed_the_palette() -> None:
    theme = theme_from_brand(
        Brand(
            primary_color="#171C8F", accent_color="#0072ce", background_color="#f0f4f8"
        ),
        id="acme",
        name="Acme",
    )
    assert theme.palette.accents[:2] == ("#171c8f", "#0072ce")
    assert theme.palette.background == "#f0f4f8"
    assert theme.palette.ink == "#1d1d1f"
    assert theme.palette.hyperlink == "#171c8f"
    assert contrast_ratio(theme.palette.followed_hyperlink, "#f0f4f8") >= 4.5


def test_derived_accents_turn_the_primary_hue() -> None:
    theme = theme_from_brand(Brand(primary_color="#171c8f"), id="a", name="A")
    hues = [hue_and_saturation(c)[0] for c in theme.palette.accents]
    for i, a in enumerate(hues):
        for b in hues[i + 1 :]:
            gap = abs(a - b) % 360
            assert min(gap, 360 - gap) >= 25


def test_the_brands_own_fields_win() -> None:
    theme = theme_from_brand(
        Brand(
            primary_color="#22c55e",
            ink="#222222",
            background="#fafafa",
            accents=[None, "#ff375f", None, None, None, "#000080"],
            heading_font="Georgia",
            body_font="Calibri",
            logo_light_url="light.svg",
            logo_dark_url="dark.svg",
            logo_wide_url="wide.svg",
        ),
        id="b",
        name="B",
    )
    assert theme.palette.ink == "#222222"
    assert theme.palette.background == "#fafafa"
    assert theme.palette.accents[0] == "#22c55e"
    assert theme.palette.accents[1] == "#ff375f"
    assert theme.palette.accents[5] == "#000080"
    assert (theme.fonts.heading, theme.fonts.body) == ("Georgia", "Calibri")
    assert (theme.logos.light, theme.logos.dark) == ("light.svg", "dark.svg")


def test_fonts_come_from_the_office_font_of_the_brand_family(light_theme) -> None:
    assert light_theme.fonts.heading == "Arial"
    assert theme_from_brand(
        Brand(font_family="'Times New Roman', serif"), id="a", name="A"
    ).fonts.body == ("Times New Roman")
    # A web font only: Arial, which PowerPoint has.
    assert (
        theme_from_brand(Brand(font_family="halyard-text"), id="a", name="A").fonts.body
        == "Arial"
    )


def test_logos_fall_back_to_the_wide_then_the_square_logo(
    light_theme, dark_theme
) -> None:
    assert light_theme.logos.light.endswith("rectangle?v=1")
    square = theme_from_brand(Brand(logo_square_url="sq.png"), id="a", name="A")
    assert (square.logos.light, square.logos.dark) == ("sq.png", None)
    assert dark_theme.logos.dark.endswith("dark?v=1")


def test_a_dark_background_gets_a_light_ink(dark_theme) -> None:
    assert dark_theme.palette.ink == "#f5f5f7"
    _readable(dark_theme)

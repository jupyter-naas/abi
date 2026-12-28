from __future__ import annotations

from naas_abi.apps.nexus.slides.theme import (
    contrast_ratio,
    default_theme,
    resolve_roles,
)
from naas_abi.apps.nexus.slides.theme.model import Theme


def _theme(**palette) -> Theme:
    data = default_theme().to_json()
    data["palette"].update(palette)
    return Theme.model_validate(data)


def test_text_on_an_accent_is_the_ink_or_the_background_that_reads() -> None:
    roles = resolve_roles(
        _theme(
            accents=["#22c55e", "#171c8f", "#ffffff", "#000000", "#ff9f0a", "#0071e3"]
        )
    )
    assert roles.on_accents[0] == roles.ink  # 2.28:1 on white: a fill behind ink only
    assert roles.on_accents[1] == roles.background
    assert roles.on_accents[2] == roles.ink
    assert roles.on_accents[3] == roles.background
    for accent, on in zip(roles.accents, roles.on_accents):
        assert contrast_ratio(on, accent) >= 4.5


def test_an_accent_too_light_for_text_falls_back_to_the_ink() -> None:
    roles = resolve_roles(_theme(accents=["#22c55e"] * 6))
    assert roles.accent_text == roles.ink
    assert roles.graphic_accents == (False,) * 6
    # It stays the brand's fill.
    assert roles.accents[0] == "#22c55e"
    readable = resolve_roles(_theme(accents=["#171c8f"] * 6))
    assert readable.accent_text == "#171c8f"
    assert readable.graphic_accents == (True,) * 6


def test_large_text_and_graphics_need_three_to_one() -> None:
    roles = resolve_roles(
        _theme(
            accents=["#ff375f", "#30b0c7", "#0071e3", "#ff9f0a", "#34c759", "#5e5ce6"]
        )
    )
    assert roles.graphic_accents == (True, False, True, False, False, True)


def test_links_that_do_not_read_fall_back_to_the_ink() -> None:
    roles = resolve_roles(_theme(hyperlink="#34c759", followed_hyperlink="#0066cc"))
    assert roles.link == roles.ink
    assert roles.followed_link == "#0066cc"


def test_an_ink_that_does_not_read_falls_back_to_dark_or_light_ink() -> None:
    assert resolve_roles(_theme(ink="#dddddd")).ink == "#1d1d1f"
    assert resolve_roles(_theme(ink="#333333", background="#101010")).ink == "#f5f5f7"
    # A mid grey background: black or white, whichever reads.
    mid = resolve_roles(_theme(ink="#777777", background="#767676"))
    assert contrast_ratio(mid.ink, "#767676") >= 4.5


def test_muted_ink_and_surface_still_read() -> None:
    for background in ("#ffffff", "#f0f4f8", "#0b1020", "#171c8f"):
        roles = resolve_roles(_theme(ink="#1d1d1f", background=background))
        assert contrast_ratio(roles.ink, roles.background) >= 4.5
        assert contrast_ratio(roles.ink, roles.surface) >= 4.5
        assert contrast_ratio(roles.ink_muted, roles.background) >= 4.5
        assert contrast_ratio(roles.ink_muted, roles.surface) >= 4.5
        assert contrast_ratio(roles.deep, roles.background) >= 4.5
        assert roles.ink_muted != roles.ink

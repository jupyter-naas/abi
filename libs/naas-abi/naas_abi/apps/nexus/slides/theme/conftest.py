"""Two brands the theme tests share: a light one and a dark one with a serif heading."""

from __future__ import annotations

import pytest
from naas_abi.apps.nexus.slides.theme import Brand, Theme, theme_from_brand

LIGHT_BRAND = Brand(
    primary_color="#171c8f",
    accent_color="#0072ce",
    font_family="halyard-text, Arial, sans-serif",
    logo_wide_url="/api/organizations/org-1/logo/rectangle?v=1",
)
DARK_BRAND = Brand(
    primary_color="#22c55e",
    background="#0b1020",
    heading_font="Georgia",
    body_font="Calibri",
    logo_light_url="/api/organizations/org-2/logo/light?v=1",
    logo_dark_url="/api/organizations/org-2/logo/dark?v=1",
)


@pytest.fixture
def light_theme() -> Theme:
    return theme_from_brand(LIGHT_BRAND, id="acme", name="Acme")


@pytest.fixture
def dark_theme() -> Theme:
    return theme_from_brand(DARK_BRAND, id="nocturne", name="Nocturne")

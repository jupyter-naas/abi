"""Branding values reach a CSS property or a <link>: only well-formed ones are stored (#904, G8)."""

from __future__ import annotations

import pytest
from naas_abi.apps.nexus.apps.api.app.core.branding_values import (
    css_color,
    css_length,
    font_family,
    font_stylesheet_url,
    image_url,
)
from naas_abi.apps.nexus.apps.api.app.services.organizations.adapters.primary.organizations__primary_adapter__FastAPI import (  # noqa: E501
    OrganizationCreate,
    OrganizationUpdate,
)
from naas_abi.apps.nexus.apps.api.app.services.workspaces.adapters.primary.workspaces__primary_adapter__FastAPI import (  # noqa: E501
    WorkspaceCreate,
    WorkspaceUpdate,
)
from pydantic import ValidationError


@pytest.mark.parametrize(
    "url",
    [
        "https://fonts.googleapis.com/css2?family=Inter:wght@400;700&display=swap",
        "https://use.typekit.net/abc1def.css",
    ],
)
def test_a_font_stylesheet_from_google_fonts_or_typekit_is_accepted(url: str) -> None:
    assert font_stylesheet_url(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "https://attacker.test/font.css",
        "http://fonts.googleapis.com/css2?family=Inter",
        "https://fonts.googleapis.com.attacker.test/css",
        "https://user@fonts.googleapis.com/css",
        "https://fonts.googleapis.com:8443/css",
        "//fonts.googleapis.com/css",
        "javascript:alert(1)",
        "data:text/css,body{}",
        "/uploads/font.css",
    ],
)
def test_any_other_font_stylesheet_is_refused(url: str) -> None:
    with pytest.raises(ValueError):
        font_stylesheet_url(url)


@pytest.mark.parametrize(
    "value",
    [
        "#22c55e",
        "#FFF",
        "#11223344",
        "rgb(10, 20, 30)",
        "rgba(0,0,0,0.5)",
        "hsl(120 50% 40% / 0.5)",
        "transparent",
        "white",
    ],
)
def test_a_css_color_is_accepted(value: str) -> None:
    assert css_color(value) == value


@pytest.mark.parametrize(
    "value",
    [
        "red; background: url(https://attacker.test/x)",
        "url(https://attacker.test/x)",
        "#fff !important",
        "expression(alert(1))",
        "var(--x)",
        "#12345",
        "red}body{display:none",
    ],
)
def test_anything_else_is_not_a_color(value: str) -> None:
    with pytest.raises(ValueError):
        css_color(value)


@pytest.mark.parametrize(
    "value", ["440px", "12", "0", "1.5rem", "2.5rem 3rem 3rem", "10% 2em", "100vw"]
)
def test_a_css_length_is_accepted(value: str) -> None:
    assert css_length(value) == value


@pytest.mark.parametrize(
    "value",
    ["calc(100% - url(x))", "1px; color: red", "1px 2px 3px 4px 5px", "url(x)", "auto!important"],
)
def test_anything_else_is_not_a_length(value: str) -> None:
    with pytest.raises(ValueError):
        css_length(value)


@pytest.mark.parametrize(
    "value", ["Inter", "'Open Sans', sans-serif", '"IBM Plex Sans", Arial, sans-serif']
)
def test_a_font_family_is_accepted(value: str) -> None:
    assert font_family(value) == value


@pytest.mark.parametrize("value", ["Inter; background: url(x)", "x}body{", "a\\62 c", "url(x)"])
def test_anything_else_is_not_a_font_family(value: str) -> None:
    with pytest.raises(ValueError):
        font_family(value)


@pytest.mark.parametrize(
    "value",
    [
        "https://raw.githubusercontent.com/org/repo/main/logo.png",
        "http://localhost:9879/uploads/org-logos/a.png",
        "/uploads/org-logos/a.png",
        "/api/workspaces/w/background-image?v=a.png&x=10",
        "src/external/mod/assets/public/logo.png",
    ],
)
def test_an_image_url_is_accepted(value: str) -> None:
    assert image_url(value) == value


@pytest.mark.parametrize(
    "value",
    [
        "javascript:alert(1)",
        "data:image/svg+xml;base64,PHN2Zz4=",
        "vbscript:x",
        "file:///etc/passwd",
        "//attacker.test/x.png",
        "https://x.test/a.png) , url(https://attacker.test/track",
        'https://x.test/a.png"',
        "https://x.test/a b.png",
        "https://x.test/a\\.png",
        "../../etc/passwd",
    ],
)
def test_anything_else_is_not_an_image_url(value: str) -> None:
    with pytest.raises(ValueError):
        image_url(value)


def test_an_empty_value_clears_the_field() -> None:
    for check in (css_color, css_length, font_family, font_stylesheet_url, image_url):
        assert check(None) is None
        assert check("") == ""


def test_an_organization_refuses_a_foreign_stylesheet_and_bad_css() -> None:
    with pytest.raises(ValidationError, match="font_url"):
        OrganizationUpdate(font_url="https://attacker.test/x.css")
    with pytest.raises(ValidationError, match="login_card_color"):
        OrganizationUpdate(login_card_color="red; background: url(https://attacker.test)")
    with pytest.raises(ValidationError, match="login_card_padding"):
        OrganizationUpdate(login_card_padding="1px;}")
    with pytest.raises(ValidationError, match="login_bg_image_url"):
        OrganizationUpdate(login_bg_image_url="javascript:alert(1)")
    with pytest.raises(ValidationError, match="logo_url"):
        OrganizationCreate(name="A", slug="aa", logo_url="data:text/html,<script>1</script>")


def test_an_organization_keeps_valid_branding() -> None:
    update = OrganizationUpdate(
        primary_color="#22c55e",
        font_url="https://fonts.googleapis.com/css2?family=Inter",
        font_family="Inter, sans-serif",
        login_border_radius="12",
        login_card_max_width="440px",
        secondary_logo_url="https://cdn.example.com/logo.png",
    )
    assert update.font_url == "https://fonts.googleapis.com/css2?family=Inter"


def test_a_workspace_refuses_bad_theme_values() -> None:
    with pytest.raises(ValidationError, match="background_image_url"):
        WorkspaceUpdate(background_image_url="javascript:alert(1)")
    with pytest.raises(ValidationError, match="sidebar_color"):
        WorkspaceUpdate(sidebar_color="url(https://attacker.test)")
    with pytest.raises(ValidationError, match="font_family"):
        WorkspaceCreate(name="W", slug="ww", font_family="x;}")
    assert WorkspaceUpdate(primary_color="#fff").primary_color == "#fff"

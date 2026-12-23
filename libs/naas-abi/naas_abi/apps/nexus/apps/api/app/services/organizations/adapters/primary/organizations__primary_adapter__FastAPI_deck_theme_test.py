"""The deck theme of an organization's branding (#2203): ink, background, accents 1-6,
heading and body fonts, stored as set, null when derived; and the theme derived from
them (``GET /{org_id}/slides-theme``)."""

from __future__ import annotations

import pytest
from naas_abi.apps.nexus.apps.api.app.services.organizations.adapters.primary.organizations__primary_adapter__FastAPI import (  # noqa: E501
    Organization,
    OrganizationUpdate,
)
from naas_abi.apps.nexus.apps.api.app.services.organizations.adapters.primary.organizations__primary_adapter__FastAPI_logo_test import (  # noqa: E501
    _client,
)
from naas_abi.apps.nexus.apps.api.app.services.organizations.port import OrganizationRecord
from naas_abi.apps.nexus.slides.theme import load_theme
from pydantic import ValidationError


@pytest.fixture(autouse=True)
def _team(team):
    return team


def test_an_organization_derives_its_deck_theme_until_set() -> None:
    org = Organization(id="o", name="O", slug="o", owner_id="u")
    assert (org.palette_ink, org.palette_accents, org.heading_font, org.logo_dark_url) == (
        None,
        None,
        None,
        None,
    )


def test_deck_colours_are_normalized_and_blank_clears() -> None:
    update = OrganizationUpdate(palette_ink="#ABC", palette_background=" ")
    assert update.model_dump(exclude_unset=True) == {
        "palette_ink": "#aabbcc",
        "palette_background": None,
    }


def test_accents_are_six_colours_or_derived() -> None:
    update = OrganizationUpdate(palette_accents=["#171C8F", None, ""])
    assert update.palette_accents == ["#171c8f", None, None, None, None, None]
    assert OrganizationUpdate(palette_accents=[None, ""]).palette_accents is None
    with pytest.raises(ValidationError, match="palette_accents"):
        OrganizationUpdate(palette_accents=["#000000"] * 7)
    with pytest.raises(ValidationError, match="palette_accents"):
        OrganizationUpdate(palette_accents=["navy"])


def test_deck_fonts_are_office_fonts() -> None:
    update = OrganizationUpdate(heading_font="georgia", body_font="")
    assert (update.heading_font, update.body_font) == ("Georgia", None)
    with pytest.raises(ValidationError, match="office font"):
        OrganizationUpdate(body_font="halyard-text")


def test_the_patch_stores_the_deck_fields() -> None:
    client, service, _ = _client()
    resp = client.patch(
        "/api/organizations/org-1",
        json={
            "palette_ink": "#222222",
            "palette_accents": ["#171c8f", None, None, None, None, "#ff375f"],
            "heading_font": "Georgia",
            "logo_dark_url": "https://cdn.example.com/dark.svg",
        },
    )
    assert resp.status_code == 200, resp.text
    updates = service.update_organization.await_args.kwargs["updates"]
    assert updates.palette_accents == ["#171c8f", None, None, None, None, "#ff375f"]
    assert updates.set_fields >= {"palette_ink", "palette_accents", "heading_font", "logo_dark_url"}
    body = resp.json()
    assert body["palette_ink"] == "#222222"
    assert body["heading_font"] == "Georgia"
    assert body["logo_dark_url"] == "https://cdn.example.com/dark.svg"


def test_a_bad_deck_field_is_refused() -> None:
    client, service, _ = _client()
    assert client.patch("/api/organizations/org-1", json={"body_font": "Comic"}).status_code == 422
    service.update_organization.assert_not_awaited()


def test_the_organization_theme_is_derived_from_its_branding() -> None:
    org = OrganizationRecord(
        id="org-1",
        name="Acme",
        slug="acme",
        owner_id="owner",
        primary_color="#171c8f",
        font_family="halyard-text, Arial, sans-serif",
        logo_rectangle_url="/api/organizations/org-1/logo/rectangle?v=1",
        palette_accents=[None, "#ff375f"],
        body_font="Calibri",
    )
    client, _, _ = _client(user="member", org=org)

    resp = client.get("/api/organizations/org-1/slides-theme")

    assert resp.status_code == 200, resp.text
    assert resp.headers["etag"].startswith('"')
    theme = load_theme(resp.json())
    assert theme.id == "org-1" and theme.name == "Acme"
    assert theme.palette.accents[:2] == ("#171c8f", "#ff375f")
    assert (theme.fonts.heading, theme.fonts.body) == ("Arial", "Calibri")
    assert theme.logos.light == "/api/organizations/org-1/logo/rectangle?v=1"


def test_only_its_people_read_the_theme() -> None:
    client, _, _ = _client(user="stranger")
    assert client.get("/api/organizations/org-1/slides-theme").status_code == 403

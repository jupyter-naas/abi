"""A workspace's deck theme (#2203): its organization's branding, with the workspace's
overrides, derived on every read and served by ``GET /slides/theme``."""

from __future__ import annotations

import asyncio
from datetime import datetime

import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from naas_abi.apps.nexus.apps.api.app.models import (
    OrganizationModel,
    UserModel,
    WorkspaceModel,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.avatar_store_test import MemoryStorage
from naas_abi.apps.nexus.apps.api.app.services.organizations.port import OrganizationRecord
from naas_abi.apps.nexus.apps.api.app.services.slides.adapters.primary import (
    slides__primary_adapter__FastAPI as slides_api,
)
from naas_abi.apps.nexus.apps.api.app.services.slides.theme import (
    org_logo_picture,
    organization_theme,
    theme_logo_pictures,
    workspace_theme,
)
from naas_abi.apps.nexus.apps.api.app.services.workspaces.port import WorkspaceRecord
from naas_abi.apps.nexus.slides.theme import (
    Theme,
    contrast_ratio,
    load_theme,
    resolve_roles,
    theme_fingerprint,
)

NOW = datetime(2026, 1, 1)
ACME = OrganizationRecord(
    id="org-1",
    name="Acme",
    slug="acme",
    owner_id="owner",
    primary_color="#171c8f",
    accent_color="#0072ce",
    logo_rectangle_url="/api/organizations/org-1/logo/rectangle?v=1",
)


def _workspace(**fields) -> WorkspaceRecord:
    return WorkspaceRecord(
        **{
            "id": "ws-1",
            "name": "Sales",
            "slug": "sales",
            "owner_id": "owner",
            "organization_id": "org-1",
            **fields,
        }
    )


def test_a_workspace_without_overrides_has_its_organizations_theme() -> None:
    # Every workspace row has a primary colour: the platform's green is none.
    theme = workspace_theme(ACME, _workspace(primary_color="#22c55e"))
    assert theme == organization_theme(ACME)
    assert theme.id == "org-1"
    assert theme.palette.accents[:2] == ("#171c8f", "#0072ce")


def test_the_workspace_overrides_get_a_theme_of_their_own() -> None:
    theme = workspace_theme(
        ACME,
        _workspace(primary_color="#b00020", font_family="Georgia, serif", logo_url="/ws.png"),
    )
    assert theme.id == "org-1.ws-1"
    assert theme.name == "Acme"
    assert theme.palette.accents[0] == "#b00020"
    assert theme.fonts.heading == "Georgia"
    assert theme.logos.light == "/api/organizations/org-1/logo/rectangle?v=1"


def test_the_organizations_deck_fields_win_over_the_workspace_colours() -> None:
    org = OrganizationRecord(
        **{**ACME.__dict__, "palette_accents": ["#000080"], "heading_font": "Cambria"}
    )
    theme = workspace_theme(org, _workspace(primary_color="#b00020", font_family="Verdana"))
    assert theme.palette.accents[0] == "#000080"
    assert (theme.fonts.heading, theme.fonts.body) == ("Cambria", "Verdana")


def test_a_workspace_without_organization_is_its_own_brand() -> None:
    theme = workspace_theme(None, _workspace(organization_id=None, primary_color="#22c55e"))
    assert theme.id == "ws-1" and theme.name == "Sales"
    roles = resolve_roles(theme)
    # The platform's green stays the brand's fill, the text falls back to the ink.
    assert theme.palette.accents[0] == "#22c55e"
    assert roles.accent_text == roles.ink
    assert contrast_ratio(roles.on_accents[0], "#22c55e") >= 4.5


@pytest.fixture
def client(team, nexus_db, engine_iam):
    async def _db():
        async with nexus_db() as session:
            yield session

    app = FastAPI()
    app.include_router(slides_api.router, prefix="/slides")
    app.dependency_overrides[get_db] = _db

    def as_user(user: str) -> TestClient:
        app.dependency_overrides[get_current_user_required] = lambda: User.model_construct(
            id=user, email=f"{user}@example.com", name=user
        )
        return TestClient(app, raise_server_exceptions=False)

    return as_user


@pytest_asyncio.fixture
async def rows(nexus_db):
    async with nexus_db() as session:
        session.add(
            UserModel(id="owner", email="o@example.com", name="O", created_at=NOW, updated_at=NOW)
        )
        session.add(
            OrganizationModel(
                id="org-1",
                name="Acme",
                slug="acme",
                owner_id="owner",
                primary_color="#171c8f",
                heading_font="Georgia",
                created_at=NOW,
                updated_at=NOW,
            )
        )
        session.add(
            WorkspaceModel(
                id="ws-1",
                name="Sales",
                slug="sales",
                owner_id="owner",
                organization_id="org-1",
                created_at=NOW,
                updated_at=NOW,
            )
        )
        await session.commit()


@pytest.mark.asyncio
async def test_the_route_serves_the_workspace_theme(client, rows) -> None:
    resp = client("member").get("/slides/theme", params={"workspace_id": "ws-1"})
    assert resp.status_code == 200, resp.text
    theme = load_theme(resp.json())
    assert theme.id == "org-1"
    assert theme.palette.accents[0] == "#171c8f"
    assert theme.fonts.heading == "Georgia"
    assert resp.headers["etag"] == f'"{theme_fingerprint(theme)}"'


@pytest.mark.asyncio
async def test_the_route_is_the_workspaces_people_only(client, rows) -> None:
    assert (
        client("stranger").get("/slides/theme", params={"workspace_id": "ws-1"}).status_code == 403
    )


# -- the theme's logos in every render (the branded end-to-end run, #2201) ----------------

LIGHT_SVG = b'<svg xmlns="http://www.w3.org/2000/svg" width="96" height="24"><rect width="96" height="24" fill="#1e3a8a"/></svg>'
DARK_PNG = b"\x89PNG\r\n\x1a\n-dark-"


def _branded(storage) -> tuple[Theme, str, str]:
    from naas_abi.apps.nexus.apps.api.app.services.organizations.logo_store import (
        logo_url,
        save_logo,
    )

    light = save_logo(storage, "org-1", "light", LIGHT_SVG, ".svg", NOW)
    dark = save_logo(storage, "org-1", "dark", DARK_PNG, ".png", NOW)
    light_url = logo_url("org-1", "light", light.digest)
    dark_url = logo_url("org-1", "dark", dark.digest)
    org = ACME.__class__(
        **{**ACME.__dict__, "logo_light_url": light_url, "logo_dark_url": dark_url}
    )
    return organization_theme(org), light_url, dark_url


def test_the_themes_logos_are_pictures_read_from_the_organizations_files() -> None:
    storage = MemoryStorage()
    theme, light_url, dark_url = _branded(storage)

    pictures = theme_logo_pictures(storage, theme)

    assert set(pictures) == {light_url, dark_url}
    assert pictures[light_url].startswith("data:image/svg+xml;base64,")
    assert pictures[dark_url].startswith("data:image/png;base64,")
    assert org_logo_picture(storage, "https://example.org/logo.png") is None
    assert org_logo_picture(storage, "/api/organizations/org-2/logo/light") is None
    assert theme_logo_pictures(MemoryStorage(), theme) == {}


def test_the_storage_is_read_only_for_an_organizations_logo_and_never_fails_a_render() -> None:
    def unavailable():
        raise RuntimeError("Object storage is not initialized")

    theme, _, _ = _branded(MemoryStorage())
    assert theme_logo_pictures(unavailable, theme) == {}
    plain = organization_theme(ACME.__class__(**{**ACME.__dict__, "logo_rectangle_url": None}))
    assert theme_logo_pictures(unavailable, plain) == {}


def test_the_editors_render_shows_the_logo_on_the_cover_the_footer_and_the_closing() -> None:
    """The editor's preview, the check and the gallery render with the workspace's
    picture loader: the theme's logos were URLs only the exports read, so the editor
    showed no logo and no footer at all."""
    from naas_abi.apps.nexus.apps.api.app.services.slides.factory import picture_loader
    from naas_abi.apps.nexus.slides.render import render_deck_html

    storage = MemoryStorage()
    theme, _, _ = _branded(storage)
    picture = "data:image/png;base64,iVBORw0KGgo="
    deck = {
        "version": 1,
        "slides": [
            {"id": "s1", "layout": "cover", "slots": {"title": "Plan"}},
            {"id": "s2", "layout": "one-column", "slots": {"title": "A", "body": "B"}},
            {"id": "s3", "layout": "closing", "slots": {"title": "Thanks"}},
            {
                "id": "s4",
                "layout": "cover-image",
                "slots": {"title": "Plan", "picture": {"src": picture, "alt": "City"}},
            },
        ],
    }

    class Bridge:
        def run(self, coroutine):
            return asyncio.run(coroutine)

    load = picture_loader(
        Bridge(), None, "ws-1", lambda: None, lambda: theme_logo_pictures(storage, theme)
    )
    html = render_deck_html(deck, theme, assets=load([deck]))
    light = theme_logo_pictures(storage, theme)[theme.logos.light]
    dark = theme_logo_pictures(storage, theme)[theme.logos.dark]
    slides = html.split("<section ")[1:]

    assert 'data-chrome="logo" style="left:48px' in slides[0] and light in slides[0]
    assert 'data-chrome="footer-logo"' in slides[1] and light in slides[1]
    assert 'data-slot="logo"' in slides[2] and light in slides[2]
    assert 'data-chrome="logo"' in slides[3] and dark in slides[3]
    assert light not in slides[3]

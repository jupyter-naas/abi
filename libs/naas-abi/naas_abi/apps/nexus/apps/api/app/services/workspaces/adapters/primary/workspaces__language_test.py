"""The language of a workspace and of its organization (#2186, D4 of #2138): Not set, English
or French for the workspace; English or French, never empty, for the organization. The
public routes the web server reads for a page's first paint answer a language code and
nothing else.

The real routers, services and a SQLite database, with a real IAM (``team``: ``admin`` and
``member`` of ``ws-1`` in ``org-1``).
"""

from __future__ import annotations

from datetime import datetime

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from naas_abi.apps.nexus.apps.api.app.models import OrganizationModel, UserModel, WorkspaceModel
from naas_abi.apps.nexus.apps.api.app.services.iam.membership_routes_test import (  # noqa: F401
    api,
)
from naas_abi.apps.nexus.apps.api.app.services.organizations.adapters.primary import (
    organizations__primary_adapter__FastAPI as organizations_module,
)
from naas_abi.apps.nexus.apps.api.app.services.workspaces.adapters.primary import (
    workspaces__primary_adapter__FastAPI as workspaces_module,
)
from sqlalchemy import select

NOW = datetime(2026, 1, 1)


async def _stored(nexus_db, model, key: str):
    async with nexus_db() as db:
        return (await db.execute(select(model).where(model.id == key))).scalar_one()


# -- the workspace's own field: authorization as the other General fields ---------------


@pytest.mark.asyncio
async def test_a_workspace_has_no_language_until_an_admin_sets_one(api, nexus_db) -> None:  # noqa: F811
    async with api("admin") as http:
        assert (await http.get("/api/workspaces/ws-1")).json()["language"] is None

        saved = await http.patch("/api/workspaces/ws-1", json={"language": "fr"})
        assert saved.status_code == 200, saved.text
        assert saved.json()["language"] == "fr"
        assert (await http.get("/api/workspaces/ws-1")).json()["language"] == "fr"
        assert (await _stored(nexus_db, WorkspaceModel, "ws-1")).language == "fr"

        # Another field leaves it alone.
        await http.patch("/api/workspaces/ws-1", json={"description": "d"})
        assert (await http.get("/api/workspaces/ws-1")).json()["language"] == "fr"


@pytest.mark.asyncio
@pytest.mark.parametrize("clear", ["", None])
async def test_not_set_clears_it(api, nexus_db, clear) -> None:  # noqa: F811
    async with api("admin") as http:
        await http.patch("/api/workspaces/ws-1", json={"language": "en"})
        cleared = await http.patch("/api/workspaces/ws-1", json={"language": clear})
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["language"] is None
    assert (await _stored(nexus_db, WorkspaceModel, "ws-1")).language is None


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["es", "FR", "fr-FR", "français"])
async def test_a_language_the_web_app_lacks_is_refused(api, code) -> None:  # noqa: F811
    async with api("admin") as http:
        refused = await http.patch("/api/workspaces/ws-1", json={"language": code})
        assert refused.status_code == 422
        assert "language" in refused.text


@pytest.mark.asyncio
async def test_only_who_updates_the_workspace_sets_its_language(api, nexus_db) -> None:  # noqa: F811
    for user in ("member", "viewer", "stranger"):
        async with api(user) as http:
            sent = await http.patch("/api/workspaces/ws-1", json={"language": "fr"})
            assert sent.status_code == 403, user
    assert (await _stored(nexus_db, WorkspaceModel, "ws-1")).language is None


# -- the organization's: never empty ----------------------------------------------------


@pytest.mark.asyncio
async def test_an_organization_reads_as_english_and_cannot_be_cleared(api, nexus_db) -> None:  # noqa: F811
    async with api("admin") as http:
        # The row holds none (an organization from before #2186): English.
        assert (await _stored(nexus_db, OrganizationModel, "org-1")).default_language is None
        assert (await http.get("/api/organizations/org-1")).json()["default_language"] == "en"

        saved = await http.patch("/api/organizations/org-1", json={"default_language": "fr"})
        assert saved.status_code == 200, saved.text
        assert saved.json()["default_language"] == "fr"

        for refused in (None, "", "es"):
            sent = await http.patch("/api/organizations/org-1", json={"default_language": refused})
            assert sent.status_code == 422, refused
        # Nothing was lost by the refusals; another field leaves it alone.
        await http.patch("/api/organizations/org-1", json={"name": "Renamed"})
        assert (await http.get("/api/organizations/org-1")).json()["default_language"] == "fr"


# -- the public routes: a language code, nothing else -----------------------------------


@pytest_asyncio.fixture
async def public(nexus_db):
    async with nexus_db() as db:
        db.add(UserModel(id="u", email="u@example.com", name="U", created_at=NOW, updated_at=NOW))
        db.add(OrganizationModel(id="org-fr", name="Acme", slug="acme", owner_id="u"))
        db.add(
            OrganizationModel(
                id="org-en", name="Plain", slug="plain", owner_id="u", default_language=None
            )
        )
        await db.flush()
        for ws_id, slug, org, language in (
            ("ws-own", "own", "org-fr", "en"),
            ("ws-inherits", "inherits", "org-fr", None),
            ("ws-plain", "plain-ws", "org-en", None),
        ):
            db.add(
                WorkspaceModel(
                    id=ws_id,
                    name=ws_id,
                    slug=slug,
                    owner_id="u",
                    organization_id=org,
                    language=language,
                    created_at=NOW,
                    updated_at=NOW,
                )
            )
        row = await db.get(OrganizationModel, "org-fr")
        row.default_language = "fr"
        await db.commit()

    app = FastAPI()
    app.include_router(workspaces_module.router, prefix="/api/workspaces")
    app.include_router(organizations_module.public_router, prefix="/api/organizations")

    async def session():
        async with nexus_db() as db:
            yield db

    app.dependency_overrides[get_db] = session
    # No sign-in: these routes answer a server that has no session.
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as http:
        yield http


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("workspace", "language"),
    [
        ("ws-own", "en"),  # its own wins over its organization's French
        ("ws-inherits", "fr"),  # Not set: its organization's
        ("ws-plain", "en"),  # Not set, and the organization has none stored: English
        ("inherits", "fr"),  # a slug opens it like its id
        ("ws-unknown", "en"),  # unknown: English, no existence to tell
    ],
)
async def test_a_workspace_answers_its_effective_language_and_only_that(
    public, workspace, language
) -> None:
    answer = await public.get(f"/api/workspaces/{workspace}/language")
    assert answer.status_code == 200
    assert answer.json() == {"language": language}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "language"),
    [
        ("/api/organizations/org-fr/language", "fr"),
        ("/api/organizations/slug/acme/language", "fr"),
        ("/api/organizations/org-en/language", "en"),
        ("/api/organizations/slug/plain/language", "en"),
        ("/api/organizations/unknown/language", "en"),
        ("/api/organizations/slug/unknown/language", "en"),
    ],
)
async def test_an_organization_answers_its_language_and_only_that(public, path, language) -> None:
    answer = await public.get(path)
    assert answer.status_code == 200
    assert answer.json() == {"language": language}

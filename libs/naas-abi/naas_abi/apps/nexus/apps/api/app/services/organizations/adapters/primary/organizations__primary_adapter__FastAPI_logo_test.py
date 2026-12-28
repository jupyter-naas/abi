"""Organization logos (square, rectangle, and the decks' light and dark): stored in the organization's drive,
served under ``/api`` to ``<img>`` tags without a session (#1970)."""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.avatar_store_test import MemoryStorage
from naas_abi.apps.nexus.apps.api.app.services.organizations.adapters.primary import (
    organizations__primary_adapter__FastAPI as org_api,
)
from naas_abi.apps.nexus.apps.api.app.services.organizations.port import OrganizationRecord

PREFIX = "naas_abi/organization-drive/org-1/.settings/logos"


@pytest.fixture(autouse=True)
def _team(team):
    return team


@pytest.fixture(autouse=True)
def legacy_dir(tmp_path, monkeypatch):
    """Logos from before the drive layout, on the API's local disk."""
    folder = tmp_path / "org-logos"
    folder.mkdir()
    monkeypatch.setattr(org_api, "ORG_LOGO_UPLOAD_DIR", folder)
    return folder


def _service(org: OrganizationRecord) -> AsyncMock:
    """The organization as the table keeps it: an update changes the row."""
    service = AsyncMock()
    state = {"org": org}

    async def get_organization(org_id):
        return state["org"] if org_id == state["org"].id else None

    async def update_organization(org_id, updates):
        fields = {name: getattr(updates, name) for name in updates.set_fields}
        state["org"] = replace(state["org"], **fields)
        return state["org"]

    service.get_organization.side_effect = get_organization
    service.get_organization_by_slug.side_effect = lambda slug: state["org"]
    service.get_organization_role.return_value = "admin"
    service.update_organization.side_effect = update_organization
    return service


def _client(
    *, user: str | None = "admin", storage: MemoryStorage | None = None, org=None
) -> tuple[TestClient, AsyncMock, MemoryStorage]:
    storage = storage if storage is not None else MemoryStorage()
    service = _service(
        org or OrganizationRecord(id="org-1", name="Acme", slug="acme", owner_id="owner")
    )
    app = FastAPI()
    app.include_router(org_api.router, prefix="/api/organizations")
    app.include_router(org_api.public_router, prefix="/api/organizations")
    if user is not None:
        app.dependency_overrides[get_current_user_required] = lambda: User.model_construct(
            id=user, email=f"{user}@example.com", name=user
        )
    app.dependency_overrides[org_api.get_organization_service] = lambda: service
    app.dependency_overrides[org_api._get_object_storage] = lambda: storage
    return TestClient(app, raise_server_exceptions=False), service, storage


def _upload(client: TestClient, kind: str, content: bytes, content_type: str = "image/png"):
    return client.post(
        f"/api/organizations/org-1/upload-logo-{kind}",
        files={"file": ("logo", content, content_type)},
    )


def test_square_upload_is_stored_and_served_without_a_session() -> None:
    storage = MemoryStorage()
    client, service, _ = _client(storage=storage)

    resp = _upload(client, "square", b"png-bytes")

    assert resp.status_code == 200, resp.text
    url = resp.json()["logo_url"]
    assert url.startswith("/api/organizations/org-1/logo/square?v=")
    assert storage.paths() == {f"{PREFIX}/logo-square.png"}
    updates = service.update_organization.await_args.kwargs["updates"]
    assert updates.logo_url == url
    assert updates.set_fields == {"logo_url", "updated_at"}

    # An <img> sends no bearer token: the route needs none.
    anonymous, _, _ = _client(user=None, storage=storage)
    served = anonymous.get(url)
    assert served.status_code == 200
    assert served.headers["content-type"] == "image/png"
    assert served.content == b"png-bytes"


def test_rectangle_upload_is_its_own_logo() -> None:
    storage = MemoryStorage()
    client, service, _ = _client(storage=storage)
    _upload(client, "square", b"square")

    resp = _upload(client, "rectangle", b"<svg/>", "image/svg+xml")

    assert resp.status_code == 200, resp.text
    url = resp.json()["logo_rectangle_url"]
    assert url.startswith("/api/organizations/org-1/logo/rectangle?v=")
    updates = service.update_organization.await_args.kwargs["updates"]
    assert updates.logo_rectangle_url == url
    assert updates.set_fields == {"logo_rectangle_url", "updated_at"}

    served = client.get(url)
    assert served.content == b"<svg/>"
    assert served.headers["content-type"].startswith("image/svg+xml")
    # An uploaded SVG never runs script on the API's origin.
    assert "sandbox" in served.headers["content-security-policy"]
    assert client.get("/api/organizations/org-1/logo/square").content == b"square"


@pytest.mark.parametrize("kind", ["light", "dark"])
def test_the_deck_logos_are_their_own(kind: str) -> None:
    storage = MemoryStorage()
    client, service, _ = _client(storage=storage)

    resp = _upload(client, kind, b"<svg/>", "image/svg+xml")

    assert resp.status_code == 200, resp.text
    field = f"logo_{kind}_url"
    url = resp.json()[field]
    assert url.startswith(f"/api/organizations/org-1/logo/{kind}?v=")
    assert storage.paths() == {f"{PREFIX}/logo-{kind}.svg"}
    updates = service.update_organization.await_args.kwargs["updates"]
    assert getattr(updates, field) == url
    assert updates.set_fields == {field, "updated_at"}
    assert client.get(url).content == b"<svg/>"


def test_an_unknown_logo_kind_cannot_be_uploaded() -> None:
    client, service, _ = _client()
    assert _upload(client, "banner", b"png").status_code == 404
    service.update_organization.assert_not_awaited()


def test_a_new_logo_archives_the_previous_one_and_changes_the_url() -> None:
    storage = MemoryStorage()
    client, _, _ = _client(storage=storage)
    first = _upload(client, "square", b"first", "image/svg+xml").json()["logo_url"]

    second = _upload(client, "square", b"second").json()["logo_url"]

    assert second != first
    paths = storage.paths()
    assert f"{PREFIX}/logo-square.png" in paths
    assert f"{PREFIX}/logo-square.svg" not in paths
    assert [p for p in paths if p.startswith(f"{PREFIX}/archives/")] != []
    assert client.get(second).content == b"second"


def test_the_same_logo_again_changes_nothing() -> None:
    storage = MemoryStorage()
    client, _, _ = _client(storage=storage)
    first = _upload(client, "square", b"same").json()

    again = _upload(client, "square", b"same").json()

    assert again["logo_url"] == first["logo_url"]
    assert again["changed"] is False
    assert storage.paths() == {f"{PREFIX}/logo-square.png"}


def test_invalid_type_and_size_are_refused(monkeypatch) -> None:
    storage = MemoryStorage()
    client, service, _ = _client(storage=storage)

    assert _upload(client, "square", b"%PDF", "application/pdf").status_code == 400
    monkeypatch.setattr(org_api, "MAX_IMAGE_SIZE", 4)
    too_large = _upload(client, "rectangle", b"12345")

    assert too_large.status_code == 400
    assert "too large" in too_large.json()["detail"]
    assert storage.paths() == set()
    service.update_organization.assert_not_awaited()


def test_only_organization_admins_upload() -> None:
    storage = MemoryStorage()
    for user in ("member", "viewer", "stranger"):
        client, service, _ = _client(user=user, storage=storage)
        assert _upload(client, "square", b"png").status_code == 403, user
        service.update_organization.assert_not_awaited()
    assert storage.paths() == set()


def test_unknown_org_kind_or_id_is_not_found() -> None:
    client, _, _ = _client()

    assert client.get("/api/organizations/org-1/logo/square").status_code == 404
    assert client.get("/api/organizations/org-1/logo/banner").status_code == 404
    assert client.get("/api/organizations/org.1/logo/square").status_code == 404
    assert client.get("/api/organizations/..%2E/logo/square").status_code == 404


def test_legacy_upload_is_served_from_the_api_route(legacy_dir) -> None:
    (legacy_dir / "org-org-1-square.png").write_bytes(b"legacy")
    org = OrganizationRecord(
        id="org-1",
        name="Acme",
        slug="acme",
        owner_id="owner",
        logo_url="/uploads/org-logos/org-org-1-square.png",
        logo_rectangle_url="https://cdn.example.com/acme-wide.png",
    )
    client, _, _ = _client(user=None, org=org)

    branding = client.get("/api/organizations/slug/acme/branding").json()

    assert branding["logo_url"] == "/api/organizations/org-1/logo/square"
    assert branding["logo_rectangle_url"] == "https://cdn.example.com/acme-wide.png"
    served = client.get(branding["logo_url"])
    assert served.status_code == 200
    assert served.content == b"legacy"
    assert served.headers["content-type"] == "image/png"
    # No file left on this disk: nothing to serve.
    assert client.get("/api/organizations/org-1/logo/rectangle").status_code == 404


def test_organization_reads_return_the_api_route_for_legacy_logos() -> None:
    org = OrganizationRecord(
        id="org-1",
        name="Acme",
        slug="acme",
        owner_id="owner",
        logo_url="/uploads/org-logos/org-org-1-square.png",
    )
    client, _, _ = _client(user="admin", org=org)

    body = client.get("/api/organizations/org-1").json()

    assert body["logo_url"] == "/api/organizations/org-1/logo/square"


def test_an_upload_over_a_legacy_logo_archives_it_in_the_drive(legacy_dir) -> None:
    legacy = legacy_dir / "org-org-1-square.png"
    legacy.write_bytes(b"legacy")
    org = OrganizationRecord(
        id="org-1",
        name="Acme",
        slug="acme",
        owner_id="owner",
        logo_url="/uploads/org-logos/org-org-1-square.png",
    )
    storage = MemoryStorage()
    client, _, _ = _client(org=org, storage=storage)

    url = _upload(client, "square", b"new").json()["logo_url"]

    assert not legacy.exists()
    archived = [p for p in storage.paths() if p.startswith(f"{PREFIX}/archives/")]
    assert len(archived) == 1 and archived[0].endswith("_org-org-1-square.png")
    assert client.get(url).content == b"new"


def test_an_absolute_logo_url_set_by_patch_is_kept() -> None:
    client, service, _ = _client()

    resp = client.patch(
        "/api/organizations/org-1", json={"logo_url": "https://cdn.example.com/acme.png"}
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["logo_url"] == "https://cdn.example.com/acme.png"

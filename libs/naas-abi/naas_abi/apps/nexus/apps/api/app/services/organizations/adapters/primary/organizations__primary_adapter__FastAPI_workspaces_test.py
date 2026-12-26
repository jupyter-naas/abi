from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import Offer
from naas_abi.apps.nexus.apps.api.app.services.organizations.adapters.primary import (
    organizations__primary_adapter__FastAPI as org_api,
)
from naas_abi.apps.nexus.apps.api.app.services.organizations.port import (
    OrganizationRecord,
    OrganizationWorkspaceRecord,
)
from naas_abi.apps.nexus.apps.api.app.services.organizations.service import (
    OrganizationService,
)
from naas_abi.apps.nexus.apps.api.app.services.workspaces.service import WorkspaceService


@pytest.fixture(autouse=True)
def _team(team):
    return team


def _store() -> dict[str, OrganizationWorkspaceRecord]:
    return {
        ws.id: ws
        for ws in (
            OrganizationWorkspaceRecord(
                id="ws-1", name="AXA", slug="axa", owner_id="u", organization_id="org-1"
            ),
            OrganizationWorkspaceRecord(
                id="ws-2", name="EDF", slug="edf", owner_id="u", organization_id="org-1"
            ),
        )
    }


def _client(*, role: str, store: dict[str, OrganizationWorkspaceRecord]) -> TestClient:
    """``role``: the team member (``owner``, ``admin``, ``member``) who calls."""
    org_adapter = SimpleNamespace(
        db=None,
        get_organization_by_id=AsyncMock(return_value=None),
        list_workspaces_for_org=AsyncMock(side_effect=lambda org_id: list(store.values())),
    )

    async def _update(workspace_id, updates):
        store[workspace_id] = replace(
            store[workspace_id], workspace_group=updates.workspace_group.strip() or None
        )
        return store[workspace_id]

    ws_adapter = SimpleNamespace(update_workspace=AsyncMock(side_effect=_update))

    app = FastAPI()
    app.include_router(org_api.router, prefix="/organizations")
    app.dependency_overrides[get_current_user_required] = lambda: User.model_construct(
        id=role, email="admin@example.com", name="Admin"
    )
    app.dependency_overrides[org_api.get_organization_service] = lambda: OrganizationService(
        adapter=org_adapter
    )
    app.dependency_overrides[org_api.get_workspace_service_for_org_invite] = lambda: (
        WorkspaceService(adapter=ws_adapter)
    )
    return TestClient(app)


def test_bulk_update_sets_the_group_on_every_selected_workspace() -> None:
    store = _store()
    client = _client(role="admin", store=store)

    resp = client.post(
        "/organizations/org-1/workspaces/bulk-update",
        json={"workspace_ids": ["ws-1", "ws-2"], "workspace_group": " Key Accounts "},
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["updated"] == 2
    assert {ws["workspace_group"] for ws in resp.json()["workspaces"]} == {"Key Accounts"}


def test_bulk_update_refuses_members_and_foreign_workspaces() -> None:
    body = {"workspace_ids": ["ws-1"], "workspace_group": "X"}
    assert (
        _client(role="member", store=_store())
        .post("/organizations/org-1/workspaces/bulk-update", json=body)
        .status_code
        == 403
    )

    store = _store()
    resp = _client(role="owner", store=store).post(
        "/organizations/org-1/workspaces/bulk-update",
        json={"workspace_ids": ["ws-1", "ws-other"], "workspace_group": "X"},
    )
    assert resp.status_code == 400
    assert store["ws-1"].workspace_group is None


def test_the_listing_shows_the_deployments_features_for_each_workspace(team) -> None:
    from naas_abi.apps.nexus.apps.api.app.core.config import settings
    from naas_abi.apps.nexus.apps.api.app.core.feature_flags import enabled_feature_catalog

    resp = _client(role="admin", store=_store()).get("/organizations/org-1/workspaces")

    features = {ws["id"]: ws["features"] for ws in resp.json()}
    # No set narrows a workspace's: who uses each is a policy's.
    assert features["ws-1"] == features["ws-2"] == enabled_feature_catalog(settings.feature_flags)
    assert all("feature_overrides" not in ws for ws in resp.json())


def test_the_old_feature_overrides_route_is_gone() -> None:
    resp = _client(role="admin", store=_store()).put(
        "/organizations/org-1/workspaces/ws-1/features", json={"overrides": {}}
    )
    assert resp.status_code in (404, 405)


def test_the_create_forms_feature_choice_is_gone() -> None:
    """No role brings a feature and a new workspace grants none: the create form
    chooses none, so the route that fed it is gone."""
    resp = _client(role="owner", store=_store()).get("/organizations/org-1/workspace-features")
    assert resp.status_code in (404, 405)


def test_the_role_features_routes_are_gone() -> None:
    client = _client(role="owner", store=_store())
    assert client.get("/organizations/org-1/roles/features").status_code in (404, 405)
    assert client.put(
        "/organizations/org-1/roles/features", json={"role_baseline": {}}
    ).status_code in (404, 405)


def test_listing_resolves_module_logo_paths(monkeypatch) -> None:
    monkeypatch.setattr(
        org_api,
        "resolve_stored_asset_url",
        lambda raw: f"https://api.example.com/modules/{raw}" if raw else raw,
    )
    store = _store()
    store["ws-1"] = replace(store["ws-1"], logo_url="src/external/axa/assets/public/axa-logo.png")

    resp = _client(role="admin", store=store).get("/organizations/org-1/workspaces")

    logos = {ws["slug"]: ws["logo_url"] for ws in resp.json()}
    assert (
        logos["axa"]
        == "https://api.example.com/modules/src/external/axa/assets/public/axa-logo.png"
    )
    assert logos["edf"] is None


# -- the features a new workspace starts with (#1936) ----------------------------------------

FEATURES = "/organizations/org-1/new-workspace-features"


def _organization_client(role: str, stored: list[str] | None = None):
    """The client and the organization's record, which an update replaces."""
    saved = SimpleNamespace(row=_organization(stored))

    async def _update(org_id, updates):
        saved.row = replace(saved.row, **{f: getattr(updates, f) for f in updates.set_fields})
        return saved.row

    adapter = SimpleNamespace(
        db=None,
        get_organization_by_id=AsyncMock(side_effect=lambda org_id: saved.row),
        update_organization=AsyncMock(side_effect=_update),
    )
    client = _client(role=role, store=_store())
    client.app.dependency_overrides[org_api.get_organization_service] = lambda: OrganizationService(
        adapter=adapter
    )
    return client, saved


def _organization(stored: list[str] | None) -> OrganizationRecord:
    return OrganizationRecord(
        id="org-1", name="Acme", slug="acme", owner_id="owner", new_workspace_features=stored
    )


def _selected(body: dict) -> set[str]:
    return {f["key"] for f in body["features"] if f["selected"]}


def test_an_admin_chooses_the_features_a_new_workspace_starts_with() -> None:
    client, saved = _organization_client("admin")
    before = client.get(FEATURES).json()
    offered = {f["key"] for f in before["features"]}
    # Nobody chose: every one. Settings is always on, so it is no choice.
    assert before["custom"] is False and _selected(before) == offered >= {"chat", "files"}
    assert "settings" not in offered

    resp = client.put(FEATURES, json={"features": ["files", "chat"]})
    assert resp.status_code == 200, resp.text
    assert resp.json()["custom"] is True and _selected(resp.json()) == {"chat", "files"}
    assert set(saved.row.new_workspace_features) == {"chat", "files"}
    assert client.get(FEATURES).json() == resp.json()

    assert _selected(client.put(FEATURES, json={"features": []}).json()) == set()
    assert saved.row.new_workspace_features == []
    assert client.put(FEATURES, json={"features": None}).json() == before
    assert saved.row.new_workspace_features is None


@pytest.mark.parametrize("feature", ["teleport", "settings"])
def test_a_feature_the_organization_does_not_offer_is_refused(feature) -> None:
    client, saved = _organization_client("owner", ["chat"])
    resp = client.put(FEATURES, json={"features": ["chat", feature]})
    assert resp.status_code == 400 and feature in resp.json()["detail"]
    assert saved.row.new_workspace_features == ["chat"]


def test_only_what_the_organization_offers_is_a_choice(monkeypatch) -> None:
    monkeypatch.setattr(
        org_api.authz.AUTHZ, "offer_of", AsyncMock(return_value=Offer.of(features=["chat"]))
    )
    client, _ = _organization_client("admin")
    assert client.get(FEATURES).json()["features"] == [{"key": "chat", "selected": True}]
    assert client.put(FEATURES, json={"features": ["files"]}).status_code == 400


def test_a_member_neither_reads_nor_chooses_them() -> None:
    client, saved = _organization_client("member")
    assert client.get(FEATURES).status_code == 403
    assert client.put(FEATURES, json={"features": ["chat"]}).status_code == 403
    assert saved.row.new_workspace_features is None


def test_the_listing_shows_what_each_workspace_offers(monkeypatch) -> None:
    async def _offer_of(container):
        # The organization allows chat and files; ws-1 offers a feature refused since.
        if str(container).endswith("ws-1"):
            return Offer.of(features=["chat", "graph"])
        return None if str(container).endswith("ws-2") else Offer.of(features=["chat", "files"])

    monkeypatch.setattr(org_api.authz.AUTHZ, "offer_of", _offer_of)
    resp = _client(role="admin", store=_store()).get("/organizations/org-1/workspaces")
    features = {ws["id"]: ws["features"] for ws in resp.json()}
    # Settings is in no offer and always on.
    assert features == {"ws-1": ["chat", "settings"], "ws-2": ["chat", "files", "settings"]}

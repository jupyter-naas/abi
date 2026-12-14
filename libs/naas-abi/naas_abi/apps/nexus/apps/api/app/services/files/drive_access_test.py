"""Platform Files and Organization Files in a workspace: the double check (#1988).

In workspace W, each is available only when IAM lets the user use it (a platform admin
may) **and** W's offer gives it (``GivenPlatformFiles``, ``GivenOrgFiles``), in ``write``
mode for a write. Outside a workspace, Platform Files stay IAM's decision alone.

The real files router over a real IAM: ``org-1`` with three workspaces whose offers give
both drives ``off``, ``read`` and ``write``; ``member`` is a member of each of them,
``oadmin`` the organization's admin, ``root`` the platform admin.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.services.apps.remote import http_routes
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.files import drive_access, placement
from naas_abi.apps.nexus.apps.api.app.services.files.adapters.primary import (
    files__primary_adapter__FastAPI as files_api,
)
from naas_abi.apps.nexus.apps.api.app.services.files.adapters.primary.files__primary_adapter__dependencies import (  # noqa: E501
    get_files_service,
    may_use_org_files,
    may_use_platform_files,
)
from naas_abi.apps.nexus.apps.api.app.services.files.service import FilesService
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ
from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS
from naas_abi.apps.nexus.apps.api.app.services.iam.names import org_below, org_container
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import Offer, OrgFiles
from naas_abi_core.services.object_storage.adapters.secondary.ObjectStorageSecondaryAdapterFS import (  # noqa: E501
    ObjectStorageSecondaryAdapterFS,
)
from naas_abi_core.services.object_storage.ObjectStorageService import ObjectStorageService

MODES = ("off", "read", "write")


def _offer(mode: str) -> Offer:
    given = None if mode == "off" else mode
    return Offer.of(
        features=["files"],
        platform_files=given,  # type: ignore[arg-type]
        org_files=OrgFiles("org-1", given) if given else None,  # type: ignore[arg-type]
    )


def _by_header(request: Request) -> SimpleNamespace:
    user = request.headers.get("x-user")
    if not user:
        raise HTTPException(401, "Not authenticated")
    return SimpleNamespace(id=user, email=f"{user}@example.com", name=user)


@pytest.fixture(autouse=True)
def _nothing_placed() -> None:
    placement._PLACED.clear()  # each test has its own IAM: nothing is placed in it yet


@pytest.fixture
def world():
    nexus = NexusIam(features_with_roles=False)
    with nexus.installed():
        nexus.grouped_org("org-1", "Acme")
        nexus.containers = {  # type: ignore[attr-defined]
            mode: nexus.grouped_workspace("org-1", f"ws-{mode}", offer=_offer(mode))
            for mode in MODES
        }
        for person in ("member", "oadmin", "stranger"):
            nexus.user(person)
        nexus.platform_admin("root")
        yield nexus


@pytest_asyncio.fixture
async def client(world, tmp_path):
    await MEMBERSHIPS.grant("oadmin", "admin", org_container("org-1"))
    # The ``files`` feature (Workspace Files), which Organization Files also need.
    world.give_features(world.principal("oadmin"), ["files"], org_below("org-1"))
    for mode in MODES:
        container = world.containers[mode].container
        await MEMBERSHIPS.grant("member", "member", container)
        world.give_features(world.principal("member"), ["files"], container)
    storage = ObjectStorageService(ObjectStorageSecondaryAdapterFS(str(tmp_path)))
    storage.put_object("naas_abi/platform-drive", "shared.md", b"# shared")
    storage.put_object("naas_abi/organization-drive/org-1", "shared.md", b"# org")
    app = FastAPI()
    app.include_router(files_api.router, prefix="/api/files")
    app.dependency_overrides[files_api.get_current_user_required] = _by_header
    app.dependency_overrides[get_current_user_required] = _by_header
    app.dependency_overrides[get_files_service] = lambda: FilesService(storage=storage)
    return TestClient(app)


def _views(client, user: str, workspace: str | None) -> list[str]:
    params = {"workspace_id": workspace} if workspace else {}
    found = client.get("/api/files/views", params=params, headers={"x-user": user})
    assert found.status_code == 200, found.text
    return [view["id"] for view in found.json()["views"]]


def _list(client, user: str, scope: str, workspace: str | None) -> int:
    params = {"scope": scope, **({"workspace_id": workspace} if workspace else {})}
    return client.get("/api/files/", params=params, headers={"x-user": user}).status_code


def _read(client, user: str, scope: str, workspace: str) -> int:
    params = {"scope": scope, "workspace_id": workspace}
    return client.get(
        "/api/files/raw/shared.md", params=params, headers={"x-user": user}
    ).status_code


def _write(client, user: str, scope: str, workspace: str | None, name: str = "new.md") -> int:
    body = {"path": name, "content": "x", "scope": scope}
    if workspace:
        body["workspace_id"] = workspace
    return client.post("/api/files/", json=body, headers={"x-user": user}).status_code


# -- Platform Files ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_off_in_the_offer_the_platform_admin_gets_no_platform_files(client) -> None:
    assert "platform_files" not in _views(client, "root", "ws-off")
    assert _list(client, "root", "platform_drive", "ws-off") == 403
    assert _read(client, "root", "platform_drive", "ws-off") == 403
    assert _write(client, "root", "platform_drive", "ws-off") == 403


@pytest.mark.asyncio
async def test_read_in_the_offer_lists_and_reads_and_refuses_writes(client) -> None:
    for user in ("root", "member"):
        assert "platform_files" in _views(client, user, "ws-read"), user
        assert _list(client, user, "platform_drive", "ws-read") == 200, user
        assert _read(client, user, "platform_drive", "ws-read") == 200, user
        refused = _write(client, user, "platform_drive", "ws-read")
        assert refused == 403, user
    detail = client.post(
        "/api/files/",
        json={"path": "x.md", "content": "x", "scope": "platform_drive", "workspace_id": "ws-read"},
        headers={"x-user": "root"},
    ).json()["detail"]
    assert detail == "Platform Files are read-only in this workspace"


@pytest.mark.asyncio
async def test_write_in_the_offer_lets_them_write(client) -> None:
    assert _write(client, "root", "platform_drive", "ws-write", "root.md") == 200
    assert _write(client, "member", "platform_drive", "ws-write", "member.md") == 200
    assert "platform_files" in _views(client, "member", "ws-write")


@pytest.mark.asyncio
async def test_a_member_given_them_by_one_workspace_does_not_see_them_in_another(client) -> None:
    """The leak #1988 closes: ``member`` is given Platform Files by ws-read and ws-write
    (IAM lets them, whatever the workspace), yet ws-off does not show them."""
    assert "platform_files" not in _views(client, "member", "ws-off")
    assert _list(client, "member", "platform_drive", "ws-off") == 403
    assert "platform_files" not in _views(client, "stranger", "ws-write")
    assert _list(client, "stranger", "platform_drive", "ws-write") == 403


@pytest.mark.asyncio
async def test_outside_a_workspace_it_is_the_users_own_right_as_before(client) -> None:
    assert _views(client, "root", None) == ["my_files", "platform_files", "system_files"]
    assert _list(client, "root", "platform_drive", None) == 200
    assert _write(client, "root", "platform_drive", None) == 200
    # IAM gives the member Platform Files while they belong to a workspace giving it.
    assert "platform_files" in _views(client, "member", None)
    assert "platform_files" not in _views(client, "stranger", None)


# -- Organization Files --------------------------------------------------------------


@pytest.mark.asyncio
async def test_off_in_the_offer_the_admins_get_no_organization_files(client) -> None:
    for user in ("root", "oadmin"):
        assert "organization_files" not in _views(client, user, "ws-off"), user
        assert _list(client, user, "organization_drive", "ws-off") == 403, user
        assert _read(client, user, "organization_drive", "ws-off") == 403, user
        assert _write(client, user, "organization_drive", "ws-off") == 403, user


@pytest.mark.asyncio
async def test_read_in_the_offer_shows_organization_files_and_refuses_writes(client) -> None:
    for user in ("root", "oadmin", "member"):
        assert "organization_files" in _views(client, user, "ws-read"), user
        assert _list(client, user, "organization_drive", "ws-read") == 200, user
        assert _read(client, user, "organization_drive", "ws-read") == 200, user
    for user in ("root", "oadmin"):
        assert _write(client, user, "organization_drive", "ws-read") == 403, user


@pytest.mark.asyncio
async def test_write_in_the_offer_lets_the_organizations_admin_write(client) -> None:
    assert _write(client, "oadmin", "organization_drive", "ws-write", "oadmin.md") == 200
    assert _write(client, "root", "organization_drive", "ws-write", "root.md") == 200
    assert "organization_files" in _views(client, "oadmin", "ws-write")


# -- the decision, as a module asks it ----------------------------------------------------


@pytest.mark.asyncio
async def test_the_modes_are_the_narrower_of_iam_and_the_offer(client) -> None:
    for mode in MODES:
        assert await drive_access.drive_modes("root", f"ws-{mode}") == {
            "platform_files": mode,
            "org_files": mode,
        }
    assert await drive_access.drive_modes("stranger", "ws-write") == {
        "platform_files": "off",
        "org_files": "off",
    }
    # Without a workspace: the user's own right; no Organization Files.
    assert await drive_access.drive_modes("root", None) == {
        "platform_files": "write",
        "org_files": "off",
    }
    # A workspace IAM does not know gives nothing.
    assert await drive_access.platform_files_mode("root", "ws-unknown") == "off"


@pytest.mark.asyncio
async def test_may_use_platform_files_takes_the_workspace(client) -> None:
    assert await may_use_platform_files("root", "ws-off") is False
    assert await may_use_platform_files("root", "ws-read") is True
    assert await may_use_platform_files("root", "ws-read", write=True) is False
    assert await may_use_platform_files("root", "ws-write", write=True) is True
    assert await may_use_platform_files("member", "ws-off") is False
    assert await may_use_platform_files("member", "ws-read") is True
    # Without a workspace, as before.
    assert await may_use_platform_files("root") is True
    assert await may_use_platform_files("stranger") is False
    assert await may_use_org_files("oadmin", "ws-off") is False
    assert await may_use_org_files("oadmin", "ws-read") is True
    assert await may_use_org_files("oadmin", "ws-read", write=True) is False
    assert await may_use_org_files("oadmin", "ws-write", write=True) is True


@pytest.mark.asyncio
async def test_the_module_app_is_told_nexus_s_decision(client) -> None:
    """What Nexus sends a module's app with each request (``scope["abi"]["files"]``)."""
    assert await http_routes._drives("root", "ws-off", read_only=False) == {
        "platform_files": "off",
        "org_files": "off",
    }
    assert await http_routes._drives("member", "ws-write", read_only=False) == {
        "platform_files": "write",
        "org_files": "write",
    }
    # A link made in a view reads at most.
    assert await http_routes._drives("member", "ws-write", read_only=True) == {
        "platform_files": "read",
        "org_files": "read",
    }
    assert await http_routes._drives("root", "", read_only=False) == {}


@pytest.mark.asyncio
async def test_a_change_of_the_offer_is_seen_at_once(client, world) -> None:
    """The offer is cached (``AUTHZ.offer_of``); a change Nexus makes forgets it."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import (
        offer_document,
    )
    from naas_abi_core.engine.call_context import as_service_account

    assert await may_use_platform_files("root", "ws-off") is False
    record = world.containers["off"]
    with as_service_account("engine"):
        policy = world.iam.get_policy(record.access_policy_id)
        world.iam.update_policy(
            policy.id, expected_revision=policy.revision, document=offer_document(_offer("read"))
        )
    AUTHZ.forget_offers()
    assert await may_use_platform_files("root", "ws-off") is True


@pytest.mark.asyncio
async def test_in_a_view_it_is_the_persons_decision_in_that_workspace(client, monkeypatch) -> None:
    """In a view (``view_as``) the user is the person viewed: their right, and the
    offer of the workspace viewed."""
    monkeypatch.setattr(files_api, "viewing", lambda: True)
    assert "platform_files" not in _views(client, "member", "ws-off")
    assert _views(client, "member", "ws-read") == [
        "workspace_files",
        "organization_files",
        "platform_files",
    ]

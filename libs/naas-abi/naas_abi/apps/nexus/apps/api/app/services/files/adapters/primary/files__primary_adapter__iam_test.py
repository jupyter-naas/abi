"""The files router decides with IAM alone: viewers read, members write, nobody leaves
their workspace's Workspace Files, Platform Files is nobody's until a policy grants it and
System Files is the platform admin's.

The real router over a real IAM (``team``: ``ws-1`` of ``org-1`` with an owner, an
admin, a member and a viewer, plus a stranger) and a filesystem object storage.
"""

from __future__ import annotations

import io
import zipfile
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from naas_abi.apps.nexus.apps.api.app.core.config import FeatureFlagsConfig
from naas_abi.apps.nexus.apps.api.app.core.feature_flags import KNOWN_FEATURE_KEYS
from naas_abi.apps.nexus.apps.api.app.services.exceptions import (
    register_service_exception_handlers,
)
from naas_abi.apps.nexus.apps.api.app.services.files import placement
from naas_abi.apps.nexus.apps.api.app.services.files.adapters.primary import (
    files__primary_adapter__FastAPI as files_api,
)
from naas_abi.apps.nexus.apps.api.app.services.files.adapters.primary.files__primary_adapter__dependencies import (  # noqa: E501
    get_files_service,
)
from naas_abi.apps.nexus.apps.api.app.services.files.files__schema import ArchiveLimits
from naas_abi.apps.nexus.apps.api.app.services.files.service import FilesService
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.IAMService import LEGACY_NEXUS_ISSUER
from naas_abi_core.services.object_storage.adapters.secondary.ObjectStorageSecondaryAdapterFS import (  # noqa: E501
    ObjectStorageSecondaryAdapterFS,
)
from naas_abi_core.services.object_storage.ObjectStoragePort import Exceptions
from naas_abi_core.services.object_storage.ObjectStorageService import ObjectStorageService

WS1 = "naas_abi/workspace-drive/ws-1"
WS2 = "naas_abi/workspace-drive/ws-2"


@pytest.fixture(autouse=True)
def _nothing_placed() -> None:
    placement._PLACED.clear()  # each test has its own IAM: nothing is placed in it yet


@pytest.fixture
def storage(tmp_path) -> ObjectStorageService:
    storage = ObjectStorageService(ObjectStorageSecondaryAdapterFS(str(tmp_path)))
    storage.put_object(WS1, "readme.md", b"# one")
    storage.put_object(f"{WS1}/docs", "a.txt", b"a")
    storage.put_object(WS2, "secret.md", b"# two")
    storage.put_object("naas_abi/platform-drive", "shared.md", b"# shared")
    storage.put_object("naas_abi/my-drive/viewer", "mine.md", b"# viewer's")
    storage.put_object("naas_abi/my-drive/member", "mine.md", b"# member's")
    return storage


def _client_factory(
    storage: ObjectStorageService, limits: ArchiveLimits | None = None, events=None
):
    app = FastAPI()
    register_service_exception_handlers(app)
    app.include_router(files_api.router, prefix="/api/files")
    user = {"id": "member"}

    def current_user():
        return SimpleNamespace(id=user["id"])

    app.dependency_overrides[files_api.get_current_user_required] = current_user
    # The archive route reads the user on a session of its own (it holds none
    # while the zip streams).
    app.dependency_overrides[files_api.get_current_user_released] = current_user
    app.dependency_overrides[get_files_service] = lambda: FilesService(
        storage=storage, archive_limits=limits
    )
    # The engine's event log (Recents): none unless a test gives one.
    app.dependency_overrides[files_api._events_log] = lambda: events

    def as_(user_id: str) -> AsyncClient:
        user["id"] = user_id
        return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")

    return as_


@pytest.fixture
def client(team, storage):
    return _client_factory(storage)


def ws(**extra: str) -> dict[str, str]:
    return {"workspace_id": "ws-1", **extra}


@pytest.mark.asyncio
async def test_a_viewer_reads_the_workspace_drive_and_cannot_change_it(client, storage) -> None:
    async with client("viewer") as http:
        assert (await http.get("/api/files/", params=ws())).status_code == 200
        assert (await http.get("/api/files/readme.md", params=ws())).json()["content"] == "# one"
        assert (await http.get("/api/files/raw/readme.md", params=ws())).content == b"# one"
        archive = await http.get("/api/files/archive/docs", params=ws())
        assert archive.status_code == 200
        assert archive.headers["content-type"] == "application/zip"
        body = {"path": "new.md", "content": "x", "workspace_id": "ws-1"}
        assert (await http.post("/api/files/", json=body)).status_code == 403
        assert (await http.put("/api/files/readme.md", params=ws(), json=body)).status_code == 403
        assert (await http.delete("/api/files/readme.md", params=ws())).status_code == 403
        folder = {"path": "docs", "workspace_id": "ws-1"}
        assert (await http.post("/api/files/folder", json=folder)).status_code == 403
        rename = {"old_path": "readme.md", "new_path": "other.md", "workspace_id": "ws-1"}
        assert (await http.post("/api/files/rename", json=rename)).status_code == 403
        upload = await http.post(
            "/api/files/upload",
            data={"path": "", "workspace_id": "ws-1"},
            files={"file": ("up.txt", b"x", "text/plain")},
        )
        assert upload.status_code == 403
        assert (await http.post("/api/files/extract/a.zip", params=ws())).status_code == 403
    assert storage.get_object(WS1, "readme.md") == b"# one"


@pytest.mark.asyncio
async def test_a_member_writes_renames_and_deletes(client, storage) -> None:
    async with client("member") as http:
        body = {"path": "new.md", "content": "x", "workspace_id": "ws-1"}
        assert (await http.post("/api/files/", json=body)).status_code == 200
        assert storage.get_object(WS1, "new.md") == b"x"
        rename = {"old_path": "new.md", "new_path": "renamed.md", "workspace_id": "ws-1"}
        assert (await http.post("/api/files/rename", json=rename)).status_code == 200
        assert (await http.delete("/api/files/renamed.md", params=ws())).status_code == 200


@pytest.mark.asyncio
async def test_a_stranger_reaches_nothing_of_the_workspace(client) -> None:
    async with client("stranger") as http:
        assert (await http.get("/api/files/", params=ws())).status_code == 403
        assert (await http.get("/api/files/readme.md", params=ws())).status_code == 403
        body = {"path": "x.md", "content": "x", "workspace_id": "ws-1"}
        assert (await http.post("/api/files/", json=body)).status_code == 403


@pytest.mark.asyncio
async def test_no_member_of_one_workspace_reaches_another_workspaces_drive(client) -> None:
    async with client("owner") as http:
        # ws-2 is unknown to IAM: the owner of ws-1 holds nothing there.
        assert (
            await http.get("/api/files/secret.md", params={"workspace_id": "ws-2"})
        ).status_code == 403
        # A full storage path of ws-2 under ws-1's id is refused, and so is the
        # same path with no workspace id at all (the workspace is read from it).
        other = f"/api/files/{WS2}/secret.md"
        assert (await http.get(other, params=ws())).status_code == 400
        assert (await http.get(other)).status_code == 403
        assert (await http.get("/api/files/", params={"path": WS2})).status_code == 403
        # Traversal never gets as far as IAM.
        assert (await http.get("/api/files/..%2Fws-2%2Fsecret.md", params=ws())).status_code in (
            400,
            404,
        )


ROLES = ("viewer", "member", "admin", "owner")


def _platform_grant(team: NexusIam, user_id: str, actions: list[str], resources: list[str]) -> None:
    """A policy attached to ``user_id`` at the platform: what a platform admin grants."""
    with as_service_account("engine"):
        principal = team.iam.ensure_user(LEGACY_NEXUS_ISSUER, user_id, provider="nexus")
        policy = team.iam.create_policy(
            f"platform-{user_id}-{len(actions)}",
            {
                "version": "2026-10-13",
                "statements": [{"effect": "Allow", "actions": actions, "resources": resources}],
            },
        )
        team.iam.attach_policy(policy.id, principal.id)


PLATFORM_FILES = {"scope": "platform_drive"}


def platform_body(path: str) -> dict[str, str]:
    return {"path": path, "content": "x", "scope": "platform_drive"}


@pytest.mark.asyncio
async def test_platform_files_are_refused_to_every_role(client) -> None:
    """No role reaches Platform Files, owners included, through any workspace."""
    for user in (*ROLES, "stranger"):
        async with client(user) as http:
            for params in (PLATFORM_FILES, {**PLATFORM_FILES, "workspace_id": "ws-1"}):
                assert (await http.get("/api/files/", params=params)).status_code == 403, user
                read = await http.get("/api/files/shared.md", params=params)
                assert read.status_code == 403, user
            assert (await http.post("/api/files/", json=platform_body("x.md"))).status_code == 403


@pytest.mark.asyncio
async def test_a_policy_at_the_platform_opens_platform_files(client, team, storage) -> None:
    """Granted at the platform, decided at the platform: no workspace is needed."""
    _platform_grant(
        team,
        "viewer",
        ["nexus:ListPlatformFiles", "nexus:GetPlatformFile"],
        ["abi:nexus:platform_file/*"],
    )
    async with client("viewer") as http:
        listing = await http.get("/api/files/", params=PLATFORM_FILES)
        assert listing.status_code == 200
        assert "shared.md" in {f["name"] for f in listing.json()["files"]}
        read = await http.get("/api/files/shared.md", params=PLATFORM_FILES)
        assert read.json()["content"] == "# shared"
        # Reading is not writing.
        assert (await http.post("/api/files/", json=platform_body("x.md"))).status_code == 403
    _platform_grant(
        team,
        "member",
        ["nexus:PutPlatformFile", "nexus:DeletePlatformFile"],
        ["abi:nexus:platform_file/platform/shared/*"],
    )
    async with client("member") as http:
        assert (
            await http.post("/api/files/", json=platform_body("shared/new.md"))
        ).status_code == 200
        assert storage.get_object("naas_abi/platform-drive/shared", "new.md") == b"x"
        # Only the folder it was granted.
        assert (await http.post("/api/files/", json=platform_body("other.md"))).status_code == 403
        # Writing is not reading.
        assert (await http.get("/api/files/shared.md", params=PLATFORM_FILES)).status_code == 403


@pytest.mark.asyncio
async def test_the_platform_admin_holds_platform_and_system_files(client, team, storage) -> None:
    team.platform_admin("root")
    async with client("root") as http:
        read = await http.get("/api/files/shared.md", params=PLATFORM_FILES)
        assert read.json()["content"] == "# shared"
        assert (await http.post("/api/files/", json=platform_body("root.md"))).status_code == 200
        system = {"scope": "system_drive"}
        listing = await http.get("/api/files/", params=system)
        assert listing.status_code == 200
        assert "naas_abi" in {f["name"] for f in listing.json()["files"]}
        assert (await http.get(f"/api/files/{WS2}/secret.md", params=system)).json()[
            "content"
        ] == "# two"
        body = {"path": f"{WS1}/sys.md", "content": "x", "scope": "system_drive"}
        assert (await http.post("/api/files/", json=body)).status_code == 200
    assert storage.get_object(WS1, "sys.md") == b"x"


@pytest.mark.asyncio
async def test_system_files_are_refused_to_workspace_owners_and_admins(client) -> None:
    system = {"scope": "system_drive", "workspace_id": "ws-1"}
    body = {
        "path": f"{WS1}/sys.md",
        "content": "x",
        "workspace_id": "ws-1",
        "scope": "system_drive",
    }
    for user in (*ROLES, "stranger"):
        async with client(user) as http:
            assert (await http.get("/api/files/", params=system)).status_code == 403, user
            assert (await http.get(f"/api/files/{WS1}/readme.md", params=system)).status_code == 403
            assert (await http.post("/api/files/", json=body)).status_code == 403, user


@pytest.mark.asyncio
async def test_the_old_system_file_actions_authorize_nothing(client, team) -> None:
    """``ListSystemFiles`` and its siblings stay declared (a policy may still name
    them) but open nothing: System Files is decided at the platform."""
    team.allow(
        "admin",
        ["nexus:ListSystemFiles", "nexus:GetSystemFile", "nexus:PutSystemFile"],
        ["${scope}/nexus:file/system", "${scope}/nexus:file/system/*"],
        team.workspace("org-1", "ws-1"),
    )
    system = {"scope": "system_drive", "workspace_id": "ws-1"}
    async with client("admin") as http:
        assert (await http.get("/api/files/", params=system)).status_code == 403
        assert (await http.get(f"/api/files/{WS1}/readme.md", params=system)).status_code == 403


@pytest.mark.asyncio
async def test_my_drive_is_the_callers_own(client, storage) -> None:
    mine = {"scope": "my_drive"}
    async with client("viewer") as http:
        assert (await http.get("/api/files/mine.md", params=mine)).json()["content"] == "# viewer's"
        body = {"path": "x.md", "content": "x", "scope": "my_drive"}
        assert (await http.post("/api/files/", json=body)).status_code == 403
        # Another user's My Files is never reachable by path: it lands inside the caller's own.
        other = "naas_abi/my-drive/member/mine.md"
        assert (await http.get(f"/api/files/{other}", params=mine)).status_code == 404
    async with client("member") as http:
        assert (await http.get("/api/files/mine.md", params=mine)).json()["content"] == "# member's"
        assert (await http.post("/api/files/", json=body)).status_code == 200
        assert storage.get_object("naas_abi/my-drive/member", "x.md") == b"x"
    async with client("stranger") as http:
        # Holding no role anywhere, a user has no drive to reach.
        assert (await http.get("/api/files/mine.md", params=mine)).status_code == 403


@pytest.mark.asyncio
async def test_a_role_without_the_files_feature_is_refused(storage) -> None:
    everything = list(KNOWN_FEATURE_KEYS)
    flags = FeatureFlagsConfig(
        enabled_features=everything,
        role_baseline={
            "owner": everything,
            "admin": everything,
            "member": everything,
            "viewer": ["chat"],
        },
    )
    nexus = NexusIam(flags)
    scope = nexus.workspace("org-1", "ws-1")
    for user in ("member", "viewer"):
        nexus.grant(user, user, scope)
    with nexus.installed():
        client = _client_factory(storage)
        async with client("viewer") as http:
            denied = await http.get("/api/files/readme.md", params=ws())
            assert denied.status_code == 403
            assert "feature" in denied.json()["detail"]
        async with client("member") as http:
            assert (await http.get("/api/files/readme.md", params=ws())).status_code == 200


# -- Organization Files ----------------------------------------------------------

ORG1 = "naas_abi/organization-drive/org-1"
ORG2 = "naas_abi/organization-drive/org-2"


@pytest.fixture
def org_storage(storage) -> ObjectStorageService:
    storage.put_object(ORG1, "policy.md", b"# org-1 policy")
    storage.put_object(f"{ORG1}/operations", "plan.md", b"# ops")
    storage.put_object(ORG2, "secret.md", b"# org-2")
    return storage


def org(**extra: str) -> dict[str, str]:
    return {"scope": "organization_drive", "workspace_id": "ws-1", **extra}


def org_body(path: str, workspace_id: str = "ws-1") -> dict[str, str]:
    return {
        "path": path,
        "content": "x",
        "workspace_id": workspace_id,
        "scope": "organization_drive",
    }


@pytest.mark.asyncio
async def test_the_organization_drive_is_read_by_its_viewers_and_written_by_its_members(
    client, org_storage
) -> None:
    """Writing Organization Files is a ``write`` action (catalog 20): its members write
    them, as a workspace's members write Workspace Files."""
    for user in ("viewer", "member", "admin", "owner"):
        async with client(user) as http:
            listing = await http.get("/api/files/", params=org())
            assert listing.status_code == 200, user
            assert {f["name"] for f in listing.json()["files"]} >= {"policy.md", "operations"}
            read = await http.get("/api/files/policy.md", params=org())
            assert read.json()["content"] == "# org-1 policy", user
    async with client("viewer") as http:
        assert (await http.post("/api/files/", json=org_body("x.md"))).status_code == 403
        assert (await http.delete("/api/files/policy.md", params=org())).status_code == 403
    for user in ("member", "admin", "owner"):
        async with client(user) as http:
            assert (await http.post("/api/files/", json=org_body(f"{user}.md"))).status_code == 200
            assert org_storage.get_object(ORG1, f"{user}.md") == b"x"
            assert (await http.delete(f"/api/files/{user}.md", params=org())).status_code == 200


@pytest.mark.asyncio
async def test_a_stranger_and_a_workspace_in_no_organization_reach_no_organization_drive(
    client, team, org_storage
) -> None:
    async with client("stranger") as http:
        assert (await http.get("/api/files/policy.md", params=org())).status_code == 403
    solo = team.workspace(None, "ws-solo")
    team.grant("member", "member", solo)
    async with client("member") as http:
        none = await http.get("/api/files/", params=org(workspace_id="ws-solo"))
        assert none.status_code == 404
        assert "no organization" in none.json()["detail"]
        # The drive is reached through a workspace.
        no_ws = await http.get("/api/files/", params={"scope": "organization_drive"})
        assert no_ws.status_code == 400


@pytest.mark.asyncio
async def test_a_workspace_reaches_its_own_organizations_drive_alone(
    client, team, org_storage
) -> None:
    other = team.workspace("org-2", "ws-2")
    team.grant("other", "member", other)
    team.grant("other", "member", team.org("org-2"))
    async with client("other") as http:
        # Its own organization's Organization Files.
        own = await http.get("/api/files/secret.md", params=org(workspace_id="ws-2"))
        assert own.json()["content"] == "# org-2"
        # Not org-1's, through org-1's workspace...
        assert (await http.get("/api/files/policy.md", params=org())).status_code == 403
        # ...nor by naming org-1's drive from its own workspace: the path stays inside org-2's.
        named = await http.get(f"/api/files/{ORG1}/policy.md", params=org(workspace_id="ws-2"))
        assert named.status_code == 404
    async with client("owner") as http:
        # An owner of org-1 holds nothing in org-2.
        assert (
            await http.get("/api/files/secret.md", params=org(workspace_id="ws-2"))
        ).status_code == 403


@pytest.mark.asyncio
async def test_a_policy_at_the_organization_lets_viewers_write_one_folder(
    client, team, org_storage
) -> None:
    team.allow(
        "viewer",
        ["nexus:PutOrgFile", "nexus:DeleteOrgFile"],
        ["${scope}/nexus:file/organization/operations/*"],
        team.org("org-1"),
    )
    async with client("viewer") as http:
        assert (
            await http.post("/api/files/", json=org_body("operations/new.md"))
        ).status_code == 200
        assert org_storage.get_object(f"{ORG1}/operations", "new.md") == b"x"
        assert (await http.post("/api/files/", json=org_body("finance/x.md"))).status_code == 403
        assert (await http.post("/api/files/", json=org_body("x.md"))).status_code == 403


@pytest.mark.asyncio
async def test_a_deny_at_the_organization_hides_a_folder(client, team, org_storage) -> None:
    org_storage.put_object(f"{ORG1}/finance", "budget.md", b"# budget")
    team.deny(
        "member",
        ["nexus:ListOrgFiles", "nexus:GetOrgFile"],
        ["${scope}/nexus:file/organization/finance", "${scope}/nexus:file/organization/finance/*"],
        team.org("org-1"),
    )
    async with client("member") as http:
        assert (await http.get("/api/files/finance/budget.md", params=org())).status_code == 403
        assert (await http.get("/api/files/", params=org(path="finance"))).status_code == 403
        assert (await http.get("/api/files/policy.md", params=org())).status_code == 200
        # The drive's archive leaves the folder out (#904, B2).
        names = await archived(http, "", org())
        assert {"policy.md", "operations/plan.md"} <= names
        assert not [name for name in names if name.startswith("finance")]
    async with client("viewer") as http:
        assert (await http.get("/api/files/finance/budget.md", params=org())).status_code == 200
        assert "finance/budget.md" in await archived(http, "", org())


async def archived(http: AsyncClient, path: str, params: dict[str, str]) -> set[str]:
    """The names in the archive of ``path``."""
    response = await http.get(f"/api/files/archive/{path}", params=params)
    assert response.status_code == 200, response.text
    return set(zipfile.ZipFile(io.BytesIO(response.content)).namelist())


def org_rename(old_path: str, new_path: str) -> dict[str, str]:
    return {
        "old_path": old_path,
        "new_path": new_path,
        "workspace_id": "ws-1",
        "scope": "organization_drive",
    }


@pytest.mark.asyncio
async def test_an_operation_on_a_folder_never_reaches_what_is_denied_below_it(
    client, team, org_storage
) -> None:
    """Members write every Organization File but ``teams/finance``, hidden from them:
    renaming, deleting or archiving a folder above it reaches it no more than a
    request naming it (#904, B2)."""
    org_storage.put_object(f"{ORG1}/teams/finance", "budget.md", b"# budget")
    org_storage.put_object(f"{ORG1}/teams/ops", "plan.md", b"# plan")
    scope = team.org("org-1")
    team.allow(
        "member",
        ["nexus:PutOrgFile", "nexus:DeleteOrgFile"],
        ["${scope}/nexus:file/organization/*"],
        scope,
    )
    team.deny(
        "member",
        ["nexus:ListOrgFiles", "nexus:GetOrgFile"],
        [
            "${scope}/nexus:file/organization/teams/finance",
            "${scope}/nexus:file/organization/teams/finance/*",
        ],
        scope,
    )
    async with client("member") as http:
        for old, new in (("teams", "groups"), ("teams/finance", "teams/open")):
            moved = await http.post("/api/files/rename", json=org_rename(old, new))
            assert moved.status_code == 403, (old, moved.text)
        assert (await http.delete("/api/files/teams", params=org())).status_code == 403
        assert await archived(http, "teams", org()) == {"ops/plan.md"}
        # What is not hidden still moves.
        moved = await http.post("/api/files/rename", json=org_rename("teams/ops", "teams/run"))
        assert moved.status_code == 200, moved.text
    assert org_storage.get_object(f"{ORG1}/teams/finance", "budget.md") == b"# budget"
    assert org_storage.get_object(f"{ORG1}/teams/run", "plan.md") == b"# plan"


@pytest.mark.asyncio
async def test_an_archive_leaves_out_a_folder_the_caller_may_not_list(
    client, team, org_storage
) -> None:
    """A Deny of ``ListOrgFiles`` alone on a folder hides it in the browser: its
    files stay out of the archive of its parent too (review of #920)."""
    org_storage.put_object(f"{ORG1}/teams/private", "notes.md", b"# private")
    org_storage.put_object(f"{ORG1}/teams/ops", "plan.md", b"# plan")
    team.deny(
        "member",
        ["nexus:ListOrgFiles"],
        ["${scope}/nexus:file/organization/teams/private"],
        team.org("org-1"),
    )
    async with client("member") as http:
        assert await archived(http, "teams", org()) == {"ops/plan.md"}
    async with client("viewer") as http:
        assert await archived(http, "teams", org()) == {"ops/plan.md", "private/notes.md"}


@pytest.mark.asyncio
async def test_an_upload_is_decided_on_the_file_it_writes(client, team, org_storage) -> None:
    """A Deny written as ``locked/*`` covers what is uploaded into ``locked``, not only
    a request naming a file there (#904, B2)."""
    scope = team.org("org-1")
    team.allow("member", ["nexus:PutOrgFile"], ["${scope}/nexus:file/organization/*"], scope)
    team.deny("member", ["nexus:PutOrgFile"], ["${scope}/nexus:file/organization/locked/*"], scope)

    async def upload(http: AsyncClient, path: str) -> int:
        response = await http.post(
            "/api/files/upload",
            data={"path": path, "workspace_id": "ws-1", "scope": "organization_drive"},
            files={"file": ("up.txt", b"x", "text/plain")},
        )
        return response.status_code

    async with client("member") as http:
        assert await upload(http, "locked") == 403
        assert await upload(http, "open") == 200
    assert org_storage.get_object(f"{ORG1}/open", "up.txt") == b"x"
    with pytest.raises(Exceptions.ObjectNotFound):
        org_storage.get_object(f"{ORG1}/locked", "up.txt")


@pytest.mark.asyncio
async def test_an_uploads_file_name_never_names_the_workspace(client, storage) -> None:
    """The folder is resolved first, then the file name added: a name is never read
    as the legacy ``<workspace>/`` segment of a path (review of #920)."""

    async def upload(http: AsyncClient, data: dict[str, str]):
        return await http.post(
            "/api/files/upload", data=data, files={"file": ("ws-1", b"x", "text/plain")}
        )

    async with client("member") as http:
        # No workspace and no folder: as before, the workspace must be named.
        unnamed = await upload(http, {"path": ""})
        assert unnamed.status_code == 400, unnamed.text
        # Named after its workspace, it is a file in the drive, not the drive itself.
        named = await upload(http, {"path": "", "workspace_id": "ws-1"})
        assert named.status_code == 200, named.text
        assert named.json()["path"] == f"{WS1}/ws-1"
        nested = await upload(http, {"path": "docs", "workspace_id": "ws-1"})
        assert nested.json()["path"] == f"{WS1}/docs/ws-1"
    assert storage.get_object(WS1, "ws-1") == b"x"
    assert storage.get_object(f"{WS1}/docs", "ws-1") == b"x"
    assert storage.get_object(WS1, "readme.md") == b"# one"


@pytest.mark.asyncio
async def test_no_drive_is_deleted_or_renamed_whole(client, team, storage, org_storage) -> None:
    """The root of a drive holds its system files (``.settings``, ``.home``, the
    manifest): nobody deletes or renames it, its owners and the platform admin
    included (#904, B4)."""
    storage.put_object(f"{WS1}/.settings/logos", "logo.png", b"png")
    storage.put_object(f"{ORG1}/.settings", "org.json", b"{}")
    team.platform_admin("root")
    for user in ("member", "admin", "owner"):
        async with client(user) as http:
            for path in ("", WS1, "naas_abi/workspace-drive"):
                deleted = await http.delete(f"/api/files/{path}", params=ws())
                assert deleted.status_code == 400, (user, path, deleted.text)
                rename = {"old_path": path or WS1, "new_path": "moved", "workspace_id": "ws-1"}
                renamed = await http.post("/api/files/rename", json=rename)
                assert renamed.status_code == 400, (user, path, renamed.text)
    async with client("owner") as http:
        assert (await http.delete("/api/files/", params=org())).status_code == 400
    async with client("root") as http:
        system = {"scope": "system_drive"}
        assert (await http.delete("/api/files/", params=system)).status_code == 400
        assert (await http.delete("/api/files/", params=PLATFORM_FILES)).status_code == 400
    assert storage.get_object(f"{WS1}/.settings/logos", "logo.png") == b"png"
    assert storage.get_object(WS1, "readme.md") == b"# one"
    assert storage.get_object(f"{ORG1}/.settings", "org.json") == b"{}"


@pytest.mark.asyncio
async def test_the_organization_drive_keeps_its_system_files_read_only(client, org_storage) -> None:
    async with client("owner") as http:
        assert (await http.post("/api/files/", json=org_body(".manifest.json"))).status_code == 403


@pytest.fixture
def event_log(tmp_path):
    from naas_abi.apps.nexus.apps.api.app.services.files.recents_test import EventLog

    return EventLog(str(tmp_path / "events.db"))


@pytest.mark.asyncio
async def test_recents_come_from_the_object_storage_log_newest_first(
    team, storage, event_log
) -> None:
    event_log.put(WS1, "readme.md")
    event_log.put(f"{WS1}/docs", "a.txt", size=3)
    event_log.put(f"{WS1}/docs", ".nexus_folder")
    event_log.put(WS2, "secret.md")
    async with _client_factory(storage, events=event_log)("viewer") as http:
        response = await http.get("/api/files/recents", params=ws())
    assert response.status_code == 200
    body = response.json()
    assert [f["path"] for f in body["files"]] == [f"{WS1}/docs/a.txt", f"{WS1}/readme.md"]
    assert body["files"][0]["size"] == 3 and body["files"][0]["type"] == "file"
    assert body["files"][0]["content_type"] == "text/plain"
    assert body["total"] == 2


@pytest.mark.asyncio
async def test_recents_are_twenty_at_most(team, storage, event_log) -> None:
    for i in range(30):
        event_log.put(WS1, f"f{i:02d}.txt")
    async with _client_factory(storage, events=event_log)("member") as http:
        assert len((await http.get("/api/files/recents", params=ws())).json()["files"]) == 20
        few = await http.get("/api/files/recents", params=ws(limit="3"))
        assert [f["name"] for f in few.json()["files"]] == ["f29.txt", "f28.txt", "f27.txt"]
        assert (await http.get("/api/files/recents", params=ws(limit="21"))).status_code == 422


@pytest.mark.asyncio
async def test_a_stranger_has_no_recents(team, storage, event_log) -> None:
    event_log.put(WS1, "readme.md")
    async with _client_factory(storage, events=event_log)("stranger") as http:
        assert (await http.get("/api/files/recents", params=ws())).status_code == 403


@pytest.mark.asyncio
async def test_without_an_event_log_there_are_no_recents(client) -> None:
    async with client("member") as http:
        response = await http.get("/api/files/recents", params=ws())
    assert response.status_code == 200 and response.json()["files"] == []


@pytest.mark.asyncio
async def test_recents_keep_out_the_folders_the_caller_may_not_list(
    team, storage, event_log, monkeypatch
) -> None:
    """Each file is kept only when every folder above it may be listed: a policy that
    closes ``docs`` keeps ``docs/a.txt`` out. As in the tree (#904, B2), IAM is asked
    once per action: the folders for ``ListFiles``, the files for ``GetFile``."""
    event_log.put(WS1, "readme.md")
    event_log.put(f"{WS1}/docs", "a.txt")
    real_filter = files_api.authz.AUTHZ.filter
    asked: dict[str, list[str]] = {}

    async def closed_docs(action, items, *, user=None, resource_of):
        paths = list(items)
        asked.setdefault(action, []).extend(paths)
        allowed = await real_filter(action, paths, user=user, resource_of=resource_of)
        return [path for path in allowed if not path.endswith("/docs")]

    monkeypatch.setattr(files_api.authz.AUTHZ, "filter", closed_docs)
    async with _client_factory(storage, events=event_log)("member") as http:
        response = await http.get("/api/files/recents", params=ws())
    assert [f["path"] for f in response.json()["files"]] == [f"{WS1}/readme.md"]
    assert {action: sorted(paths) for action, paths in asked.items()} == {
        "ListFiles": [WS1, f"{WS1}/docs"],
        "GetFile": [f"{WS1}/docs/a.txt", f"{WS1}/readme.md"],
    }


@pytest.mark.asyncio
async def test_recents_keep_out_a_file_the_caller_may_no_longer_read(
    team, storage, event_log, monkeypatch
) -> None:
    """A file a policy closes is out of the recents, though its folder may be listed:
    the list says what the caller may read now, not what they once opened (#904, B2)."""
    event_log.put(WS1, "readme.md")
    event_log.put(WS1, "salaries.csv")
    real_filter = files_api.authz.AUTHZ.filter

    async def closed_salaries(action, items, *, user=None, resource_of):
        allowed = await real_filter(action, list(items), user=user, resource_of=resource_of)
        if action == "GetFile":
            return [path for path in allowed if not path.endswith("/salaries.csv")]
        return allowed

    monkeypatch.setattr(files_api.authz.AUTHZ, "filter", closed_salaries)
    async with _client_factory(storage, events=event_log)("member") as http:
        response = await http.get("/api/files/recents", params=ws())
    assert [f["path"] for f in response.json()["files"]] == [f"{WS1}/readme.md"]


@pytest.mark.asyncio
async def test_a_file_named_recents_is_still_read_through_raw(client, storage) -> None:
    storage.put_object(WS1, "recents", b"mine")
    async with client("member") as http:
        assert (await http.get("/api/files/raw/recents", params=ws())).content == b"mine"

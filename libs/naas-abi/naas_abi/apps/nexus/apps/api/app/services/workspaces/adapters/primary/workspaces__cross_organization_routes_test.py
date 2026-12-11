"""Levels are each organization's, and an existing account joins an organization only
once it accepts, through the routes (#905, findings B1 and Bn1 of the audit #904).

The real workspace, organization and invitation routers, a SQLite database and a real
IAM whose organizations' people are groups. Two organizations that do not trust each
other: org-a (ws-a and ws-a2, administered by Mallory) and org-b (ws-b). Bob works in
ws-a and is a Viewer in ws-b; Carol is a Member in both; Dan works in org-b only."""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from typing import Any

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from naas_abi.apps.nexus.apps.api.app.models import OrganizationModel, UserModel, WorkspaceModel
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.exceptions import (
    register_service_exception_handlers,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS
from naas_abi.apps.nexus.apps.api.app.services.iam.names import nexus_resource, org_container
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.invites.adapters.primary import (
    invites__primary_adapter__FastAPI as invites_module,
)
from naas_abi.apps.nexus.apps.api.app.services.organizations.adapters.primary import (
    organizations__primary_adapter__FastAPI as organizations_module,
)
from naas_abi.apps.nexus.apps.api.app.services.workspaces.adapters.primary import (
    workspaces__primary_adapter__FastAPI as workspaces_module,
)
from naas_abi.apps.nexus.apps.api.app.services.workspaces.people_testing import (
    installed,
    team_people,
)
from naas_abi_core.engine.call_context import as_service_account, use_call_context

USERS = ("bob", "carol", "dan", "mallory", "aadmin", "badmin")
ORG_A, ORG_B = org_container("org-a"), org_container("org-b")


@pytest.fixture
def world():
    nexus = NexusIam(features_with_roles=False)
    with nexus.installed():
        nexus.grouped_org("org-a", "Org A")
        nexus.grouped_org("org-b", "Org B")
        nexus.wa = nexus.grouped_workspace("org-a", "ws-a", "Alpha")  # type: ignore[attr-defined]
        nexus.wa2 = nexus.grouped_workspace("org-a", "ws-a2", "Alpha 2")  # type: ignore[attr-defined]
        nexus.wb = nexus.grouped_workspace("org-b", "ws-b", "Beta")  # type: ignore[attr-defined]
        nexus.solo = nexus.grouped_workspace(None, "ws-solo", "Solo")  # type: ignore[attr-defined]
        for user in USERS:
            nexus.user(user)
        yield nexus


@pytest_asyncio.fixture
async def api(world, nexus_db, monkeypatch):
    now = datetime(2026, 11, 24)
    async with nexus_db() as db:
        for user in USERS:
            db.add(
                UserModel(
                    id=user,
                    email=f"{user}@example.com",
                    name=user.title(),
                    status="active",
                    created_at=now,
                    updated_at=now,
                )
            )
        for org in ("org-a", "org-b"):
            db.add(OrganizationModel(id=org, name=org.upper(), slug=org, owner_id="aadmin"))
        await db.flush()
        for ws, org in (
            ("ws-a", "org-a"),
            ("ws-a2", "org-a"),
            ("ws-b", "org-b"),
            ("ws-solo", None),
        ):
            db.add(
                WorkspaceModel(
                    id=ws,
                    name=ws.upper(),
                    slug=ws,
                    owner_id="aadmin",
                    organization_id=org,
                    created_at=now,
                    updated_at=now,
                )
            )
        await db.commit()
    await MEMBERSHIPS.grant("aadmin", "admin", ORG_A)
    await MEMBERSHIPS.grant("badmin", "admin", ORG_B)
    await MEMBERSHIPS.grant("mallory", "admin", world.wa.container)
    await MEMBERSHIPS.grant("mallory", "admin", world.wa2.container)
    await MEMBERSHIPS.grant("bob", "member", world.wa.container)
    await MEMBERSHIPS.grant("bob", "viewer", world.wb.container)
    await MEMBERSHIPS.grant("carol", "member", world.wa.container)
    await MEMBERSHIPS.grant("carol", "member", world.wb.container)
    await MEMBERSHIPS.grant("dan", "viewer", world.wb.container)
    await MEMBERSHIPS.grant("mallory", "admin", world.solo.container)
    await MEMBERSHIPS.grant("carol", "member", world.solo.container)

    async def nothing(*_args, **_kwargs) -> None:
        return None

    for module in (workspaces_module, organizations_module):
        monkeypatch.setattr(module, "check_rate_limit", nothing)
        monkeypatch.setattr(module, "check_invitation_mail_quota", nothing)
    drives: list[str] = []

    async def drive(_db, _storage, user_id) -> None:
        drives.append(user_id)

    monkeypatch.setattr(organizations_module, "_sync_member_drive", drive)

    async def accepted_drive(_db, _storage, user_id, _now) -> None:
        drives.append(user_id)

    monkeypatch.setattr(
        invites_module.user_drive_profile, "sync_user_drive_profile_safely", accepted_drive
    )

    app = FastAPI()
    register_service_exception_handlers(app)
    app.include_router(workspaces_module.router, prefix="/api/workspaces")
    app.include_router(organizations_module.router, prefix="/api/organizations")
    app.include_router(invites_module.invitations_router, prefix="/api/invitations")
    current: dict[str, Any] = {"id": "mallory"}

    async def session():
        async with nexus_db() as db:
            yield db
            await db.commit()

    app.dependency_overrides[get_db] = session
    app.dependency_overrides[organizations_module._get_object_storage] = lambda: object()
    app.dependency_overrides[get_current_user_required] = lambda: SimpleNamespace(
        id=current["id"], email=f"{current['id']}@example.com", name=current["id"].title()
    )

    def as_(user: str) -> AsyncClient:
        current["id"] = user
        return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")

    with installed(team_people(USERS)):
        yield SimpleNamespace(as_=as_, drives=drives, nexus=world)


def _writes(world, user: str, container: str) -> bool:
    with use_call_context(NexusIam.context(user)):
        return world.iam.authorize(
            "nexus:PutFile", nexus_resource("file", container=container, id=["notes.md"])
        ).allowed


def _held(world, user: str):
    principal = world.principal(user)
    with as_service_account("api"):
        groups = {str(g.id) for g in world.iam.list_principal_groups(principal)}
        attached = {
            (a.policy_id, a.scope) for a in world.iam.list_attachments(principal_id=principal)
        }
    return groups, attached


@pytest.mark.asyncio
async def test_a_level_patched_in_org_a_leaves_org_b_as_it_was(api) -> None:
    world = api.nexus
    assert not _writes(world, "bob", world.wb.container)
    async with api.as_("mallory") as http:
        r = await http.patch("/api/workspaces/ws-a/members/bob", json={"level": "member"})
        assert r.status_code == 200, r.text
        r = await http.patch("/api/workspaces/ws-a/members/carol", json={"level": "viewer"})
        assert r.status_code == 200, r.text
        # Named in org-b's workspace, the change is not Mallory's to make.
        r = await http.patch("/api/workspaces/ws-b/members/bob", json={"level": "member"})
        assert r.status_code in (403, 404), r.text
    assert not _writes(world, "bob", world.wb.container)
    assert await MEMBERSHIPS.level_of("bob", world.wb.container) == "viewer"
    # Carol, demoted in org-a, is still a Member in org-b.
    assert not _writes(world, "carol", world.wa.container)
    assert _writes(world, "carol", world.wb.container)
    assert await MEMBERSHIPS.level_of("carol", world.wb.container) == "member"


@pytest.mark.asyncio
async def test_an_org_a_invite_with_a_level_or_admin_leaves_org_b_as_it_was(api) -> None:
    world = api.nexus
    async with api.as_("mallory") as http:
        r = await http.post(
            "/api/workspaces/ws-a2/members/invite",
            json={"email": "bob@example.com", "level": "member", "admin": True},
        )
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "added"  # Bob works in org-a already
    async with api.as_("aadmin") as http:
        r = await http.post(
            "/api/organizations/org-a/members/invite",
            json={"email": "bob@example.com", "level": "member", "org_admin": True},
        )
        assert r.status_code == 200, r.text
    assert not _writes(world, "bob", world.wb.container)
    assert await MEMBERSHIPS.level_of("bob", world.wb.container) == "viewer"


@pytest.mark.asyncio
async def test_an_existing_account_is_asked_and_holds_nothing_until_it_accepts(api) -> None:
    """Dan works in org-b only: Mallory's invite to ws-a, and org-a's admin's to the
    organization, are pending; IAM holds for him what it held, nothing is written in
    his drive. He sees them, accepts one: then he works in ws-a, and his drive follows."""
    world = api.nexus
    before = _held(world, "dan")
    async with api.as_("mallory") as http:
        r = await http.post(
            "/api/workspaces/ws-a/members/invite",
            json={"email": "dan@example.com", "level": "member", "admin": True},
        )
        assert r.status_code == 200, r.text
        asked = r.json()
    assert asked["status"] == "pending" and asked["member"] is None
    async with api.as_("aadmin") as http:
        r = await http.post(
            "/api/organizations/org-a/members/invite",
            json={"email": "dan@example.com", "level": "member", "job_title": "Spy"},
        )
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "pending"
    assert _held(world, "dan") == before and api.drives == []
    assert not _writes(world, "dan", world.wa.container)

    async with api.as_("mallory") as http:  # not Mallory's to answer
        r = await http.post(f"/api/invitations/received/{asked['invitation']['id']}/accept")
        assert r.status_code == 404
    async with api.as_("dan") as http:
        r = await http.get("/api/invitations/received")
        assert r.status_code == 200, r.text
        items = r.json()["items"]
        # Org-a's second invitation replaced the first: one per organization.
        assert [i["organization"]["name"] for i in items] == ["ORG-A"]
        assert items[0]["level"] == "member" and items[0]["invited_by"]["id"] == "aadmin"
        r = await http.post(f"/api/invitations/received/{items[0]['id']}/accept")
        assert r.status_code == 200, r.text
        assert (await http.get("/api/invitations/received")).json()["items"] == []
    assert api.drives == ["dan"]
    assert await MEMBERSHIPS.level_of("dan", world.wa.container) == "member"
    assert await MEMBERSHIPS.level_of("dan", world.wb.container) == "viewer"
    assert not _writes(world, "dan", world.wb.container)


@pytest.mark.asyncio
async def test_a_declined_invitation_gives_nothing(api) -> None:
    world = api.nexus
    before = _held(world, "dan")
    async with api.as_("mallory") as http:
        r = await http.post(
            "/api/workspaces/ws-a/members/invite",
            json={"email": "dan@example.com", "level": "member"},
        )
        invitation = r.json()["invitation"]["id"]
    async with api.as_("dan") as http:
        r = await http.post(f"/api/invitations/received/{invitation}/decline")
        assert r.status_code == 200, r.text
        r = await http.post(f"/api/invitations/received/{invitation}/accept")
        assert r.status_code == 404
    assert _held(world, "dan") == before and api.drives == []


@pytest.mark.asyncio
async def test_a_workspace_in_no_organization_is_given_only_to_one_of_its_people(api) -> None:
    """A workspace in no organization is its own (#905): its admin cannot make Dan, who
    does not work there, its owner (an admin of it) without asking him; Carol, who
    works there, may be made one."""
    world = api.nexus
    before = _held(world, "dan")
    async with api.as_("mallory") as http:
        refused = await http.patch("/api/workspaces/ws-solo", json={"owner_id": "dan"})
        assert refused.status_code == 400, refused.text
        made = await http.patch("/api/workspaces/ws-solo", json={"owner_id": "carol"})
        assert made.status_code == 200, made.text
    assert _held(world, "dan") == before
    assert await MEMBERSHIPS.role_at("carol", world.solo.container) == "admin"


# -- Users › Role, the editor of main's df640e217 and a240dad60 (#904 round 3) ------------


@pytest.fixture
def roles_api(api):
    """``api``, with the IAM admin service the Role changes go through (its audit kept
    in memory) and following group changes as Nexus does."""
    from naas_abi.apps.nexus.apps.api.app.services.iam_admin import runtime
    from naas_abi.apps.nexus.apps.api.app.services.iam_admin.adapters.secondary.engine import (
        EngineIamGateway,
    )
    from naas_abi.apps.nexus.apps.api.app.services.iam_admin.service import IamAdminService
    from naas_abi.apps.nexus.apps.api.app.services.iam_admin.testing import MemoryAudit

    audit = MemoryAudit()
    previous = runtime.configure(
        lambda: IamAdminService(EngineIamGateway(), audit, follow_group=runtime.follow_group)
    )
    yield api
    runtime.configure(previous)


def _levels(world, top: str):
    from naas_abi.apps.nexus.apps.api.app.services.iam.levels import LEVELS

    with as_service_account("api"):
        return LEVELS.of(world.iam, top)


def _models(world):
    from naas_abi.apps.nexus.apps.api.app.services.iam.levels import LEVELS

    with as_service_account("api"):
        return LEVELS.get(world.iam)


def _a_policy_at(world, user: str, container: str) -> str:
    """A policy attached to ``user`` at ``container``: something they use there besides
    a level, so their Role may go without one."""
    with as_service_account("api"):
        policy = world.iam.create_policy(
            f"Reports {user}",
            {
                "version": "2026-10-13",
                "statements": [
                    {
                        "effect": "Allow",
                        "actions": ["nexus:UseFeature"],
                        "resources": ["${scope}/nexus:feature/chat"],
                    }
                ],
            },
        )
        world.iam.attach_policy(policy.id, world.principal(user), container)
    return str(policy.id)


@pytest.mark.asyncio
async def test_a_role_offers_and_reads_the_level_of_its_organization(roles_api) -> None:
    api = roles_api
    """A workspace's or an organization's Role offers that organization's level groups,
    and reads the level from them; the platform's model groups are never a level (#905)."""
    world = api.nexus
    org_a, models = _levels(world, ORG_A), _models(world)
    async with api.as_("aadmin") as http:
        options = (await http.get("/api/workspaces/ws-a/members/role-options")).json()
        held = (await http.get("/api/workspaces/ws-a/members/bob/roles")).json()
        at_org = (await http.get("/api/organizations/org-a/members/bob/roles")).json()
    offered = {o["id"]: o.get("level") for o in options["groups"] if o["kind"] == "level"}
    assert offered == {org_a.members: "member", org_a.viewers: "viewer"}
    assert {o["id"] for o in options["groups"]}.isdisjoint({models.members, models.viewers})
    assert org_a.members in held["groups"] and org_a.members in at_org["groups"]
    assert not {models.members, models.viewers} & {*held["groups"], *at_org["groups"]}


@pytest.mark.asyncio
async def test_a_level_changed_in_a_workspaces_role_is_its_organizations_alone(roles_api) -> None:
    api = roles_api
    """Mallory, admin of ws-a, makes Bob a Viewer through his Role in ws-a: his level in
    org-a changes, org-b's level groups do not, the platform's model groups follow."""
    world = api.nexus
    org_a, org_b, models = _levels(world, ORG_A), _levels(world, ORG_B), _models(world)
    bob = world.principal("bob")
    org_b_before = (_members(world, org_b.members), _members(world, org_b.viewers))
    async with api.as_("mallory") as http:
        held = (await http.get("/api/workspaces/ws-a/members/bob/roles")).json()
        wanted = [g for g in held["groups"] if g != org_a.members] + [org_a.viewers]
        r = await http.put(
            "/api/workspaces/ws-a/members/bob/roles",
            json={"groups": wanted, "policies": held["policies"]},
        )
    assert r.status_code == 200, r.text
    groups, _ = _held(world, "bob")
    assert org_a.viewers in groups and org_a.members not in groups
    assert (_members(world, org_b.members), _members(world, org_b.viewers)) == org_b_before
    assert await MEMBERSHIPS.level_of("bob", world.wa.container) == "viewer"
    assert await MEMBERSHIPS.level_of("bob", world.wb.container) == "viewer"
    assert models.viewers in groups and models.members not in groups
    assert bob in _members(world, org_a.viewers)


@pytest.mark.asyncio
async def test_a_level_cleared_in_a_workspaces_role_is_left(roles_api) -> None:
    api = roles_api
    """Carol keeps a policy in ws-a and Mallory clears her level there: she leaves
    org-a's level group for real, keeps org-b's, and the platform's model groups follow
    the level she still has (Member in org-b)."""
    world = api.nexus
    org_a, org_b, models = _levels(world, ORG_A), _levels(world, ORG_B), _models(world)
    policy = _a_policy_at(world, "carol", world.wa.container)
    async with api.as_("mallory") as http:
        held = (await http.get("/api/workspaces/ws-a/members/carol/roles")).json()
        wanted = [g for g in held["groups"] if g not in (org_a.members, org_a.viewers)]
        r = await http.put(
            "/api/workspaces/ws-a/members/carol/roles",
            json={"groups": wanted, "policies": held["policies"]},
        )
        after = (await http.get("/api/workspaces/ws-a/members/carol/roles")).json()
    assert r.status_code == 200, r.text
    assert policy in held["policies"]
    groups, _ = _held(world, "carol")
    assert not {org_a.members, org_a.viewers} & groups
    assert not {org_a.members, org_a.viewers} & set(after["groups"])
    assert await MEMBERSHIPS.level_of("carol", world.wa.container) is None
    assert org_b.members in groups
    assert models.members in groups


@pytest.mark.asyncio
async def test_a_level_changed_in_an_organizations_role_is_its_own_alone(roles_api) -> None:
    api = roles_api
    """An org-a admin makes Carol a Viewer through her Role in org-a: org-b's level
    groups do not change."""
    world = api.nexus
    org_a, org_b = _levels(world, ORG_A), _levels(world, ORG_B)
    org_b_before = (_members(world, org_b.members), _members(world, org_b.viewers))
    async with api.as_("aadmin") as http:
        held = (await http.get("/api/organizations/org-a/members/carol/roles")).json()
        wanted = [g for g in held["groups"] if g != org_a.members] + [org_a.viewers]
        r = await http.put(
            "/api/organizations/org-a/members/carol/roles",
            json={"groups": wanted, "policies": held["policies"]},
        )
    assert r.status_code == 200, r.text
    groups, _ = _held(world, "carol")
    assert org_a.viewers in groups and org_a.members not in groups
    assert (_members(world, org_b.members), _members(world, org_b.viewers)) == org_b_before
    assert await MEMBERSHIPS.level_of("carol", world.wb.container) == "member"


def _members(world, group_id: str) -> set[str]:
    with as_service_account("api"):
        return set(world.iam.list_group_members(group_id))


@pytest.mark.asyncio
async def test_an_organizations_role_is_only_for_its_people(roles_api) -> None:
    """Bn1 (#905), the Role editor of main: an org-a admin cannot put Dan, who works in
    org-b only, into org-a through his Role there (no invitation, no consent). Reading
    and changing it answer 404 as for anyone not of the organization; IAM is unchanged."""
    api = roles_api
    world = api.nexus
    org_a = _levels(world, ORG_A)
    before = _held(world, "dan")
    async with api.as_("aadmin") as http:
        options = (await http.get("/api/organizations/org-a/members/role-options")).json()
        ids = {o["kind"]: o["id"] for o in options["groups"] if o["kind"] in ("own", "admins")}
        ws_a = world.wa.members_group_id
        read = await http.get("/api/organizations/org-a/members/dan/roles")
        for groups in (
            [org_a.members, str(ws_a)],
            [org_a.members, ids["own"], ids["admins"]],
        ):
            r = await http.put(
                "/api/organizations/org-a/members/dan/roles",
                json={"groups": groups, "policies": []},
            )
            assert r.status_code == 404, r.text
    assert read.status_code == 404, read.text
    assert _held(world, "dan") == before
    assert not await MEMBERSHIPS.belongs_to("dan", ORG_A)


@pytest.mark.asyncio
async def test_the_people_service_changes_access_for_the_organizations_people_alone(
    roles_api,
) -> None:
    """Bn1 (#905): ``change_access`` refuses someone who does not belong to the
    organization, whoever calls it; they are asked through an invitation instead."""
    from naas_abi.apps.nexus.apps.api.app.services.people import runtime as people_runtime
    from naas_abi.apps.nexus.apps.api.app.services.people.port import (
        NotOfOrganizationError,
        WorkspaceAccess,
    )

    world = roles_api.nexus
    before = _held(world, "dan")
    with pytest.raises(NotOfOrganizationError):
        await people_runtime.RUNTIME.service(None).change_access(
            user_id="dan",
            organization_id="org-a",
            by=SimpleNamespace(id="aadmin"),
            level="member",
            org_admin=True,
            workspaces=[WorkspaceAccess(id="ws-a", admin=False)],
            among=["ws-a", "ws-a2"],
        )
    assert _held(world, "dan") == before

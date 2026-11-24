"""Levels are each organization's, and an existing account joins an organization
only once it accepts (#905, finding B1 and Bn1 of the security audit #904).

A real IAM and Nexus's tables (SQLite), two organizations that do not trust each
other: org-a (workspace ws-a, administered by Mallory) and org-b (workspace ws-b).
Bob works in both: a Member of nothing in org-b, a Viewer there. Carol is a Member
in both. Whatever an admin of org-a does (invite with a level or as an admin,
change a level, demote), what Bob and Carol may do in org-b stays as it was."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import pytest_asyncio
from naas_abi.apps.nexus.apps.api.app.models import (
    OrganizationModel,
    UserModel,
    WorkspaceModel,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.levels import LEVELS
from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS
from naas_abi.apps.nexus.apps.api.app.services.iam.names import nexus_resource, org_container
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.people.adapters.secondary.engine import (
    EngineAccessGateway,
)
from naas_abi.apps.nexus.apps.api.app.services.people.adapters.secondary.engine_test import Idp
from naas_abi.apps.nexus.apps.api.app.services.people.adapters.secondary.postgres import (
    PeopleSecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.people.port import (
    Grant,
    GrantNotHeldError,
    InvitationStatus,
    WorkspaceAccess,
)
from naas_abi.apps.nexus.apps.api.app.services.people.service import PeopleService
from naas_abi.apps.nexus.apps.api.app.services.people.service_test import NOW, Mailer
from naas_abi_core.engine.call_context import as_service_account, use_call_context
from naas_abi_core.services.iam.IAMPorts import IAMNotFoundError, PermissionDeniedError

ORG_A, ORG_B = org_container("org-a"), org_container("org-b")
PEOPLE = ("bob", "carol", "dan", "mallory", "aadmin", "badmin")


def _by(user: str):
    return SimpleNamespace(id=user, name=user.title())


@pytest.fixture
def world():
    nexus = NexusIam(features_with_roles=False)
    with nexus.installed():
        nexus.grouped_org("org-a", "Org A")
        nexus.grouped_org("org-b", "Org B")
        nexus.wa = nexus.grouped_workspace("org-a", "ws-a", "Alpha")  # type: ignore[attr-defined]
        nexus.wa2 = nexus.grouped_workspace("org-a", "ws-a2", "Alpha 2")  # type: ignore[attr-defined]
        nexus.wb = nexus.grouped_workspace("org-b", "ws-b", "Beta")  # type: ignore[attr-defined]
        for person in PEOPLE:
            nexus.user(person)
        yield nexus


@pytest_asyncio.fixture
async def people(world, nexus_db):
    async with nexus_db() as db:
        for user in PEOPLE:
            db.add(
                UserModel(
                    id=user,
                    email=f"{user}@example.com",
                    name=user.title(),
                    status="active",
                    created_at=NOW,
                    updated_at=NOW,
                )
            )
        for org in ("org-a", "org-b"):
            db.add(OrganizationModel(id=org, name=org, slug=org, owner_id=f"{org[-1]}admin"))
        await db.flush()
        for ws, org in (("ws-a", "org-a"), ("ws-a2", "org-a"), ("ws-b", "org-b")):
            db.add(
                WorkspaceModel(
                    id=ws,
                    name=ws,
                    slug=ws,
                    owner_id=f"{org[-1]}admin",
                    organization_id=org,
                    created_at=NOW,
                    updated_at=NOW,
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
    sessions = []

    async def open_service() -> PeopleService:
        db = nexus_db()
        sessions.append(db)
        return PeopleService(
            PeopleSecondaryAdapterPostgres(await db.__aenter__()),
            Idp(),
            EngineAccessGateway(lambda: world.iam),
            Mailer(),
            clock=lambda: NOW,
        )

    yield SimpleNamespace(open=open_service, nexus=world)
    for db in sessions:
        await db.__aexit__(None, None, None)


def _writes(world, user: str, container: str) -> bool:
    """Whether ``user`` may write a file in the workspace ``container``, as Nexus
    asks (``api`` on their behalf)."""
    with use_call_context(NexusIam.context(user)):
        return world.iam.authorize(
            "nexus:PutFile", nexus_resource("file", container=container, id=["notes.md"])
        ).allowed


def _held(world, user: str) -> tuple[set[str], set[tuple[str, str | None]]]:
    """Everything IAM holds for ``user``: their groups and their own attachments."""
    principal = world.principal(user)
    with as_service_account("api"):
        groups = {str(g.id) for g in world.iam.list_principal_groups(principal)}
        attached = {
            (a.policy_id, a.scope) for a in world.iam.list_attachments(principal_id=principal)
        }
    return groups, attached


@pytest.mark.asyncio
async def test_the_world_bob_writes_in_org_a_and_only_reads_in_org_b(people):
    world = people.nexus
    assert _writes(world, "bob", world.wa.container)
    assert not _writes(world, "bob", world.wb.container)
    assert await MEMBERSHIPS.level_of("bob", world.wb.container) == "viewer"
    assert await MEMBERSHIPS.level_of("bob", world.wa.container) == "member"


@pytest.mark.asyncio
async def test_an_org_a_invite_with_a_level_or_as_admin_leaves_org_b_as_it_was(people):
    world = people.nexus
    service = await people.open()
    for by, grant in (
        ("mallory", Grant("org-a", level="member", workspaces=(WorkspaceAccess("ws-a2", True),))),
        ("aadmin", Grant("org-a", level="member", org_admin=True)),
    ):
        result = await service.create_or_link(
            email="bob@example.com", name=None, provider=None, grant=grant, by=_by(by)
        )
        # Bob works in org-a already: the grant is his at once, in org-a.
        assert result.pending is None
        assert not _writes(world, "bob", world.wb.container), by
        assert await MEMBERSHIPS.level_of("bob", world.wb.container) == "viewer", by


@pytest.mark.asyncio
async def test_an_org_a_level_change_leaves_org_b_as_it_was(people):
    world = people.nexus
    service = await people.open()
    await service.set_level(
        user_id="bob", level="member", by=_by("mallory"), container=world.wa.container
    )
    assert not _writes(world, "bob", world.wb.container)
    assert await MEMBERSHIPS.level_of("bob", world.wb.container) == "viewer"


@pytest.mark.asyncio
async def test_a_demotion_from_org_a_leaves_the_level_in_org_b(people):
    world = people.nexus
    service = await people.open()
    await service.set_level(
        user_id="carol", level="viewer", by=_by("mallory"), container=world.wa.container
    )
    assert not _writes(world, "carol", world.wa.container)
    assert _writes(world, "carol", world.wb.container)
    assert await MEMBERSHIPS.level_of("carol", world.wb.container) == "member"


@pytest.mark.asyncio
async def test_no_admin_of_org_a_moves_anyone_in_the_levels_of_org_b(people):
    """Named in org-b (``container`` there, or the group of org-b straight in IAM),
    the change is refused to Mallory and to org-a's admin, whatever the path."""
    world = people.nexus
    service = await people.open()
    for writer in ("mallory", "aadmin"):
        with pytest.raises(GrantNotHeldError):
            await service.set_level(
                user_id="bob", level="member", by=_by(writer), container=world.wb.container
            )
        with pytest.raises(GrantNotHeldError):
            await service.set_level(
                user_id="carol", level="viewer", by=_by(writer), container=world.wb.container
            )
        org_b = LEVELS.of(world.iam, ORG_B)
        with use_call_context(NexusIam.context(writer)):
            with pytest.raises((PermissionDeniedError, IAMNotFoundError)):
                world.iam.add_group_member(org_b.members, world.principal("bob"))
            with pytest.raises((PermissionDeniedError, IAMNotFoundError)):
                world.iam.remove_group_member(org_b.members, world.principal("carol"))
    assert not _writes(world, "bob", world.wb.container)
    assert _writes(world, "carol", world.wb.container)
    # Org-b's own admin may.
    await service.set_level(
        user_id="bob", level="member", by=_by("badmin"), container=world.wb.container
    )
    assert _writes(world, "bob", world.wb.container)


@pytest.mark.asyncio
async def test_an_existing_account_is_given_nothing_in_iam_until_it_accepts(people):
    """Dan works in org-b only. Mallory invites him to ws-a as a Member and its admin:
    IAM holds exactly what it held for him before, and nothing reaches ws-a, until he
    accepts; then he is a Member of ws-a and its admin, and still a Viewer in org-b."""
    world = people.nexus
    service = await people.open()
    before = _held(world, "dan")

    result = await service.create_or_link(
        email="dan@example.com",
        name=None,
        provider=None,
        grant=Grant("org-a", level="member", workspaces=(WorkspaceAccess("ws-a", True),)),
        by=_by("mallory"),
        organization_id="org-a",
        profile={"job_title": "Spy"},
    )

    assert result.pending is not None and result.pending.status == InvitationStatus.PENDING
    assert _held(world, "dan") == before
    assert not _writes(world, "dan", world.wa.container)
    assert await MEMBERSHIPS.roles_of("dan") == {world.wb.container: "viewer"}

    await service.accept(invitation_id=result.pending.id, by=_by("dan"))

    assert _writes(world, "dan", world.wa.container)
    assert await MEMBERSHIPS.roles_of("dan") == {
        world.wa.container: "admin",
        world.wb.container: "viewer",
    }
    assert not _writes(world, "dan", world.wb.container)


@pytest.mark.asyncio
async def test_a_declined_invitation_gives_nothing(people):
    world = people.nexus
    service = await people.open()
    before = _held(world, "dan")
    result = await service.add_existing(
        user_id="dan",
        grant=Grant("org-a", level="member", workspaces=(WorkspaceAccess("ws-a"),)),
        by=_by("mallory"),
    )
    assert result.pending is not None
    await service.decline(invitation_id=result.pending.id, by=_by("dan"))
    assert _held(world, "dan") == before
    assert await service.invitations(by=_by("dan")) == []


@pytest.mark.asyncio
async def test_an_invitation_to_an_organization_does_not_go_with_one_of_its_workspaces(
    people, nexus_db
):
    """The row names a workspace only when the invitation is to a workspace in no
    organization: deleting one workspace of an organization's invitation (its rows
    cascade) never deletes an invitation that is also for the organization and its
    other workspaces (#905, review)."""
    from naas_abi.apps.nexus.apps.api.app.models import MembershipInvitationModel

    service = await people.open()
    result = await service.add_existing(
        user_id="dan",
        grant=Grant(
            "org-a", level="member", workspaces=(WorkspaceAccess("ws-a"), WorkspaceAccess("ws-a2"))
        ),
        by=_by("mallory"),
    )
    assert result.pending is not None
    async with nexus_db() as db:
        row = await db.get(MembershipInvitationModel, result.pending.id)
        assert row is not None
        assert (row.organization_id, row.workspace_id, row.top) == ("org-a", None, ORG_A)

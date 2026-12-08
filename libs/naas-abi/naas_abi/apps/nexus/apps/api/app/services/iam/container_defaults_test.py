"""Each organization and workspace has its access policy and default groups
(``container_defaults``): made with it, kept in step with its roles, forgotten with
it, and given once to those that predate them, nobody gaining or losing access.

The real services and a SQLite database, with a real IAM: nothing about who may do
what is mocked."""

from __future__ import annotations

import json
from datetime import datetime

import pytest
from naas_abi.apps.nexus.apps.api.app.models import UserModel
from naas_abi.apps.nexus.apps.api.app.services.iam import container_defaults
from naas_abi.apps.nexus.apps.api.app.services.iam import policy_tree_test as previous
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import (
    CONTAINER_DEFAULTS,
    NOTHING_SID,
    SqlDefaultsStore,
    org_offer_id,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.levels import LEVELS
from naas_abi.apps.nexus.apps.api.app.services.iam.membership_routes_test import (  # noqa: F401
    api,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS
from naas_abi.apps.nexus.apps.api.app.services.iam.names import (
    org_below,
    org_container,
    workspace_container,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.policy_tree_test import (  # noqa: F401
    _remote_agents,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.organizations.adapters.secondary.postgres import (  # noqa: E501
    OrganizationSecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.organizations.service import (
    OrganizationHasWorkspacesError,
    OrganizationService,
)
from naas_abi.apps.nexus.apps.api.app.services.workspaces.adapters.secondary.postgres import (  # noqa: E501
    WorkspaceSecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.workspaces.port import WorkspaceCreateInput
from naas_abi.apps.nexus.apps.api.app.services.workspaces.service import WorkspaceService
from naas_abi_core.engine.call_context import as_service_account, use_call_context
from naas_abi_core.services.iam import module_scopes, roles
from naas_abi_core.services.iam.IAMPorts import IAMNotFoundError, PermissionDeniedError
from naas_abi_core.services.iam.names import MY_CONTAINERS_SCOPE, PLATFORM

NOW = datetime(2026, 1, 1)
USE = "module:UseAgent"


def _forget_all() -> None:
    """What this process remembers of the records, as a new process would start."""
    CONTAINER_DEFAULTS._known.clear()
    CONTAINER_DEFAULTS._missing.clear()


@pytest.fixture(autouse=True)
def _fresh_defaults():
    _forget_all()
    CONTAINER_DEFAULTS.session_factory = None
    yield
    _forget_all()
    CONTAINER_DEFAULTS.session_factory = None


@pytest.fixture
def world():
    nexus = NexusIam(features_with_roles=False)
    with nexus.installed():
        yield nexus


def _agent(container: str, name: str) -> str:
    return module_scopes.scope_resource("agent", "people", name, container=container)


def _agents(*names: str) -> dict:
    return {
        "version": "2026-10-13",
        "statements": [
            {
                "effect": "Allow",
                "actions": [USE],
                "resources": [f"${{scope}}/module:agent/people/{n}" for n in names],
            }
        ],
    }


def _widen_org(nexus: NexusIam, record, document: dict) -> None:
    """What an organization may use ("<O> access", the platform's) and offers its workspaces
    ("<O> offer", under it): ``document`` in both, as the caller."""
    for policy_id in filter(None, (record.access_policy_id, record.offer_policy_id)):
        policy = nexus.iam.get_policy(policy_id)
        nexus.iam.update_policy(policy_id, expected_revision=policy.revision, document=document)


def _uses(nexus: NexusIam, user: str, resource: str) -> bool:
    with use_call_context(NexusIam.context(user)):
        return nexus.iam.authorize(USE, resource).allowed


def _members(nexus: NexusIam, group_id: str) -> set[str]:
    with as_service_account("api"):
        principals = nexus.iam.list_group_members(group_id)
        return {nexus.iam.get_principal(p).subject for p in principals}


async def _users(db, *ids: str) -> None:
    for user_id in ids:
        db.add(
            UserModel(
                id=user_id,
                email=f"{user_id}@example.com",
                name=user_id.title(),
                created_at=NOW,
                updated_at=NOW,
            )
        )
    await db.flush()


async def _acme(nexus_db):
    """Olivia creates Acme, then Alpha in it, as the routes do."""
    async with nexus_db() as db:
        await _users(db, "olivia", "bob", "carol", "dave", "root")
        orgs = OrganizationService(adapter=OrganizationSecondaryAdapterPostgres(db=db))
        org = await orgs.create_organization(
            name="Acme", slug="acme", owner_id="olivia", now=NOW, org_id="acme"
        )
        workspaces = WorkspaceService(adapter=WorkspaceSecondaryAdapterPostgres(db=db))
        ws = await workspaces.create_workspace(
            WorkspaceCreateInput(
                name="Alpha", slug="alpha", owner_id="olivia", organization_id="acme", id="alpha"
            )
        )
        await db.commit()
        store = SqlDefaultsStore(db)
        return org, ws, await store.get(org_container("acme")), await store.get(ALPHA)


ALPHA = workspace_container("acme", "alpha")


# -- made with the container ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_new_organization_and_workspace_get_their_access_and_groups(world, nexus_db):
    _org, _ws, org_record, ws_record = await _acme(nexus_db)
    assert org_record is not None and ws_record is not None
    with as_service_account("api"):
        org_access = world.iam.get_policy(org_record.access_policy_id)
        org_offer = world.iam.get_policy(org_record.offer_policy_id)
        ws_access = world.iam.get_policy(ws_record.access_policy_id)
        org_groups = {g.id: g for g in world.iam.list_groups(scope=org_container("acme")).items}
        ws_groups = {
            g.id: g for g in world.iam.list_groups(scope=ALPHA).items if g.owner_scope == ALPHA
        }
        org_admins_hold = world.iam.list_attachments(principal_id=org_record.admins_group_id)
        ws_admins_hold = world.iam.list_attachments(principal_id=ws_record.admins_group_id)
        people_hold = world.iam.list_attachments(principal_id=org_record.members_group_id)
        workspace_hold = world.iam.list_attachments(principal_id=ws_record.members_group_id)
    levels = LEVELS.get(world.iam)
    # "<O> access": the platform's, allowing nothing yet.
    assert (org_access.name, org_access.owner_scope) == ("Acme access", PLATFORM)
    assert [s.sid for s in org_access.document.statements] == [NOTHING_SID]
    # "<O> offer": the organization's, under it (ADR 20261208_organization_offer_layer).
    assert (org_offer.name, org_offer.owner_scope, org_offer.parent_id) == (
        "Acme offer",
        org_container("acme"),
        org_access.id,
    )
    # "<W> access": the workspace's, a sub-policy of the organization's offer.
    assert (ws_access.name, ws_access.owner_scope, ws_access.parent_id) == (
        "Alpha access",
        ALPHA,
        org_offer.id,
    )
    # #1585: "<O> people" and "<W> workspace" (membership groups), and the admins.
    assert {g.name for g in org_groups.values()} == {"Acme people", "Acme admins"}
    assert {g.name for g in ws_groups.values()} == {"Alpha workspace", "Alpha admins"}
    assert org_groups[org_record.members_group_id].membership_of == org_container("acme")
    assert ws_groups[ws_record.members_group_id].membership_of == ALPHA
    assert ws_groups[ws_record.admins_group_id].membership_of == ALPHA
    below = org_below("acme")
    # (IAM's companion of the role below the organization, builtin.platform.member, aside.)
    assert sorted(
        (a.policy_id, a.scope)
        for a in org_admins_hold
        if not a.policy_id.startswith("builtin.platform.")
    ) == sorted(
        [
            (org_offer.id, below),
            (roles.ADMIN, org_container("acme")),
            (roles.ADMIN, below),
        ]
    )
    # "<O> people" sees O: "Organization view" there and as O's bound.
    assert sorted((a.policy_id, a.scope) for a in people_hold) == sorted(
        [(levels.org_view, MY_CONTAINERS_SCOPE), (levels.org_view, org_container("acme"))]
    )
    # W's bound: "<W> workspace" holds "<W> access" at W.
    assert [(a.policy_id, a.scope) for a in workspace_hold] == [(ws_access.id, ALPHA)]
    assert sorted((a.policy_id, a.scope) for a in ws_admins_hold) == sorted(
        [
            (roles.ADMIN, MY_CONTAINERS_SCOPE),
            (levels.workspace_admin_access, MY_CONTAINERS_SCOPE),
        ]
    )
    # The creator, admin of both (owner is no longer assigned).
    assert _members(world, org_record.admins_group_id) == {"olivia"}
    assert _members(world, org_record.members_group_id) == {"olivia"}
    assert _members(world, ws_record.members_group_id) == {"olivia"}
    assert _members(world, ws_record.admins_group_id) == {"olivia"}


@pytest.mark.asyncio
async def test_the_groups_are_the_memberships(world, nexus_db):
    _org, _ws, org_record, ws_record = await _acme(nexus_db)
    await MEMBERSHIPS.grant("bob", "owner", ALPHA)
    await MEMBERSHIPS.grant("carol", "admin", ALPHA)
    await MEMBERSHIPS.grant("dave", "member", ALPHA)
    assert _members(world, ws_record.members_group_id) == {"olivia", "bob", "carol", "dave"}
    assert _members(world, ws_record.admins_group_id) == {"olivia", "bob", "carol"}
    # A role change, and a role taken.
    await MEMBERSHIPS.grant("carol", "member", ALPHA)
    await MEMBERSHIPS.revoke("dave", ALPHA)
    assert _members(world, ws_record.members_group_id) == {"olivia", "bob", "carol"}
    assert _members(world, ws_record.admins_group_id) == {"olivia", "bob"}
    # The organization's follow its own roles, not its workspaces'.
    assert _members(world, org_record.members_group_id) == {"olivia"}
    await MEMBERSHIPS.grant("dave", "viewer", org_container("acme"))
    assert _members(world, org_record.members_group_id) == {"olivia", "dave"}
    assert _members(world, org_record.admins_group_id) == {"olivia"}


@pytest.mark.asyncio
async def test_a_role_changed_in_another_process_is_followed_from_the_database(world, nexus_db):
    _org, _ws, _org_record, ws_record = await _acme(nexus_db)
    _forget_all()  # this process never saw Alpha made
    CONTAINER_DEFAULTS.session_factory = nexus_db
    await MEMBERSHIPS.grant("bob", "admin", ALPHA)
    assert "bob" in _members(world, ws_record.admins_group_id)


# -- the ceiling ----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_new_workspace_exposes_nothing_until_widened_and_narrows_below_it(world, nexus_db):
    """Zero trust: nothing until the platform admin widens Acme and whoever holds
    more widens Alpha. A member policy made in Alpha is a sub-policy of its access:
    narrowing Alpha narrows it at once."""
    _org, _ws, org_record, ws_record = await _acme(nexus_db)
    await MEMBERSHIPS.grant("bob", "owner", ALPHA)
    await MEMBERSHIPS.grant("dave", "member", ALPHA)
    assert not _uses(world, "olivia", _agent(ALPHA, "recruiter"))
    assert not _uses(world, "bob", _agent(ALPHA, "recruiter"))
    world.platform_admin("root")
    with use_call_context(NexusIam.context("root")):
        _widen_org(world, org_record, _agents("recruiter", "scout", "coach"))
    # Olivia, an admin of Acme, uses what Acme may in every workspace of it.
    assert _uses(world, "olivia", _agent(ALPHA, "coach"))
    assert not _uses(world, "bob", _agent(ALPHA, "recruiter"))
    # Pricer is outside Acme's: naming it in Alpha's is refused, never a silent no-op.
    with use_call_context(NexusIam.context("olivia")), pytest.raises(ValueError, match="pricer"):
        world.iam.update_policy(
            ws_record.access_policy_id,
            expected_revision=1,
            document=_agents("recruiter", "scout", "pricer"),
        )
    # Olivia makes Alpha expose two of them: its owners and admins use those.
    with use_call_context(NexusIam.context("olivia")):
        world.iam.update_policy(
            ws_record.access_policy_id,
            expected_revision=1,
            document=_agents("recruiter", "scout"),
        )
    assert _uses(world, "bob", _agent(ALPHA, "recruiter"))
    assert not _uses(world, "bob", _agent(ALPHA, "coach"))
    assert not _uses(world, "bob", _agent(ALPHA, "pricer"))
    # Bob makes "Alpha minimal" under Alpha's access, and gives it to Dave.
    with use_call_context(NexusIam.context("bob")):
        minimal = world.iam.create_policy(
            "Alpha minimal", _agents("*"), scope=ALPHA, parent=ws_record.access_policy_id
        )
        world.iam.attach_policy(minimal.id, world.principal("dave"), ALPHA)
    assert _uses(world, "dave", _agent(ALPHA, "scout"))
    # Bob hides Scout from Alpha: Dave loses it at once, and so does Bob.
    with use_call_context(NexusIam.context("bob")):
        world.iam.update_policy(
            ws_record.access_policy_id, expected_revision=2, document=_agents("recruiter")
        )
    assert not _uses(world, "dave", _agent(ALPHA, "scout"))
    assert _uses(world, "dave", _agent(ALPHA, "recruiter"))
    assert not _uses(world, "bob", _agent(ALPHA, "scout"))
    # Bob no longer holds Scout: he may not show it again. Olivia may.
    with use_call_context(NexusIam.context("bob")), pytest.raises(PermissionDeniedError):
        world.iam.update_policy(
            ws_record.access_policy_id,
            expected_revision=3,
            document=_agents("recruiter", "scout"),
        )
    with use_call_context(NexusIam.context("olivia")):
        world.iam.update_policy(
            ws_record.access_policy_id,
            expected_revision=3,
            document=_agents("recruiter", "scout"),
        )
    assert _uses(world, "dave", _agent(ALPHA, "scout"))
    # A plain member uses what Alpha offers (Member access within its bound, #1585),
    # nothing it does not.
    await MEMBERSHIPS.grant("carol", "member", ALPHA)
    assert _uses(world, "carol", _agent(ALPHA, "recruiter"))
    assert not _uses(world, "carol", _agent(ALPHA, "coach"))
    await MEMBERSHIPS.grant("carol", "viewer", ALPHA)
    assert not _uses(world, "carol", _agent(ALPHA, "recruiter"))


@pytest.mark.asyncio
async def test_a_workspace_admin_edits_its_access_within_the_organizations(world, nexus_db):
    """The builder of "<W> access" at W reads what may be granted within its parent,
    "<O> offer", which W's admins may neither read nor derive from."""
    _org, _ws, org_record, ws_record = await _acme(nexus_db)
    world.platform_admin("root")
    with use_call_context(NexusIam.context("root")):
        _widen_org(world, org_record, _agents("a", "b"))
        world.iam.update_policy(
            ws_record.access_policy_id, expected_revision=1, document=_agents("a", "b")
        )
    await MEMBERSHIPS.grant("carol", "admin", ALPHA)
    with use_call_context(NexusIam.context("carol")):
        offered = world.iam.grantable(ALPHA, parent=org_record.offer_policy_id)
        with pytest.raises(PermissionDeniedError):
            world.iam.grantable(ALPHA, parent=org_record.offer_policy_id, derive=True)
    agents = {r for c in offered for a in c.actions if a.action == USE for r in a.resources}
    assert agents == {"${scope}/module:agent/people/a", "${scope}/module:agent/people/b"}


async def _org_and_workspace(nexus_db, org_id: str, ws_id: str, owner: str):
    """``owner`` creates the organization, then a workspace in it, as the routes do;
    returns their records."""
    async with nexus_db() as db:
        orgs = OrganizationService(adapter=OrganizationSecondaryAdapterPostgres(db=db))
        await orgs.create_organization(
            name=org_id.title(), slug=org_id, owner_id=owner, now=NOW, org_id=org_id
        )
        workspaces = WorkspaceService(adapter=WorkspaceSecondaryAdapterPostgres(db=db))
        await workspaces.create_workspace(
            WorkspaceCreateInput(
                name=ws_id.title(), slug=ws_id, owner_id=owner, organization_id=org_id, id=ws_id
            )
        )
        await db.commit()
        store = SqlDefaultsStore(db)
        return (
            await store.get(org_container(org_id)),
            await store.get(workspace_container(org_id, ws_id)),
        )


def _turned_off(*names: str) -> dict:
    """A workspace's access after the upgrade: every agent of ``people`` but
    ``names``, turned off there (``TurnedOffAgents``)."""
    document = _agents("*")
    document["statements"].append(
        {
            "sid": "TurnedOffAgents",
            "effect": "Deny",
            "actions": [USE],
            "resources": [f"${{scope}}/module:agent/people/{n}" for n in names],
        }
    )
    return document


@pytest.mark.asyncio
async def test_an_agent_turned_off_in_a_workspace_is_still_granted_to_another_organization(
    world, nexus_db
):
    """#1519: the platform admin owns Alpha (in Acme), which turned Scout off, so
    holds that Deny there. Granting the agents of ``people`` to Globex, a new
    organization, is held where "Globex access" applies (below Globex), not in
    every container: Alpha's Deny does not stop it, and Scout stays off in Alpha.
    A Deny where it applies (Iota, in Initech: "Initech offer", held below it) still does."""
    async with nexus_db() as db:
        await _users(db, "root", "olivia", "bob")
    world.platform_admin("root")
    acme, alpha = await _org_and_workspace(nexus_db, "acme", "alpha", "root")
    await MEMBERSHIPS.grant("bob", "admin", ALPHA)
    with use_call_context(NexusIam.context("root")):
        _widen_org(world, acme, _agents("*"))
        world.iam.update_policy(
            alpha.access_policy_id, expected_revision=1, document=_turned_off("scout")
        )
    assert not _uses(world, "root", _agent(ALPHA, "scout"))
    globex, _gamma = await _org_and_workspace(nexus_db, "globex", "gamma", "olivia")
    gamma = workspace_container("globex", "gamma")
    with use_call_context(NexusIam.context("root")):
        _widen_org(world, globex, _agents("*"))
    # Globex's admins use every agent of people in its workspaces, Scout included.
    assert _uses(world, "olivia", _agent(gamma, "scout"))
    assert _uses(world, "olivia", _agent(gamma, "recruiter"))
    # Alpha still turns Scout off for whoever holds its access.
    assert not _uses(world, "bob", _agent(ALPHA, "scout"))
    assert _uses(world, "bob", _agent(ALPHA, "recruiter"))
    assert not _uses(world, "olivia", _agent(ALPHA, "recruiter"))
    # Where the policy applies, the Deny stops it: root owns Iota, of Initech.
    initech, iota = await _org_and_workspace(nexus_db, "initech", "iota", "root")
    with use_call_context(NexusIam.context("root")):
        world.iam.update_policy(
            iota.access_policy_id, expected_revision=1, document=_turned_off("scout")
        )
        # "Initech access", attached to nobody, is widened; "Initech offer", held below
        # Initech (by its admins), is not.
        world.iam.update_policy(
            initech.access_policy_id, expected_revision=1, document=_agents("*")
        )
        with pytest.raises(PermissionDeniedError, match="nexus:workspace/iota/module:agent"):
            world.iam.update_policy(
                initech.offer_policy_id, expected_revision=1, document=_agents("*")
            )


# -- forgotten with it ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_an_organization_with_workspaces_is_not_deleted(world, nexus_db):
    _org, _ws, org_record, ws_record = await _acme(nexus_db)
    async with nexus_db() as db:
        orgs = OrganizationService(adapter=OrganizationSecondaryAdapterPostgres(db=db))
        with pytest.raises(OrganizationHasWorkspacesError, match=r"Alpha \(alpha\)"):
            await orgs.delete_organization("acme")
        workspaces = WorkspaceService(adapter=WorkspaceSecondaryAdapterPostgres(db=db))
        assert await workspaces.delete_workspace("alpha")
        await db.commit()
        assert await SqlDefaultsStore(db).get(ALPHA) is None
    with as_service_account("api"):
        # The workspace's own went with its container; the org's access stays.
        with pytest.raises(IAMNotFoundError):
            world.iam.get_policy(ws_record.access_policy_id)
        assert world.iam.get_policy(org_record.access_policy_id)
    async with nexus_db() as db:
        orgs = OrganizationService(adapter=OrganizationSecondaryAdapterPostgres(db=db))
        assert await orgs.delete_organization("acme")
        await db.commit()
        assert await SqlDefaultsStore(db).get(org_container("acme")) is None
    with as_service_account("api"):
        with pytest.raises(IAMNotFoundError):
            world.iam.get_policy(org_record.access_policy_id)
        assert world.iam.container("nexus", "organization", "acme") is None


@pytest.mark.asyncio
async def test_the_delete_route_is_the_platform_admins_and_refuses_while_workspaces_remain(
    api,  # noqa: F811
    team,
):
    """#1585: deleting an organization is the platform admin's (owners of before
    included, nobody else); its workspaces are deleted by its admins first."""
    for person in ("owner", "admin", "member"):
        async with api(person) as http:
            assert (await http.delete("/api/organizations/org-1")).status_code == 403
    team.platform_admin("root")
    async with api("root") as http:
        refused = await http.delete("/api/organizations/org-1")
        assert refused.status_code == 409
        assert "WS (ws-1)" in refused.json()["detail"]
    async with api("admin") as http:  # an admin of org-1
        assert (await http.delete("/api/workspaces/ws-1")).status_code in (200, 204)
    async with api("root") as http:
        assert (await http.delete("/api/organizations/org-1")).status_code == 200
        assert (await http.delete("/api/organizations/org-1")).status_code in (403, 404)
    with as_service_account("api"):
        assert team.iam.container("nexus", "organization", "org-1") is None
    # The platform admin deletes one too (Bob is let create organizations: no user may).
    team.may_create_organizations("bob")
    async with api("bob") as http:
        made = await http.post("/api/organizations", json={"name": "Beta Corp", "slug": "beta"})
        assert made.status_code == 200, made.text
        beta = made.json()["id"]
    team.platform_admin("stranger")
    async with api("stranger") as http:
        assert (await http.delete(f"/api/organizations/{beta}")).status_code == 200


@pytest.mark.asyncio
async def test_a_new_organization_copies_the_offer_of_one_its_creator_may_read(
    api,  # noqa: F811
    team,
):
    """#1895: ``offer_from`` copies another organization's "<O> access" (a copy, never a
    child); one the creator may not read, or with none, is refused with nothing made."""
    team.may_create_organizations("admin")
    team.may_create_organizations("bob")
    async with api("admin") as http:
        made = await http.post("/api/organizations", json={"name": "Alpha", "slug": "alpha"})
        assert made.status_code == 200, made.text
        alpha = made.json()["id"]
    source_record = await container_defaults.CONTAINER_DEFAULTS.record_of(org_container(alpha))
    team.platform_admin("root")
    with use_call_context(NexusIam.context("root")):
        source = team.iam.get_policy(source_record.access_policy_id)
        team.iam.update_policy(
            source.id, expected_revision=source.revision, document=_agents("Pricer")
        )

    def body(slug: str, offer_from: str) -> dict:
        return {"name": slug.title(), "slug": slug, "offer_from": offer_from}

    async with api("bob") as http:  # no role in Alpha
        assert (await http.post("/api/organizations", json=body("beta", alpha))).status_code == 404
    async with api("admin") as http:
        # Unknown, and known but with no offer of its own (org-1 has no defaults here).
        for source_id in ("nowhere", "org-1"):
            refused = await http.post("/api/organizations", json=body("gamma", source_id))
            assert refused.status_code == 404, refused.text
        made = await http.post("/api/organizations", json=body("beta", alpha))
        assert made.status_code == 200, made.text
        beta = made.json()["id"]
    record = await container_defaults.CONTAINER_DEFAULTS.record_of(org_container(beta))
    with as_service_account("api"):
        copied = team.iam.get_policy(record.access_policy_id)
    assert copied.id != source.id and copied.parent_id is None
    assert copied.document.to_dict()["statements"] == _agents("Pricer")["statements"]


# -- the upgrade --------------------------------------------------------------------------


async def _check_upgrade(nexus, nexus_db) -> None:
    """A database the sets' move and the names' move made (``policy_tree_test``'s
    world), plus an organization and a workspace made after them: each organization
    keeps its "<O> access", each workspace's "<W> access" becomes its own with what
    its organization owned below it, the later ones get new ones, groups are made and
    filled, and every decision stays the same."""
    from naas_abi.apps.nexus.apps.api.app.models import OrganizationModel, WorkspaceModel

    with nexus.installed():
        subjects = previous._subjects(nexus)
        await previous._upgrade(nexus, nexus_db)
        # Made after the sets' move, before this version: no access policy of its own.
        async with nexus_db() as db:
            db.add(
                OrganizationModel(
                    id="org-late",
                    name="Late",
                    slug="late",
                    owner_id="alice",
                    created_at=NOW,
                    updated_at=NOW,
                )
            )
            await db.flush()
            db.add(
                WorkspaceModel(
                    id="ws-late",
                    name="Late W",
                    slug="late-w",
                    owner_id="alice",
                    organization_id="org-late",
                    created_at=NOW,
                    updated_at=NOW,
                )
            )
            await db.commit()
        late = workspace_container("org-late", "ws-late")
        with as_service_account("api"):
            nexus.iam.register_container("nexus", "organization", "org-late")
            nexus.iam.register_container(
                "nexus", "workspace", "ws-late", parent=org_container("org-late")
            )
        nexus.grant("bob", "admin", late)
        late_agent = _agent(late, "recruiter")
        assert not _uses(nexus, "bob", late_agent)
        before = previous._iam_decisions(nexus, subjects)
        async with nexus_db() as db:
            report = await container_defaults.migrate(db)
            records = {r.container: r for r in await SqlDefaultsStore(db).all()}
            assert await _recorded(db)
        nexus.iam.invalidate()
        after = previous._iam_decisions(nexus, subjects)
        assert {k: v for k, v in after.items() if before[k] != v} == {}
        assert not _uses(nexus, "bob", late_agent)
        assert not report.failed
        assert sorted(report.made) == sorted([org_container("org-late"), late])
        assert set(report.adopted) | set(report.made) == set(records)
        with as_service_account("engine"):
            for ws, org in previous.WORKSPACES.items():
                record = records[workspace_container(org, ws)]
                access = nexus.iam.get_policy(record.access_policy_id)
                assert access.owner_scope == record.container
                # What its organization (or the platform) owned below it is its own.
                for sub in nexus.iam.list_sub_policies(access.id):
                    assert sub.owner_scope.startswith(record.container)
                if org:
                    assert access.parent_id == org_offer_id(records[org_container(org)])
                # Held by no group: that would bound (or give) what the move kept.
                for group in (record.members_group_id, record.admins_group_id):
                    assert record.access_policy_id not in {
                        a.policy_id for a in nexus.iam.list_attachments(principal_id=group)
                    }
            # The later workspace's, made now, is its bound: "<W> workspace" holds it.
            made = records[late]
            assert [
                (a.policy_id, a.scope)
                for a in nexus.iam.list_attachments(principal_id=made.members_group_id)
            ] == [(made.access_policy_id, late)]
            assert nexus.iam.get_policy(made.access_policy_id).parent_id == org_offer_id(
                records[org_container("org-late")]
            )
            # The groups are made empty (#1585): the roles of before stay attachments
            # until the access move (#1587).
            alpha = records[workspace_container("org-1", "ws-a")]
            assert nexus.iam.list_group_members(alpha.members_group_id) == []
            assert nexus.iam.list_group_members(made.admins_group_id) == []
        # Again: nothing more.
        async with nexus_db() as db:
            again = await container_defaults.migrate(db)
        assert again.made == again.adopted == []


@pytest.mark.asyncio
async def test_the_upgrade_gives_each_its_defaults_and_nobody_gains_or_loses(nexus_db):
    await _check_upgrade(previous._world(), nexus_db)


@pytest.mark.asyncio
async def test_the_upgrade_on_the_sqlite_store(nexus_db, tmp_path):
    from naas_abi_core.services.iam.adapters.secondary.IAMStoreSQLite import IAMStoreSQLite

    await _check_upgrade(previous._world(IAMStoreSQLite(str(tmp_path / "iam.sqlite"))), nexus_db)


@pytest.mark.asyncio
async def test_a_turned_off_agent_of_a_module_not_loaded_is_denied_once_it_loads(
    nexus_db, monkeypatch
):
    """The move does not wait for a module the engine did not load: it sets the
    turned-off agent aside, and the first start that loads its class denies it in
    the workspace's access policy, under the scope the roster names it by."""
    from naas_abi.apps.nexus.apps.api.app.services.agents.remote.port import split_key
    from naas_abi.apps.nexus.apps.api.app.services.iam import policy_tree
    from naas_abi.apps.nexus.apps.api.app.services.iam.authz import ModuleScope
    from sqlalchemy import text

    unloaded = "acme.people.agents/Xavier"
    loaded = {"now": False}

    def resolver():
        def resolve(class_name, provider, *, strict=False):
            if class_name == unloaded:
                if not loaded["now"]:
                    if strict:
                        raise policy_tree.AgentNotLoaded(class_name)
                    return None
                return ModuleScope("agent", "acme.people", "X")
            module, name = split_key(class_name)
            return ModuleScope("agent", module, name)

        return resolve

    monkeypatch.setattr(policy_tree, "_agent_resolver", resolver)
    previous_database = previous._previous_database

    async def with_the_unloaded_agent(db) -> None:
        await previous_database(db)
        await db.execute(
            text(
                "INSERT INTO agent_configs (id, workspace_id, name, class_name, provider, "
                "is_default, enabled, created_at, updated_at) VALUES ('xavier', 'ws-b', "
                "'Xavier', :c, NULL, 0, 0, :at, :at)"
            ),
            {"c": unloaded, "at": NOW},
        )
        await db.commit()

    monkeypatch.setattr(previous, "_previous_database", with_the_unloaded_agent)

    async def deferred() -> list:
        async with nexus_db() as db:
            raw = (
                await db.execute(
                    text("SELECT report FROM iam_migrations WHERE name = :n"),
                    {"n": policy_tree.MIGRATION_NAME},
                )
            ).scalar()
        return json.loads(raw)[policy_tree.DEFERRED_KEY]

    nexus = previous._world()
    x_in_b = module_scopes.scope_resource(
        "agent", "acme.people", "X", container=workspace_container("org-1", "ws-b")
    )
    with nexus.installed():
        assert await previous._upgrade(nexus, nexus_db) is not None
        assert not policy_tree.pending()
        assert await deferred() == [{"workspace": "ws-b", "class_name": unloaded}]
        async with nexus_db() as db:
            await container_defaults.migrate(db)
        assert _uses(nexus, "dave", x_in_b)
        # Still not loaded: nothing denied, still set aside.
        async with nexus_db() as db:
            assert await policy_tree.deny_deferred_agents(db) == 0
        assert len(await deferred()) == 1
        loaded["now"] = True
        async with nexus_db() as db:
            assert await policy_tree.deny_deferred_agents(db) == 1
        nexus.iam.invalidate()
        assert await deferred() == []
        assert not _uses(nexus, "dave", x_in_b)
        # Again: nothing more.
        async with nexus_db() as db:
            assert await policy_tree.deny_deferred_agents(db) == 0


async def _recorded(db) -> bool:
    from naas_abi.apps.nexus.apps.api.app.services.iam.container_names import recorded

    return await recorded(db, container_defaults.MIGRATION_NAME)


# -- review: failures, idempotency, races ------------------------------------------------


async def _moves_recorded(nexus_db, *names: str) -> None:
    from sqlalchemy import text

    async with nexus_db() as db:
        await db.execute(
            text(
                "CREATE TABLE IF NOT EXISTS iam_migrations (name VARCHAR(128) PRIMARY KEY, "
                "applied_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP, report TEXT)"
            )
        )
        for name in names:
            await db.execute(
                text("INSERT INTO iam_migrations (name, report) VALUES (:n, '{}')"), {"n": name}
            )
        await db.commit()


async def _unrecorded_org(world, nexus_db, org_id: str = "acme") -> None:
    """An organization and a workspace with no record (made before this version)."""
    from naas_abi.apps.nexus.apps.api.app.models import OrganizationModel, WorkspaceModel

    async with nexus_db() as db:
        await _users(db, "olivia")
        db.add(OrganizationModel(id=org_id, name="Acme", slug=org_id, owner_id="olivia"))
        await db.flush()
        db.add(
            WorkspaceModel(
                id="alpha", name="Alpha", slug="alpha", owner_id="olivia", organization_id=org_id
            )
        )
        await db.commit()
    world.workspace(org_id, "alpha")


def _named(nexus: NexusIam, name: str) -> list:
    with as_service_account("engine"):
        return [p for p in nexus.iam._all_policies() if p.name == name]


def _groups_of(nexus: NexusIam, container: str) -> list[str]:
    with as_service_account("api"):
        return sorted(
            g.name
            for g in nexus.iam.list_groups(scope=container, limit=500).items
            if g.owner_scope == container and g.status != "deleted"
        )


@pytest.mark.asyncio
async def test_records_of_an_organization_are_forgotten_by_prefix_not_pattern(nexus_db):
    """``_`` and ``%`` in an id are characters, never wildcards."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import DefaultsRecord

    async with nexus_db() as db:
        store = SqlDefaultsStore(db)
        for org in ("my_org", "myXorg", "my%org"):
            await store.put(DefaultsRecord(org_container(org), "p", "m", "a"))
            await store.put(DefaultsRecord(workspace_container(org, "w"), "p", "m", "a"))
        await store.delete_within(org_container("my_org"))
        left = sorted(r.container for r in await store.all())
    assert left == sorted(
        [
            org_container("myXorg"),
            workspace_container("myXorg", "w"),
            org_container("my%org"),
            workspace_container("my%org", "w"),
        ]
    )


@pytest.mark.asyncio
async def test_a_failure_part_way_leaves_nothing_and_the_next_start_makes_it_once(
    world, nexus_db, monkeypatch
):
    await _unrecorded_org(world, nexus_db)
    await _moves_recorded(nexus_db, *container_defaults.MOVES)
    calls = {"n": 0}
    real = world.iam.create_group

    def failing(name, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("the store went away")
        return real(name, **kwargs)

    monkeypatch.setattr(world.iam, "create_group", failing)
    async with nexus_db() as db:
        report = await container_defaults.migrate(db)
        assert report.failed and not await _recorded(db)
    # The organization's attempt took back its "Acme access" and its first group.
    assert _named(world, "Acme access") == []
    assert _groups_of(world, org_container("acme")) == []
    monkeypatch.setattr(world.iam, "create_group", real)
    async with nexus_db() as db:
        report = await container_defaults.migrate(db)
        assert not report.failed and await _recorded(db)
    assert len(_named(world, "Acme access")) == 1 and len(_named(world, "Alpha access")) == 1
    assert _groups_of(world, ALPHA) == ["Alpha admins", "Alpha workspace"]


@pytest.mark.asyncio
async def test_what_a_start_made_and_did_not_record_is_found_again(world, nexus_db):
    """A start that stopped between IAM's writes and its record: the next one finds
    the policies and groups by name and makes none twice."""
    await _unrecorded_org(world, nexus_db)
    await _moves_recorded(nexus_db, *container_defaults.MOVES)
    with as_service_account("api"):
        container_defaults.plan_and_apply(
            world.iam, {"acme": "Acme"}, {"alpha": ("acme", "Alpha")}, {}
        )
    async with nexus_db() as db:
        report = await container_defaults.migrate(db)
        records = {r.container: r for r in await SqlDefaultsStore(db).all()}
    assert not report.failed
    assert len(_named(world, "Acme access")) == 1 and len(_named(world, "Alpha access")) == 1
    assert _groups_of(world, org_container("acme")) == ["Acme admins", "Acme people"]
    assert _groups_of(world, ALPHA) == ["Alpha admins", "Alpha workspace"]
    assert records[ALPHA].access_policy_id == _named(world, "Alpha access")[0].id


@pytest.mark.asyncio
async def test_nothing_is_made_while_a_move_is_not_recorded(world, nexus_db, monkeypatch):
    """The sets' move makes the access policies: before it, neither the start nor a
    route makes any (it would leave the move's to no one)."""
    from naas_abi.apps.nexus.apps.api.app.services.iam import policy_tree

    await _unrecorded_org(world, nexus_db)
    await _moves_recorded(nexus_db, "policy_tree_v1")
    async with nexus_db() as db:
        report = await container_defaults.migrate(db)
        assert report.made == [] and not await _recorded(db)
    assert _named(world, "Acme access") == []
    monkeypatch.setattr(policy_tree, "_pending", True)
    async with nexus_db() as db:
        await _users(db, "bob")
        orgs = OrganizationService(adapter=OrganizationSecondaryAdapterPostgres(db=db))
        await orgs.create_organization(
            name="Later", slug="later", owner_id="bob", now=NOW, org_id="later"
        )
        assert await SqlDefaultsStore(db).get(org_container("later")) is None
    assert _named(world, "Later access") == []


@pytest.mark.asyncio
async def test_a_failed_creation_leaves_no_access_policy(world, nexus_db, monkeypatch):
    real = world.iam.create_group

    def failing(name, **kwargs):
        if name.endswith("admins"):
            raise RuntimeError("the store went away")
        return real(name, **kwargs)

    monkeypatch.setattr(world.iam, "create_group", failing)
    async with nexus_db() as db:
        await _users(db, "olivia")
        orgs = OrganizationService(adapter=OrganizationSecondaryAdapterPostgres(db=db))
        with pytest.raises(RuntimeError):
            await orgs.create_organization(
                name="Acme", slug="acme", owner_id="olivia", now=NOW, org_id="acme"
            )
    assert _named(world, "Acme access") == []
    with as_service_account("api"):
        assert world.iam.container("nexus", "organization", "acme") is None


@pytest.mark.asyncio
async def test_an_organization_holding_a_container_in_iam_is_not_deleted(world, nexus_db):
    """A workspace IAM registers in it (made meanwhile, or a module's container)
    would go with it: refused, naming it."""
    await _acme(nexus_db)
    async with nexus_db() as db:
        workspaces = WorkspaceService(adapter=WorkspaceSecondaryAdapterPostgres(db=db))
        assert await workspaces.delete_workspace("alpha")
        await db.commit()
    stray = world.workspace("acme", "stray")  # in IAM, no row
    async with nexus_db() as db:
        orgs = OrganizationService(adapter=OrganizationSecondaryAdapterPostgres(db=db))
        with pytest.raises(OrganizationHasWorkspacesError, match="stray"):
            await orgs.delete_organization("acme")
    assert stray


@pytest.mark.asyncio
async def test_two_organizations_with_one_name_get_two_access_policies(world, nexus_db):
    """Names are not unique: an organization never adopts another's access policy,
    and widening one reaches nobody of the other."""
    async with nexus_db() as db:
        await _users(db, "olivia", "paul", "root")
        orgs = OrganizationService(adapter=OrganizationSecondaryAdapterPostgres(db=db))
        await orgs.create_organization(
            name="Acme", slug="acme-1", owner_id="olivia", now=NOW, org_id="acme-1"
        )
        await orgs.create_organization(
            name="Acme", slug="acme-2", owner_id="paul", now=NOW, org_id="acme-2"
        )
        await db.commit()
        store = SqlDefaultsStore(db)
        first = await store.get(org_container("acme-1"))
        second = await store.get(org_container("acme-2"))
    assert first.access_policy_id != second.access_policy_id
    world.workspace("acme-2", "w2")
    world.platform_admin("root")
    with use_call_context(NexusIam.context("root")):
        _widen_org(world, first, _agents("recruiter"))
    assert _uses(world, "olivia", _agent(workspace_container("acme-1", "w1"), "recruiter"))
    assert not _uses(world, "paul", _agent(workspace_container("acme-2", "w2"), "recruiter"))
    # An unrecorded one is found again for its own organization only.
    with as_service_account("api"):
        again = container_defaults.make_org(world.iam, "acme-2", "Acme")
    assert again.access_policy_id == second.access_policy_id


@pytest.mark.asyncio
async def test_a_workspace_of_an_organization_with_no_record_is_under_its_access(
    world, nexus_db, monkeypatch
):
    """Acme was made while the moves were pending (no record), the moves were
    recorded since, then Beta is made in it: Acme gets its defaults first, and
    Beta's access is a sub-policy of Acme's, so narrowing Acme narrows Beta."""
    from naas_abi.apps.nexus.apps.api.app.services.iam import policy_tree

    beta = workspace_container("acme", "beta")
    monkeypatch.setattr(policy_tree, "_pending", True)
    async with nexus_db() as db:
        await _users(db, "olivia", "bob", "root")
        orgs = OrganizationService(adapter=OrganizationSecondaryAdapterPostgres(db=db))
        await orgs.create_organization(
            name="Acme", slug="acme", owner_id="olivia", now=NOW, org_id="acme"
        )
        await db.commit()
        assert await SqlDefaultsStore(db).get(org_container("acme")) is None
    monkeypatch.setattr(policy_tree, "_pending", False)
    async with nexus_db() as db:
        workspaces = WorkspaceService(adapter=WorkspaceSecondaryAdapterPostgres(db=db))
        await workspaces.create_workspace(
            WorkspaceCreateInput(
                name="Beta", slug="beta", owner_id="olivia", organization_id="acme", id="beta"
            )
        )
        await db.commit()
        store = SqlDefaultsStore(db)
        org_record, ws_record = await store.get(org_container("acme")), await store.get(beta)
    assert org_record is not None and ws_record is not None
    with as_service_account("api"):
        assert world.iam.get_policy(ws_record.access_policy_id).parent_id == (
            org_offer_id(org_record)
        )
    assert _named(world, "Acme access") and len(_named(world, "Acme access")) == 1
    # Narrowing Acme narrows Beta.
    await MEMBERSHIPS.grant("bob", "owner", beta)
    world.platform_admin("root")
    with use_call_context(NexusIam.context("root")):
        _widen_org(world, org_record, _agents("recruiter", "coach"))
    # Olivia's role at Acme is one of before (an attachment made while the moves were
    # pending), not "Acme admins": the platform admin widens Beta.
    with use_call_context(NexusIam.context("root")):
        world.iam.update_policy(
            ws_record.access_policy_id, expected_revision=1, document=_agents("recruiter", "coach")
        )
    assert _uses(world, "bob", _agent(beta, "coach"))
    with use_call_context(NexusIam.context("root")):
        _widen_org(world, org_record, _agents("recruiter"))
    assert not _uses(world, "bob", _agent(beta, "coach"))
    assert _uses(world, "bob", _agent(beta, "recruiter"))


@pytest.mark.asyncio
async def test_a_recorded_workspace_access_with_no_parent_is_put_under_its_organization(
    world, nexus_db
):
    """A "<W> access" an earlier version made with no parent (its organization had no
    record then) is put under the organization's at the next start, once."""
    _org, _ws, org_record, ws_record = await _acme(nexus_db)
    with as_service_account("api"):
        policy = world.iam.get_policy(ws_record.access_policy_id)
        world.iam.update_policy(policy.id, expected_revision=policy.revision, parent="")
        assert world.iam.get_policy(policy.id).parent_id is None
    await _moves_recorded(nexus_db, "policy_tree_v1", "container_names_v1")
    async with nexus_db() as db:
        report = await container_defaults.migrate(db)
    assert report.reparented == [ALPHA] and report.failed == []
    with as_service_account("api"):
        assert world.iam.get_policy(ws_record.access_policy_id).parent_id == (
            org_offer_id(org_record)
        )
    async with nexus_db() as db:
        assert (await container_defaults.migrate(db)).reparented == []


def test_a_workspace_adopts_only_an_access_policy_its_own_organization_owns(world):
    """What the sets' move made is found by its description, which anyone writing a
    policy chooses: another organization's policy that names the workspace is never
    its access, and stays where it is; the workspace gets one of its own."""
    from naas_abi.apps.nexus.apps.api.app.services.iam import policy_tree

    one = world.org("org-1")
    world.org("org-2")
    world.workspace("org-1", "ws-1")
    ws2 = world.workspace("org-2", "ws-2")
    describe = "What workspace ws-2 uses, within its organization's: x." + policy_tree.MADE
    document = {
        "version": "2026-10-13",
        "statements": [
            {"effect": "Allow", "actions": ["nexus:GetWorkspace"], "resources": ["${scope}/*"]}
        ],
    }
    with as_service_account("api"):
        other = world.iam.create_policy("WS2 access", document, description=describe, scope=one)
        records, report = container_defaults.plan_and_apply(
            world.iam,
            {"org-1": "Org One", "org-2": "Org Two"},
            {"ws-1": ("org-1", "WS1"), "ws-2": ("org-2", "WS2")},
            {},
        )
        kept = world.iam.get_policy(other.id)
    ws2_record = next(r for r in records if r.container == ws2)
    assert ws2_record.access_policy_id != other.id
    assert kept.owner_scope == one
    assert ws2 in report.made and ws2 not in report.adopted

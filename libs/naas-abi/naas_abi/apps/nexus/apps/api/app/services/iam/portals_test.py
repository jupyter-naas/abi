"""External viewers and portals (#2047): a client's people on a workspace's portal chat with
its agent, open its app, read the workspace's files and keep their own chats; nothing of
the workspace beyond (its members, datasets, graph...). A real IAM (``NexusIam``), as
``levels_test`` builds it."""

from __future__ import annotations

import pytest
from naas_abi.apps.nexus.apps.api.app.services.iam.levels import (
    EXTERNAL_VIEWER,
    EXTERNAL_VIEWER_ACCESS,
    LEVELS,
    MEMBER,
    VIEWER,
    external_platform_statements,
    level_document,
    portal_access_document,
    portal_conversation_actions,
    portal_file_actions,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import (
    MEMBERSHIPS,
    MembershipDenied,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.names import (
    nexus_resource,
    org_container,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.portals import PORTALS, PortalError
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam, widen_org
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import Offer
from naas_abi_core.engine.call_context import as_service_account, use_call_context
from naas_abi_core.services.iam import module_scopes

ORG = org_container("org-1")
OFFER = Offer.of(
    agents=[("people", "portal-agent"), ("people", "other-agent")],
    apps=[("people", "portal-app"), ("people", "other-app")],
    features=["chat", "apps", "files", "datasets", "graph", "search", "tasks"],
    models=["*"],
)


class SimpleUser:
    def __init__(self, user_id: str) -> None:
        self.id = user_id
        self.name = user_id.title()


@pytest.fixture
def world():
    nexus = NexusIam(features_with_roles=False)
    with nexus.installed():
        org = nexus.grouped_org("org-1", "Acme")
        with as_service_account("api"):
            widen_org(nexus.iam, org, OFFER)
        workspace = nexus.grouped_workspace("org-1", "ws-1", "Alpha", offer=OFFER)
        nexus.grouped_workspace("org-1", "ws-2", "Beta", offer=OFFER)
        for person in ("client", "member", "viewer", "wadmin"):
            nexus.user(person)
        nexus.W = workspace.container  # type: ignore[attr-defined]
        yield nexus


def _can(world, user: str, action: str, resource: str) -> bool:
    with use_call_context(NexusIam.context(user)):
        return world.iam.authorize(action, resource).allowed


def _agent(world, name: str) -> str:
    return module_scopes.scope_resource("agent", "people", name, container=world.W)


def _app(world, name: str) -> str:
    return module_scopes.scope_resource("app", "people", name, container=world.W)


def _nexus(world, action: str, *, id: tuple[str, ...] | str = ()) -> str:
    from naas_abi.apps.nexus.apps.api.app.services.iam.catalog import TYPE_OF

    type_name = TYPE_OF[action]
    if type_name == "workspace":
        return world.W
    return nexus_resource(type_name, container=world.W, id=id)


async def _portal_with_client(world) -> str:
    await MEMBERSHIPS.grant("wadmin", "admin", world.W)
    portal = await PORTALS.create(
        "ws-1", name="Client", agent="people/portal-agent", app="people/portal-app"
    )
    await PORTALS.add("ws-1", portal.group_id, "client", by=SimpleUser("wadmin"))
    return portal.group_id


# -- the level and the portal's policies ------------------------------------------------


def test_the_external_viewer_level_names_features_and_no_instance():
    document = level_document(EXTERNAL_VIEWER_ACCESS).to_dict()
    resources = [r for s in document["statements"] for r in s["resources"]]
    features = sorted(r.rsplit("/", 1)[1] for r in resources if "nexus:feature/" in r)
    assert features == ["apps", "chat", "files"]
    assert not any("module:" in r for r in resources)


def test_the_portal_actions_are_derived_from_the_catalog():
    """One's own conversations (but putting a file in one: My Files'), Workspace Files
    read, the workspace itself; nothing that lists its people."""
    conversations = portal_conversation_actions()
    assert {"nexus:ListConversations", "nexus:CreateConversation", "nexus:SendMessage"} <= set(
        conversations
    )
    assert "nexus:IngestConversationFile" not in conversations
    assert set(portal_file_actions()) == {"nexus:ListFiles", "nexus:GetFile"}
    actions = {a for s in portal_access_document().to_dict()["statements"] for a in s["actions"]}
    assert "nexus:GetWorkspace" in actions
    assert not any("Member" in a for a in actions)
    assert "object_storage:GetObject" in actions


def test_the_platform_access_is_the_discovery_of_agents_apps_models_and_own_runs():
    statements = external_platform_statements()
    actions = {a for s in statements for a in s["actions"]}
    resources = {r for s in statements for r in s["resources"]}
    assert {"discovery:InvokeAgent", "discovery:OpenApp", "discovery:ChatModel"} <= actions
    assert "discovery:ListModules" not in actions and "discovery:TriggerJob" not in actions
    assert not any("module/" in r or "workflow/" in r for r in resources)


# -- what an External viewer does in a portal's workspace -------------------------------


@pytest.mark.asyncio
async def test_an_external_viewer_chats_with_the_portal_agent_only(world):
    await _portal_with_client(world)
    assert await MEMBERSHIPS.level_of("client") == EXTERNAL_VIEWER
    assert _can(world, "client", "module:UseAgent", _agent(world, "portal-agent"))
    assert not _can(world, "client", "module:UseAgent", _agent(world, "other-agent"))
    assert _can(world, "client", "module:OpenApp", _app(world, "portal-app"))
    assert not _can(world, "client", "module:OpenApp", _app(world, "other-app"))
    # Their own conversations, within the chat feature.
    for action in ("nexus:ListConversations", "nexus:CreateConversation"):
        assert _can(
            world, "client", action, _nexus(world, action.split(":")[1], id=("client", "-"))
        )
    assert _can(
        world, "client", "nexus:SendMessage", _nexus(world, "SendMessage", id=("client", "c1"))
    )
    assert not _can(
        world,
        "client",
        "nexus:GetConversation",
        _nexus(world, "GetConversation", id=("member", "c1")),
    )
    assert _can(world, "client", "nexus:GetWorkspace", world.W)


@pytest.mark.asyncio
async def test_nexus_decides_as_iam_does_feature_included(world):
    """Through Nexus's decisions (``authz``, which adds the action's feature): the
    portal's agent in the chat, its conversations, the files; not W's members."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.authz import ModuleScope

    await _portal_with_client(world)
    client = SimpleUser("client")
    authz = world.authz
    assert await authz.allowed(
        "ListConversations", user=client, workspace="ws-1", id=("client", "-")
    )
    assert await authz.allowed("SendMessage", user=client, workspace="ws-1", id=("client", "c1"))
    assert await authz.allowed("GetFile", user=client, workspace="ws-1", id=("workspace", "a.pdf"))
    assert await authz.allowed("GetWorkspace", user=client, workspace="ws-1")
    assert not await authz.allowed("ListWorkspaceMembers", user=client, workspace="ws-1", id="-")
    assert not await authz.allowed("GetWorkspace", user=client, workspace="ws-2")
    portal = ModuleScope("agent", "people", "portal-agent")
    other = ModuleScope("agent", "people", "other-agent")
    assert (await authz.decide_scope(portal, user=client, workspace="ws-1", feature="chat")).allowed
    assert not (
        await authz.decide_scope(other, user=client, workspace="ws-1", feature="chat")
    ).allowed


@pytest.mark.asyncio
async def test_an_external_viewer_reads_the_files_and_nothing_else_of_the_workspace(world):
    await _portal_with_client(world)
    assert _can(
        world, "client", "nexus:GetFile", _nexus(world, "GetFile", id=("workspace", "a.pdf"))
    )
    assert _can(world, "client", "nexus:ListFiles", _nexus(world, "ListFiles", id=("workspace",)))
    assert not _can(
        world, "client", "nexus:PutFile", _nexus(world, "PutFile", id=("workspace", "a.pdf"))
    )
    # What a Viewer reads (builtin.viewer), an External viewer does not.
    await MEMBERSHIPS.grant("viewer", "viewer", world.W)
    refused = [
        (f"nexus:{action}", _nexus(world, action, id=("-",)))
        for action in (
            "ListWorkspaceMembers",
            "ListDatasets",
            "QueryDataset",
            "ListOntologies",
            "Search",
            "ListTasks",
            "ListVectorCollections",
            "GetMapsCatalog",
        )
    ] + [("triple_store:ListGraphs", f"{world.W}/triple_store:graph/g1")]
    for action, resource in refused:
        assert _can(world, "viewer", action, resource), action
        assert not _can(world, "client", action, resource), action


@pytest.mark.asyncio
async def test_without_a_portal_an_external_viewer_has_nothing_in_the_workspace(world):
    await MEMBERSHIPS.grant("wadmin", "admin", world.W)
    await MEMBERSHIPS.grant("client", "viewer", world.W)
    await MEMBERSHIPS.set_level("client", EXTERNAL_VIEWER, by=None)
    assert not _can(world, "client", "nexus:GetWorkspace", world.W)
    assert not _can(world, "client", "module:UseAgent", _agent(world, "portal-agent"))
    assert not _can(world, "client", "module:OpenApp", _app(world, "portal-app"))


@pytest.mark.asyncio
async def test_a_portal_is_of_the_workspace_offer(world):
    with pytest.raises(PortalError):
        await PORTALS.create("ws-1", name="Bad", agent="people/not-offered")
    portal = await PORTALS.create("ws-1", name="Client", agent="people/portal-agent")
    again = await PORTALS.create(
        "ws-1", name="Client", agent="people/portal-agent", app="people/portal-app"
    )
    assert again.group_id == portal.group_id
    [listed] = await PORTALS.list("ws-1")
    assert (listed.name, listed.agent, listed.app) == (
        "Client",
        ("people", "portal-agent"),
        ("people", "portal-app"),
    )
    assert await PORTALS.list("ws-2") == []


@pytest.mark.asyncio
async def test_leaving_the_portal_takes_its_agent_away(world):
    group_id = await _portal_with_client(world)
    assert await PORTALS.remove("ws-1", group_id, "client", by=SimpleUser("wadmin"))
    assert not _can(world, "client", "module:UseAgent", _agent(world, "portal-agent"))


@pytest.mark.asyncio
async def test_someone_outside_the_workspace_puts_no_one_in_its_portal(world):
    portal = await PORTALS.create("ws-1", name="Client", agent="people/portal-agent")
    await MEMBERSHIPS.grant("client", "viewer", world.W)
    with pytest.raises(MembershipDenied):
        await PORTALS.add("ws-1", portal.group_id, "client", by=SimpleUser("member"))


# -- level changes ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_level_changes_to_and_from_external_viewer(world):
    levels = LEVELS.get(world.iam)
    await MEMBERSHIPS.grant("wadmin", "admin", world.W)
    await MEMBERSHIPS.grant("client", "member", world.W)
    seen: list[str] = []

    async def sink(change):
        seen.append(change.action)

    MEMBERSHIPS.audit_sinks.append(sink)
    try:
        assert (
            await MEMBERSHIPS.set_level("client", EXTERNAL_VIEWER, by=SimpleUser("wadmin"))
            == MEMBER
        )
        assert await MEMBERSHIPS.level_of("client") == EXTERNAL_VIEWER
        # Their role at W reads the lowest; giving it again keeps them External.
        assert await MEMBERSHIPS.role_at("client", world.W) == "viewer"
        await MEMBERSHIPS.grant("client", "viewer", world.W, by=SimpleUser("wadmin"))
        assert await MEMBERSHIPS.level_of("client") == EXTERNAL_VIEWER
        assert (
            await MEMBERSHIPS.set_level("client", VIEWER, by=SimpleUser("wadmin"))
            == EXTERNAL_VIEWER
        )
        assert (
            await MEMBERSHIPS.set_level("client", EXTERNAL_VIEWER, by=SimpleUser("wadmin"))
            == VIEWER
        )
        assert (
            await MEMBERSHIPS.set_level("client", MEMBER, by=SimpleUser("wadmin"))
            == EXTERNAL_VIEWER
        )
    finally:
        MEMBERSHIPS.audit_sinks.remove(sink)
    assert seen.count("iam:AddGroupMember") >= 4  # every change audited
    assert _members(world, levels.external_viewers) == set()
    assert "client" in _members(world, levels.members)


def _members(world, group_id: str) -> set[str]:
    with as_service_account("api"):
        return {world.iam.get_principal(p).subject for p in world.iam.list_group_members(group_id)}

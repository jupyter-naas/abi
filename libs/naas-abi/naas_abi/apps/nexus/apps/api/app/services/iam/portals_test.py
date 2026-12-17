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
        beta = nexus.grouped_workspace("org-1", "ws-2", "Beta", offer=OFFER)
        for person in ("client", "member", "viewer", "wadmin", "wadmin2", "oadmin"):
            nexus.user(person)
        nexus.W = workspace.container  # type: ignore[attr-defined]
        nexus.W2 = beta.container  # type: ignore[attr-defined]
        nexus.records = {"ws-1": workspace, "ws-2": beta}  # type: ignore[attr-defined]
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


# -- review of #2050 -----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_person_with_a_higher_level_is_not_put_in_a_portal(world):
    """A level is global: a Viewer or a Member of another workspace put in W's portal
    would hold their level in W (every agent, the datasets, the graph, the members).
    Refused (409 at the route) and nothing changes; an External viewer joins."""
    from fastapi import HTTPException
    from naas_abi.apps.nexus.apps.api.app.services.iam.portals import PortalLevelConflict
    from naas_abi.apps.nexus.apps.api.app.services.workspaces.adapters.primary.workspaces__primary_adapter__FastAPI import (  # noqa: E501
        add_workspace_portal_member,
    )

    await MEMBERSHIPS.grant("wadmin", "admin", world.W)
    portal = await PORTALS.create("ws-1", name="Client", agent="people/portal-agent")
    await MEMBERSHIPS.grant("viewer", "viewer", world.W2)
    await MEMBERSHIPS.grant("member", "member", world.W2)
    for person, level in (("viewer", VIEWER), ("member", MEMBER)):
        with pytest.raises(PortalLevelConflict):
            await PORTALS.add("ws-1", portal.group_id, person, by=SimpleUser("wadmin"))
        assert await MEMBERSHIPS.level_of(person) == level
        assert not _can(world, person, "nexus:GetWorkspace", world.W)
        assert not _can(world, person, "module:UseAgent", _agent(world, "portal-agent"))
    with pytest.raises(HTTPException) as refused:
        await add_workspace_portal_member(
            "ws-1", portal.group_id, "viewer", current_user=SimpleUser("wadmin")
        )
    assert refused.value.status_code == 409
    assert "External viewer" in str(refused.value.detail)
    # An External viewer already (of another workspace's portal) joins this one too.
    await MEMBERSHIPS.grant("wadmin2", "admin", world.W2)
    other = await PORTALS.create("ws-2", name="Other", agent="people/other-agent")
    await PORTALS.add("ws-2", other.group_id, "client", by=SimpleUser("wadmin2"))
    assert await PORTALS.add("ws-1", portal.group_id, "client", by=SimpleUser("wadmin"))
    assert _can(world, "client", "module:UseAgent", _agent(world, "portal-agent"))


@pytest.mark.asyncio
async def test_only_an_admin_of_all_their_workspaces_lifts_an_external_viewer(world):
    """An External viewer of W who also belongs to W2: W2's admin alone makes them no
    Viewer or Member, which would open all of W. An organization admin, or an admin of
    every workspace they belong to, does."""
    await _portal_with_client(world)
    await MEMBERSHIPS.grant("wadmin2", "admin", world.W2)
    # Giving them W2's lowest role keeps them External.
    await MEMBERSHIPS.grant("client", "viewer", world.W2, by=SimpleUser("wadmin2"))
    assert await MEMBERSHIPS.level_of("client") == EXTERNAL_VIEWER
    for level in (VIEWER, MEMBER):
        with pytest.raises(MembershipDenied):
            await MEMBERSHIPS.set_level("client", level, by=SimpleUser("wadmin2"))
    with pytest.raises(MembershipDenied):
        await MEMBERSHIPS.grant("client", "member", world.W2, by=SimpleUser("wadmin2"))
    assert await MEMBERSHIPS.level_of("client") == EXTERNAL_VIEWER
    members = _nexus(world, "ListWorkspaceMembers", id=("-",))
    assert not _can(world, "client", "nexus:ListWorkspaceMembers", members)
    # An organization admin may.
    await MEMBERSHIPS.grant("oadmin", "admin", ORG)
    assert await MEMBERSHIPS.set_level("client", VIEWER, by=SimpleUser("oadmin")) == (
        EXTERNAL_VIEWER
    )
    await MEMBERSHIPS.set_level("client", EXTERNAL_VIEWER, by=None)
    # So does an admin of every workspace they belong to.
    await MEMBERSHIPS.grant("wadmin", "admin", world.W2)
    assert await MEMBERSHIPS.set_level("client", MEMBER, by=SimpleUser("wadmin")) == (
        EXTERNAL_VIEWER
    )


def _set_offer(world, workspace: str, offer: Offer) -> None:
    from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import with_offer

    record = world.records[workspace]
    with as_service_account("api"):
        policy = world.iam.get_policy(record.access_policy_id)
        world.iam.update_policy(
            policy.id,
            expected_revision=policy.revision,
            document=with_offer(policy.document, offer),
        )
    world.authz.forget_offers()


@pytest.mark.asyncio
async def test_an_agent_out_of_the_offer_leaves_its_portal(world):
    """The portal's policy sits at W, outside W's bound: an agent or an app W no longer
    offers is refused to its portal's people when they use it (Nexus, the gateway)."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.authz import ModuleScope

    await _portal_with_client(world)
    client = SimpleUser("client")
    authz = world.authz
    agent = ModuleScope("agent", "people", "portal-agent")
    app = ModuleScope("app", "people", "portal-app")
    assert (await authz.decide_scope(agent, user=client, workspace="ws-1", feature="chat")).allowed
    assert await authz.allowed_scope(app, user=client, workspace="ws-1")
    _set_offer(
        world,
        "ws-1",
        Offer.of(
            agents=[("people", "other-agent")],
            apps=[("people", "other-app")],
            features=["chat", "apps", "files"],
            models=["*"],
        ),
    )
    assert not (
        await authz.decide_scope(agent, user=client, workspace="ws-1", feature="chat")
    ).allowed
    assert not await authz.allowed_scope(app, user=client, workspace="ws-1")
    assert (
        await authz.scope_allowed_in_any(
            agent, user=client, workspaces=[("org-1", "ws-1")], feature="chat"
        )
        is None
    )
    from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AuthzDenied

    with pytest.raises(AuthzDenied) as refused:
        await authz.require_scope(agent, user=client, workspace="ws-1", feature="chat")
    assert refused.value.status_code == 403


def test_the_external_viewer_level_chooses_no_model():
    """No model choice: the level holds no ``nexus:UseModel``; a turn runs on its agent's
    model (switched to W's default when W does not offer it)."""
    document = level_document(EXTERNAL_VIEWER_ACCESS).to_dict()
    assert not any("nexus:UseModel" in s["actions"] for s in document["statements"])


class _Agent:
    def __init__(self, agent_id: str, workspace_id: str) -> None:
        self.id = agent_id
        self.workspace_id = workspace_id


class _Chat:
    """The chat service as ``authorize_turn`` reads it: one agent row, no conversation."""

    def __init__(self, *agents: _Agent) -> None:
        self.agents = {a.id: a for a in agents}

    async def get_agent(self, agent_id: str):
        return self.agents.get(agent_id)

    async def get_conversation_for_user(self, **_kwargs):
        return None


@pytest.mark.asyncio
async def test_an_external_viewer_chats_only_through_their_portal_agent(world, monkeypatch):
    """In Nexus's chat, a turn of an External viewer runs an agent they may use, never the
    raw model: an id that is no agent row (``aia`` by default) is refused, and a provider,
    a model or a system prompt named by the request is dropped (the agent's own run)."""
    from fastapi import HTTPException
    from naas_abi.apps.nexus.apps.api.app.services.chat.adapters.primary import (
        chat__primary_adapter__dependencies as dependencies,
    )
    from naas_abi.apps.nexus.apps.api.app.services.chat.adapters.primary.chat__primary_adapter__schemas import (  # noqa: E501
        ChatRequest,
    )
    from naas_abi.apps.nexus.apps.api.app.services.iam.authz import ModuleScope

    await _portal_with_client(world)
    scopes = {"row-portal": ModuleScope("agent", "people", "portal-agent")}
    monkeypatch.setattr(dependencies, "scope_resolver", lambda: lambda a: scopes.get(a.id))
    chat = _Chat(_Agent("row-portal", "ws-1"))
    client = SimpleUser("client")
    raw = ChatRequest(
        workspace_id="ws-1",
        message="hi",
        provider={"type": "ollama", "enabled": True, "model": "llama3"},
    )
    with pytest.raises(HTTPException) as refused:
        await dependencies.authorize_turn(chat, raw, client)
    assert refused.value.status_code == 403
    turn = ChatRequest(
        workspace_id="ws-1",
        message="hi",
        agent="row-portal",
        provider={"type": "ollama", "enabled": True, "model": "llama3", "llm_model": "x"},
        llm_model="x",
        system_prompt="You are a plain model.",
    )
    await dependencies.authorize_turn(chat, turn, client)
    assert (turn.provider, turn.llm_model, turn.system_prompt) == (None, None, None)
    # A Member's request is left as it is.
    await MEMBERSHIPS.grant("member", "member", world.W)
    world.allow_scope("member", ModuleScope("agent", "people", "portal-agent"), world.W)
    mine = ChatRequest(
        workspace_id="ws-1",
        message="hi",
        provider={"type": "ollama", "enabled": True, "model": "llama3"},
    )
    await dependencies.authorize_turn(chat, mine, SimpleUser("member"))
    assert mine.provider is not None


# -- branch audit of #2050 -----------------------------------------------------------------


def _pid(world, subject: str) -> str:
    with as_service_account("api"):
        return str(world.iam.resolve_user(subject).id)


def _iam_admin_client(world):
    """The IAM admin routes (``/api/iam/admin``) over the world's IAM, signed in as the
    ``x-user`` header's user."""
    from fastapi import FastAPI, Header
    from fastapi.testclient import TestClient
    from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
        get_current_user_required,
    )
    from naas_abi.apps.nexus.apps.api.app.services.iam_admin import runtime
    from naas_abi.apps.nexus.apps.api.app.services.iam_admin.adapters.primary.iam_admin__primary_adapter__FastAPI import (  # noqa: E501
        router,
    )
    from naas_abi.apps.nexus.apps.api.app.services.iam_admin.adapters.secondary.engine import (
        EngineIamGateway,
    )
    from naas_abi.apps.nexus.apps.api.app.services.iam_admin.service import IamAdminService
    from naas_abi.apps.nexus.apps.api.app.services.iam_admin.testing import MemoryAudit
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.event_audit_log import (  # noqa: E501
        audit_labels,
    )

    previous = runtime.configure(
        lambda: IamAdminService(EngineIamGateway(), MemoryAudit(), audit_types=audit_labels())
    )
    app = FastAPI()
    app.include_router(router, prefix="/api/iam/admin")

    def signed_in(x_user: str = Header()) -> SimpleUser:  # noqa: B008
        return SimpleUser(x_user)

    app.dependency_overrides[get_current_user_required] = signed_in
    return TestClient(app), lambda: runtime.configure(previous)


@pytest.mark.asyncio
async def test_the_iam_group_routes_do_not_lift_an_external_viewer(world):
    """IAM lets an admin of any one of a person's workspaces move their level groups. An
    External viewer's level is moved by the IAM admin routes as by ``set_level``: W2's
    admin alone may neither add them to Members nor take them out of External viewers
    (then give them Member), which would open all of W; an organization admin may."""
    await _portal_with_client(world)
    await MEMBERSHIPS.grant("wadmin2", "admin", world.W2)
    await MEMBERSHIPS.grant("client", "viewer", world.W2, by=SimpleUser("wadmin2"))
    await MEMBERSHIPS.grant("oadmin", "admin", ORG)
    levels = LEVELS.get(world.iam)
    client_id = _pid(world, "client")
    http, restore = _iam_admin_client(world)
    try:
        lifted = http.put(
            f"/api/iam/admin/groups/{levels.members}/members/{client_id}",
            headers={"x-user": "wadmin2"},
        )
        assert lifted.status_code == 403, lifted.text
        cleared = http.delete(
            f"/api/iam/admin/groups/{levels.external_viewers}/members/{client_id}",
            headers={"x-user": "wadmin2"},
        )
        assert cleared.status_code == 403, cleared.text
        assert await MEMBERSHIPS.level_of("client") == EXTERNAL_VIEWER
        members = _nexus(world, "ListWorkspaceMembers", id=("-",))
        assert not _can(world, "client", "nexus:ListWorkspaceMembers", members)
        # The organization's admin may (the answer's view of a platform group aside).
        allowed = http.delete(
            f"/api/iam/admin/groups/{levels.external_viewers}/members/{client_id}",
            headers={"x-user": "oadmin"},
        )
        assert allowed.status_code != 403, allowed.text
        assert await MEMBERSHIPS.level_of("client") is None
    finally:
        restore()


@pytest.mark.asyncio
async def test_the_role_editor_does_not_lift_an_external_viewer(world):
    """Users › Role's "no level" (``change_roles``, level None) leaves the level groups
    through the IAM admin service: refused to W2's admin for an External viewer."""
    from fastapi import HTTPException
    from naas_abi.apps.nexus.apps.api.app.services.iam_admin import roles as iam_roles
    from naas_abi.apps.nexus.apps.api.app.services.iam_admin import runtime

    await _portal_with_client(world)
    await MEMBERSHIPS.grant("wadmin2", "admin", world.W2)
    await MEMBERSHIPS.grant("client", "viewer", world.W2, by=SimpleUser("wadmin2"))
    _client, restore = _iam_admin_client(world)
    try:
        levels = LEVELS.get(world.iam)
        service = runtime.get_iam_admin_service()
        with pytest.raises(HTTPException) as refused:
            await iam_roles.iam_answer(
                service.remove_member(
                    SimpleUser("wadmin2"), levels.external_viewers, _pid(world, "client")
                )
            )
        assert refused.value.status_code == 403
    finally:
        restore()
    assert await MEMBERSHIPS.level_of("client") == EXTERNAL_VIEWER


@pytest.mark.asyncio
async def test_a_level_is_read_from_the_persons_own_groups(world, monkeypatch):
    """``level_of`` (each chat turn asks it) reads the person's groups, never every
    member of the level groups."""
    await _portal_with_client(world)
    await MEMBERSHIPS.grant("member", "member", world.W)
    listed: list[str] = []
    real = type(world.iam).list_group_members

    def spy(self, group_id):
        listed.append(group_id)
        return real(self, group_id)

    monkeypatch.setattr(type(world.iam), "list_group_members", spy)
    assert await MEMBERSHIPS.level_of("member") == MEMBER
    assert await MEMBERSHIPS.level_of("client") == EXTERNAL_VIEWER
    assert await MEMBERSHIPS.level_of("oadmin") is None
    levels = LEVELS.get(world.iam)
    assert not set(levels.level_groups) & set(listed)


@pytest.mark.asyncio
async def test_an_admin_is_not_put_in_a_portal(world):
    """An organization admin holds no level: made External viewer by a workspace admin,
    they would be held to a portal that only an org admin could undo. Refused (409)."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.portals import PortalLevelConflict

    await MEMBERSHIPS.grant("wadmin", "admin", world.W)
    await MEMBERSHIPS.grant("oadmin", "admin", ORG)
    portal = await PORTALS.create("ws-1", name="Client", agent="people/portal-agent")
    with pytest.raises(PortalLevelConflict) as refused:
        await PORTALS.add("ws-1", portal.group_id, "oadmin", by=SimpleUser("wadmin"))
    assert "admin" in str(refused.value)
    assert await MEMBERSHIPS.level_of("oadmin") is None


@pytest.mark.asyncio
async def test_a_portal_seat_that_fails_leaves_no_level(world, monkeypatch):
    """``PORTALS.add`` is undone as a whole: a seat refused after the level was set
    takes the level back."""
    from naas_abi.apps.nexus.apps.api.app.services.iam import memberships as memberships_module

    await MEMBERSHIPS.grant("wadmin", "admin", world.W)
    portal = await PORTALS.create("ws-1", name="Client", agent="people/portal-agent")
    real = MEMBERSHIPS.take_seat

    async def refuse_the_portal(user_id, seat, **kwargs):
        if seat.kind == memberships_module.CAPABILITY:
            raise MembershipDenied("no")
        return await real(user_id, seat, **kwargs)

    monkeypatch.setattr(MEMBERSHIPS, "take_seat", refuse_the_portal)
    with pytest.raises(MembershipDenied):
        await PORTALS.add("ws-1", portal.group_id, "client", by=SimpleUser("wadmin"))
    assert await MEMBERSHIPS.level_of("client") is None
    assert not _can(world, "client", "nexus:GetWorkspace", world.W)


@pytest.mark.asyncio
async def test_a_pending_invitation_does_not_lift_an_external_viewer(world):
    """An invitation to W2 as Member, made before the person joined W's portal, gives
    them W2 at their level when taken: they stay an External viewer."""
    from naas_abi.apps.nexus.apps.api.app.services.invites.adapters.secondary.engine import (
        EngineMigrationGateway,
    )

    await _portal_with_client(world)
    gateway = EngineMigrationGateway(lambda: None, lambda: world.iam)
    await gateway.give("client", "builtin.member", world.W2)
    assert await MEMBERSHIPS.level_of("client") == EXTERNAL_VIEWER
    assert await MEMBERSHIPS.role_at("client", world.W2) == "viewer"

"""Session keys of ABI's MCP tools: minted at each start of an agent whose
profile has tools, given in its ``session/new`` and ``session/load``,
revoked when the agent stops (close, idle stop, failure, exit, engine
shutdown, the cleanup of a crashed engine), renewed at half their life; the
MCP route takes only the session's current key; the tool ``ask`` writes a
question and its answer. A key's value is never in an event, a stored
document, an audit event or a log line."""

from __future__ import annotations

import json
import threading
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from naas_abi_core import logger
from naas_abi_core.services.agent_session.adapters.secondary.AgentTransportInMemoryAdapter import (
    AgentTransportInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.CredentialDeliveryAdapters import (
    CredentialDeliveryInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.McpSessionKeyAdapters import (
    McpSessionKeyInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.session_codec import (
    session_to_data,
)
from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreDocumentAdapter import (
    SessionStoreDocumentAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreInMemoryAdapter import (
    SessionStoreInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
    FakeClock,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    Answer,
    EventKind,
    InvalidContentError,
    McpKeyRefusedError,
    NoTurnError,
    SessionState,
)
from naas_abi_core.services.agent_session.AgentSessionRunner import RunnerSettings
from naas_abi_core.services.agent_session.McpKeyPorts import (
    ASK,
    ASK_AGENT,
    COORDINATOR,
    LIST_AGENTS,
    MASTER,
    WORK_TOOLS,
    mcp_resource,
    mcp_scope,
    parse_mcp_resource,
    project_of,
    session_tools,
    workspace_of,
)
from naas_abi_core.services.agent_session.ontologies.modules.AgentSessionEventOntology import (
    AgentSessionMcpKeyMinted,
    AgentSessionMcpKeyRevoked,
)
from naas_abi_core.services.agent_session.tests.support import (
    FAKE,
    build,
    events,
    of_kind,
    wait_for,
    wait_request,
    wait_state,
    wait_turn_end,
)
from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterSQLite import (
    DocumentSecondaryAdapterSQLite,
)
from naas_abi_core.services.document.DocumentService import DocumentService

MCP_URL = "http://mcp.test/api/agent-sessions/mcp"
TOOLED = replace(FAKE, id="tooled", tools=(LIST_AGENTS, ASK))
NO_HTTP = replace(TOOLED, id="no-http", env={"FAKE_ACP_NO_HTTP_MCP": "1"})
NO_LOAD = replace(TOOLED, id="no-load", env={"FAKE_ACP_NO_LOAD": "1"})
HOUR = 3600.0
WS = "abi:nexus:organization/org-1/nexus:workspace/ws-1"


class World(SimpleNamespace):
    service: Any
    keys: McpSessionKeyInMemoryAdapter
    delivery: CredentialDeliveryInMemoryAdapter
    clock: FakeClock
    audit: list[Any]


def world(
    tmp_path: Path,
    *,
    rotates: bool = True,
    delivery: Any = None,
    store: Any = None,
    transport: Any = None,
    mcp_url: str | None = MCP_URL,
    **settings: Any,
) -> World:
    keys = McpSessionKeyInMemoryAdapter()
    delivery = delivery or CredentialDeliveryInMemoryAdapter(rotates=rotates)
    clock = FakeClock()
    service = build(
        tmp_path,
        profiles=(FAKE, TOOLED, NO_HTTP, NO_LOAD),
        clock=clock,
        credentials=delivery,
        mcp_url=mcp_url,
        mcp_keys=keys,
        store=store,
        transport=transport,
        settings=RunnerSettings(idle_check_seconds=0, **settings),
    )
    audit: list[Any] = []
    original = service.runner.audit

    def emit(event: Any) -> None:
        audit.append(event)
        if original is not None:
            original(event)

    service.runner.audit = emit
    return World(
        service=service,
        keys=keys,
        delivery=delivery,
        clock=clock,
        audit=audit,
    )


@pytest.fixture
def logs():
    """The log lines of the test (none may hold a key's value)."""
    lines: list[str] = []
    sink = logger.add(lambda message: lines.append(str(message)), level="DEBUG")
    yield lines
    logger.remove(sink)


def said(service: Any, session_id: str) -> str:
    return of_kind(service, session_id, EventKind.TEXT)[-1].data["text"]


def turn_of(service: Any, session_id: str, prompt: str) -> str:
    turn = service.prompt(session_id, prompt)
    assert wait_turn_end(service, session_id, turn).data["stop_reason"] == "end_turn"
    return turn


def started(w: World, profile_id: str = "tooled") -> Any:
    session = w.service.start(workspace_id="ws-1", profile_id=profile_id)
    wait_state(w.service, session.id, "idle")
    return w.service.store.get_session(session.id)


def assert_no_value(w: World, session_id: str, values: list[str], logs: list[str]):
    stored = json.dumps(
        session_to_data(w.service.store.get_session(session_id)), default=str
    )
    written = json.dumps([e.data for e in events(w.service, session_id)])
    audited = repr(w.audit)
    for value in values:
        assert value not in stored
        assert value not in written
        assert value not in audited
        assert all(value not in line for line in logs)


def resource_of(session: Any) -> str:
    assert session.mcp_key is not None
    return mcp_resource(session.id, session.mcp_key.ref)


# -- the key and the MCP server of an agent -----------------------------------------


def test_an_agent_with_tools_gets_abis_mcp_server_and_a_session_key(
    tmp_path: Path, logs: list[str]
):
    w = world(tmp_path)
    w.service.start_runner("engine-1")
    try:
        session = started(w)
        record = session.mcp_key
        assert record is not None and w.keys.minted == [record.key_id]
        assert w.keys.tools[record.key_id] == (LIST_AGENTS, ASK)
        assert record.expires_at == w.clock.now() + timedelta(hours=8)
        value = w.delivery.current[session.id]
        assert w.keys.active[value] == (session.id, record.ref)
        turn_of(w.service, session.id, "servers")
        assert json.loads(said(w.service, session.id)) == {
            "mcp_servers": [
                {"name": "abi", "url": MCP_URL, "headers": ["Authorization"]}
            ]
        }
        minted = [e for e in w.audit if isinstance(e, AgentSessionMcpKeyMinted)]
        assert [(e.session_id, e.key_id) for e in minted] == [
            (session.id, record.key_id)
        ]
        assert_no_value(w, session.id, [value], logs)
    finally:
        w.service.stop_runner()


def test_an_agent_without_tools_gets_no_server_and_no_key(tmp_path: Path):
    w = world(tmp_path)
    w.service.start_runner("engine-1")
    try:
        session = started(w, "fake")
        assert session.mcp_key is None and w.keys.minted == []
        turn_of(w.service, session.id, "servers")
        assert json.loads(said(w.service, session.id)) == {"mcp_servers": []}
    finally:
        w.service.stop_runner()


def test_an_engine_with_no_mcp_route_gives_no_server(tmp_path: Path):
    w = world(tmp_path, mcp_url=None)
    w.service.start_runner("engine-1")
    try:
        session = started(w)
        assert session.mcp_key is None and w.keys.minted == []
        turn_of(w.service, session.id, "servers")
        assert json.loads(said(w.service, session.id)) == {"mcp_servers": []}
    finally:
        w.service.stop_runner()


SESSION_STATEMENT_ACTIONS = [
    "agent_session:GetSession",
    "agent_session:ReadEvents",
    "agent_session:AskUser",
]
PLATFORM_TOOLS = ["abi:model_registry:*", "abi:discovery:*"]


def _feature(workspace: str) -> dict[str, Any]:
    return {
        "effect": "Allow",
        "actions": ["nexus:UseFeature"],
        "resources": [f"{workspace}/nexus:feature/agent_session"],
    }


def test_the_scope_of_a_key_is_the_session_and_its_workspace():
    session = SimpleNamespace(id="ses_1", owner="usr_alice", container=WS)
    only_ask = mcp_scope(session, (ASK,))  # type: ignore[arg-type]
    assert len(only_ask) == 2
    assert only_ask[0]["actions"] == SESSION_STATEMENT_ACTIONS
    assert only_ask[0]["resources"] == [f"{WS}/agent_session:session/usr_alice/ses_1"]
    # The route's check of the workspace's feature, and nothing more.
    assert only_ask[1] == _feature(WS)
    tools = mcp_scope(session, (LIST_AGENTS, ASK))  # type: ignore[arg-type]
    assert len(tools) == 3
    assert tools[1]["actions"] == ["*"]
    assert tools[1]["resources"] == [WS, f"{WS}/*", *PLATFORM_TOOLS]
    assert tools[2] == _feature(WS)
    assert parse_mcp_resource(mcp_resource("ses_1", "key_1")) == ("ses_1", "key_1")
    for wrong in ("", "agent_session/ses_1", "agent_session/a/b/c", "x/ses_1/k"):
        assert parse_mcp_resource(wrong) is None
    with pytest.raises(ValueError):
        mcp_resource("ses/1", "k")


def test_the_scope_of_a_key_of_a_session_in_a_project_is_its_workspace():
    """A work run starts its session in a project of the workspace: the key
    reaches the workspace, as a key of a session started there does; the
    session statement still names the session in the project."""
    project = f"{WS}/work:project/7"
    session = SimpleNamespace(id="ses_1", owner="usr_alice", container=project)
    tools = mcp_scope(session, (LIST_AGENTS, ASK_AGENT, ASK))  # type: ignore[arg-type]
    assert len(tools) == 3
    assert tools[0]["resources"] == [f"{project}/agent_session:session/usr_alice/ses_1"]
    assert tools[1]["resources"] == [WS, f"{WS}/*", *PLATFORM_TOOLS]
    assert tools[2] == _feature(WS)
    only_ask = mcp_scope(session, (ASK,))  # type: ignore[arg-type]
    assert [s["actions"] for s in only_ask] == [
        SESSION_STATEMENT_ACTIONS,
        ["nexus:UseFeature"],
    ]
    assert only_ask[1] == _feature(WS)


@pytest.mark.parametrize(
    ("group", "resources"),
    [
        (
            COORDINATOR,
            [
                "abi:work:coordinator/usr_alice/*",
                "abi:*/work:coordinator/usr_alice/*",
            ],
        ),
        (
            MASTER,
            [
                "abi:work:coordinator/usr_alice/*",
                "abi:*/work:coordinator/usr_alice/*",
                "abi:work:master/usr_alice",
                "abi:*/work:master/usr_alice",
            ],
        ),
    ],
)
def test_a_work_agent_s_key_may_get_and_talk_to_its_owner_s_coordinators_and_master(
    group, resources
):
    """The work service checks the owner's `GetCoordinator` or
    `TalkToCoordinator` on the agent before a tool of its group: the key
    allows them on the owner's own coordinators (a coordinator's Master answers
    for its coordinator) and, for a Master, on the owner's own Master; no
    workspace-wide statement."""
    project = f"{WS}/work:project/7"
    session = SimpleNamespace(id="ses_1", owner="usr_alice", container=project)
    scope = mcp_scope(session, (group, ASK))  # type: ignore[arg-type]
    assert [s["actions"] for s in scope] == [
        SESSION_STATEMENT_ACTIONS,
        ["work:GetCoordinator", "work:TalkToCoordinator"],
        ["nexus:UseFeature"],
    ]
    assert scope[1]["resources"] == resources


def test_the_workspace_of_a_container():
    top = "abi:nexus:workspace/ws-9"
    assert workspace_of(WS) == WS
    assert workspace_of(f"{WS}/work:project/7") == WS
    assert workspace_of(top) == top
    assert workspace_of(f"{top}/work:project/7") == top
    for none in (None, "", "abi:", "abi:nexus:organization/org-1", "not a name"):
        assert workspace_of(none) is None


def test_a_session_in_no_workspace_keeps_its_container_and_gets_no_feature():
    org = "abi:nexus:organization/org-1"
    session = SimpleNamespace(id="ses_1", owner="usr_alice", container=org)
    tools = mcp_scope(session, (LIST_AGENTS, ASK))  # type: ignore[arg-type]
    assert len(tools) == 2
    assert tools[1]["resources"] == [org, f"{org}/*", *PLATFORM_TOOLS]
    platform = SimpleNamespace(id="ses_1", owner="usr_alice", container=None)
    assert len(mcp_scope(platform, (ASK,))) == 1  # type: ignore[arg-type]
    assert mcp_scope(platform, (LIST_AGENTS,))[1]["resources"] == PLATFORM_TOOLS  # type: ignore[arg-type]


# -- the Work tools of a session in a project -----------------------------------------

PROJECT = f"{WS}/work:project/7"
WORK_TOOL_NAMES = (
    "task_show",
    "task_note",
    "task_move",
    "task_approve",
    "task_describe",
    "task_summary",
    "task_family",
    "task_files",
    "task_attach",
    "task_new",
    "task_subtask",
    "task_split",
    "task_workflow",
)
TASK_ACTIONS = [
    "work:GetTask",
    "work:AddNote",
    "work:UpdateTask",
    "work:MoveTask",
    "work:AddFile",
    "work:CreateTask",
]


def test_the_work_tools_are_the_thirteen_operations_on_a_task():
    assert WORK_TOOLS == WORK_TOOL_NAMES


def test_the_project_of_a_container():
    assert project_of(PROJECT) == PROJECT
    assert project_of(f"{PROJECT}/files:folder/x") == PROJECT
    for none in (None, "", "abi:", WS, "abi:nexus:organization/org-1", "not a name"):
        assert project_of(none) is None


def test_a_session_in_a_project_gets_the_work_tools_also_with_no_profile_tools():
    in_project = SimpleNamespace(container=PROJECT)
    in_workspace = SimpleNamespace(container=WS)
    no_tools = replace(FAKE, tools=())
    assert session_tools(in_project, no_tools) == WORK_TOOLS  # type: ignore[arg-type]
    assert session_tools(in_project, TOOLED) == (LIST_AGENTS, ASK, *WORK_TOOLS)  # type: ignore[arg-type]
    assert session_tools(in_project, None) == WORK_TOOLS  # type: ignore[arg-type]
    # In a workspace: its profile's tools only.
    assert session_tools(in_workspace, no_tools) == ()  # type: ignore[arg-type]
    assert session_tools(in_workspace, TOOLED) == (LIST_AGENTS, ASK)  # type: ignore[arg-type]
    # A work agent has no task of its own: its group's tools only.
    for group in (COORDINATOR, MASTER):
        worker = replace(FAKE, tools=(group, ASK))
        assert session_tools(in_project, worker) == (group, ASK)  # type: ignore[arg-type]


def test_the_key_of_a_session_in_a_project_may_act_on_its_tasks_use_work_and_its_files():
    """The work service checks the owner's action on the task before a Work
    tool: the key allows those actions on the project and below it (its tasks,
    and a new task there), the check of the workspace's `work` feature and no
    other feature, and a file into or from the session's own sandbox."""
    session = SimpleNamespace(id="ses_1", owner="usr_alice", container=PROJECT)
    scope = mcp_scope(session, WORK_TOOLS)  # type: ignore[arg-type]
    own = f"{PROJECT}/agent_session:session/usr_alice/ses_1"
    assert list(scope) == [
        {"effect": "Allow", "actions": SESSION_STATEMENT_ACTIONS, "resources": [own]},
        {
            "effect": "Allow",
            "actions": TASK_ACTIONS,
            "resources": [PROJECT, f"{PROJECT}/*"],
        },
        {
            "effect": "Allow",
            "actions": ["agent_session:AddFile", "agent_session:ReadFile"],
            "resources": [own],
        },
        {
            "effect": "Allow",
            "actions": ["nexus:UseFeature"],
            "resources": [
                f"{WS}/nexus:feature/agent_session",
                f"{WS}/nexus:feature/work",
            ],
        },
    ]
    # With the profile's tools too: the workspace statement stays as it was.
    tooled = mcp_scope(session, (LIST_AGENTS, ASK, *WORK_TOOLS))  # type: ignore[arg-type]
    assert [s["actions"] for s in tooled] == [
        SESSION_STATEMENT_ACTIONS,
        ["*"],
        TASK_ACTIONS,
        ["agent_session:AddFile", "agent_session:ReadFile"],
        ["nexus:UseFeature"],
    ]


def test_the_key_of_a_session_in_a_workspace_gets_none_of_the_work_statements():
    session = SimpleNamespace(id="ses_1", owner="usr_alice", container=WS)
    for tools in ((ASK,), WORK_TOOLS):
        scope = mcp_scope(session, tools)  # type: ignore[arg-type]
        assert [s["actions"] for s in scope] == [
            SESSION_STATEMENT_ACTIONS,
            ["nexus:UseFeature"],
        ]
        assert scope[1] == _feature(WS)
    # A project session whose tools have no Work tool (a work agent's).
    worker = SimpleNamespace(id="ses_1", owner="usr_alice", container=PROJECT)
    scope = mcp_scope(worker, (COORDINATOR,))  # type: ignore[arg-type]
    assert all("work:GetTask" not in s["actions"] for s in scope)
    assert scope[-1] == _feature(WS)


class _InProject(SessionStoreInMemoryAdapter):
    """Each session is placed in a project, as the work service starts a run's
    (no IAM here to place it)."""

    def create_session(self, session: Any) -> Any:
        return super().create_session(replace(session, container=PROJECT))


def test_a_project_session_whose_profile_has_no_tools_gets_the_server_and_a_key(
    tmp_path: Path,
):
    w = world(tmp_path, store=_InProject())
    w.service.start_runner("engine-1")
    try:
        session = started(w, "fake")
        assert session.container == PROJECT and session.profile.tools == ()
        record = session.mcp_key
        assert record is not None and w.keys.minted == [record.key_id]
        assert w.keys.tools[record.key_id] == WORK_TOOLS
        turn_of(w.service, session.id, "servers")
        assert json.loads(said(w.service, session.id)) == {
            "mcp_servers": [
                {"name": "abi", "url": MCP_URL, "headers": ["Authorization"]}
            ]
        }
    finally:
        w.service.stop_runner()


def test_a_rotated_key_of_a_project_session_keeps_the_work_tools(tmp_path: Path):
    w = world(tmp_path, store=_InProject())
    w.service.start_runner("engine-1")
    try:
        session = started(w, "fake")
        assert session.mcp_key is not None
        w.clock.advance(4 * HOUR)
        assert w.service.runner.renew_keys() == [session.id]
        renewed = w.service.store.get_session(session.id).mcp_key
        assert renewed.key_id != session.mcp_key.key_id
        assert w.keys.tools[renewed.key_id] == WORK_TOOLS
    finally:
        w.service.stop_runner()


# -- the key ends with the agent ----------------------------------------------------


def _revoked(w: World, key_id: str, reason: str) -> None:
    wait_for(lambda: not w.keys.is_active(key_id), what="the revocation")
    revoked = [e for e in w.audit if isinstance(e, AgentSessionMcpKeyRevoked)]
    assert (key_id, reason) in [(e.key_id, e.reason) for e in revoked]


def test_a_close_revokes_the_key_and_the_route_refuses_it_at_once(tmp_path: Path):
    w = world(tmp_path)
    w.service.start_runner("engine-1")
    try:
        session = started(w)
        resource = resource_of(session)
        assert w.service.mcp_session(resource).id == session.id
        w.service.close(session.id)
        _revoked(w, session.mcp_key.key_id, "agent stopped")
        assert w.service.store.get_session(session.id).mcp_key is None
        with pytest.raises(McpKeyRefusedError):
            w.service.mcp_session(resource)
    finally:
        w.service.stop_runner()


def test_an_idle_stop_revokes_the_key_and_a_resume_mints_a_new_one(tmp_path: Path):
    w = world(tmp_path, idle_stop_seconds=60)
    w.service.start_runner("engine-1")
    try:
        session = started(w)
        resource = resource_of(session)
        w.clock.advance(61)
        assert w.service.runner.check_idle() == [session.id]
        _revoked(w, session.mcp_key.key_id, "agent stopped")
        stopped = w.service.store.get_session(session.id)
        assert stopped.state == SessionState.STOPPED and stopped.mcp_key is None
        with pytest.raises(McpKeyRefusedError):
            w.service.mcp_session(resource)
        w.service.resume(session.id)
        wait_state(w.service, session.id, "idle")
        resumed = w.service.store.get_session(session.id)
        assert resumed.mcp_key is not None
        assert resumed.mcp_key.key_id != session.mcp_key.key_id
        assert w.service.mcp_session(resource_of(resumed)).id == session.id
        turn_of(w.service, session.id, "servers")  # loaded with the server again
        assert json.loads(said(w.service, session.id))["mcp_servers"][0]["name"] == (
            "abi"
        )
    finally:
        w.service.stop_runner()


def test_an_agent_that_exits_has_its_key_revoked(tmp_path: Path):
    w = world(tmp_path)
    w.service.start_runner("engine-1")
    try:
        session = started(w)
        turn = w.service.prompt(session.id, "exit")
        assert wait_turn_end(w.service, session.id, turn).data["stop_reason"] == (
            "error"
        )
        wait_state(w.service, session.id, "stopped")
        _revoked(w, session.mcp_key.key_id, "agent stopped")
        with pytest.raises(McpKeyRefusedError):
            w.service.mcp_session(resource_of(session))
    finally:
        w.service.stop_runner()


class _NoHeaders(CredentialDeliveryInMemoryAdapter):
    def mcp_headers(self, session: Any, key: str | None) -> dict[str, str]:
        raise RuntimeError("no headers here")


def test_a_start_that_fails_after_the_mint_revokes_the_key(tmp_path: Path):
    w = world(tmp_path, delivery=_NoHeaders())
    w.service.start_runner("engine-1")
    try:
        session = w.service.start(workspace_id="ws-1", profile_id="tooled")
        wait_state(w.service, session.id, "failed")
        assert len(w.keys.minted) == 1
        _revoked(w, w.keys.minted[0], "agent stopped")
        assert w.service.store.get_session(session.id).mcp_key is None
    finally:
        w.service.stop_runner()


def test_an_engine_shutdown_revokes_the_key(tmp_path: Path):
    w = world(tmp_path)
    w.service.start_runner("engine-1")
    session = started(w)
    w.service.stop_runner()
    assert not w.keys.is_active(session.mcp_key.key_id)
    stopped = w.service.store.get_session(session.id)
    assert stopped.state == SessionState.STOPPED and stopped.mcp_key is None


def test_a_new_engine_revokes_the_key_of_a_crashed_engine(tmp_path: Path):
    adapter = DocumentSecondaryAdapterSQLite(str(tmp_path / "documents.sqlite"))
    root = DocumentService._for_engine(adapter)

    def store() -> SessionStoreDocumentAdapter:
        made = SessionStoreDocumentAdapter()
        made.wire_services(SimpleNamespace(document=root))
        return made

    agents = str(tmp_path / "agents")
    first = world(
        tmp_path,
        store=store(),
        transport=AgentTransportInMemoryAdapter(state_root=agents),
    )
    first.service.start_runner("engine-1")
    session = started(first)
    key_id = session.mcp_key.key_id
    runner = first.service.runner
    loop = runner._loop
    loop.call_soon_threadsafe(loop.stop)  # a crash: nothing more is written
    runner._thread.join(timeout=5)
    runner._loop = None
    runner.instance_id = None
    assert first.service.store.get_session(session.id).mcp_key is not None

    second = world(
        tmp_path,
        store=store(),
        transport=AgentTransportInMemoryAdapter(state_root=agents),
    )
    second.service.runner.mcp_keys = first.keys  # one IAM for both engines
    second.service.start_runner("engine-2")
    try:
        assert not first.keys.is_active(key_id)
        cleaned = second.service.store.get_session(session.id)
        assert cleaned.state == SessionState.STOPPED and cleaned.mcp_key is None
        revoked = [e for e in second.audit if isinstance(e, AgentSessionMcpKeyRevoked)]
        assert [(e.key_id, e.reason) for e in revoked] == [(key_id, "engine restart")]
    finally:
        second.service.stop_runner()
        adapter.close()


# -- renewal -------------------------------------------------------------------------

GRACE = 60.0  # RunnerSettings.mcp_key_grace_seconds


def test_a_key_past_half_its_life_is_rotated_and_the_old_one_ends_after_its_grace(
    tmp_path: Path, logs: list[str]
):
    w = world(tmp_path)
    w.service.start_runner("engine-1")
    try:
        session = started(w)
        old, old_value = session.mcp_key, w.delivery.current[session.id]
        w.clock.advance(3 * HOUR)
        assert w.service.runner.renew_keys() == []  # not yet half its life
        w.clock.advance(1 * HOUR)
        assert w.service.runner.renew_keys() == [session.id]
        renewed = w.service.store.get_session(session.id)
        assert renewed.mcp_key.key_id != old.key_id
        assert renewed.mcp_key.previous.key_id == old.key_id
        assert renewed.state == SessionState.IDLE
        assert w.delivery.rotated == [session.id]
        new_value = w.delivery.current[session.id]
        assert new_value != old_value and w.keys.active[new_value][0] == session.id
        # During its grace the agent may still send the old key: both work.
        assert w.service.mcp_session(resource_of(session)).id == session.id
        assert w.service.mcp_session(resource_of(renewed)).id == session.id
        assert w.keys.is_active(old.key_id)
        w.clock.advance(GRACE)
        with pytest.raises(McpKeyRefusedError):  # past its grace
            w.service.mcp_session(resource_of(session))
        assert w.service.runner.renew_keys() == []  # ends the grace
        _revoked(w, old.key_id, "renewed")
        assert w.service.store.get_session(session.id).mcp_key.previous is None
        assert w.service.mcp_session(resource_of(renewed)).id == session.id
        assert len(w.service.runner.transport.opened) == 1  # the same agent
        assert_no_value(w, session.id, [old_value, new_value], logs)
    finally:
        w.service.stop_runner()


def test_a_stop_during_the_grace_revokes_both_keys(tmp_path: Path):
    w = world(tmp_path)
    w.service.start_runner("engine-1")
    try:
        session = started(w)
        w.clock.advance(4 * HOUR)
        assert w.service.runner.renew_keys() == [session.id]
        renewed = w.service.store.get_session(session.id).mcp_key
        w.service.close(session.id)
        _revoked(w, session.mcp_key.key_id, "agent stopped")
        _revoked(w, renewed.key_id, "agent stopped")
        assert w.keys.active == {}
    finally:
        w.service.stop_runner()


class _RotationFails(CredentialDeliveryInMemoryAdapter):
    def rotate(self, session: Any, key: str) -> bool:
        return False if self.rotates_live else super().rotate(session, key)


def test_a_failed_rotation_keeps_the_old_key_and_tries_again_later_each_time(
    tmp_path: Path,
):
    w = world(tmp_path, delivery=_RotationFails())
    w.service.start_runner("engine-1")
    try:
        session = started(w)
        w.clock.advance(4 * HOUR)
        assert w.service.runner.renew_keys() == []
        kept = w.service.store.get_session(session.id)
        assert kept.mcp_key == session.mcp_key
        assert w.keys.is_active(session.mcp_key.key_id)
        _revoked(w, w.keys.minted[1], "rotation failed")
        assert w.service.mcp_session(resource_of(session)).id == session.id
        # No loop at each check: the next try is later, then twice as late.
        assert w.service.runner.renew_keys() == []
        assert len(w.keys.minted) == 2
        w.clock.advance(60)
        w.service.runner.renew_keys()
        assert len(w.keys.minted) == 3
        w.clock.advance(60)
        w.service.runner.renew_keys()
        assert len(w.keys.minted) == 3
        w.clock.advance(60)
        w.service.runner.renew_keys()
        assert len(w.keys.minted) == 4
        assert w.keys.active.keys() == {w.delivery.current[session.id]}
    finally:
        w.service.stop_runner()


def test_rotations_that_keep_failing_restart_the_agent_near_the_keys_expiry(
    tmp_path: Path,
):
    w = world(tmp_path, delivery=_RotationFails())
    w.service.start_runner("engine-1")
    try:
        session = started(w)
        w.clock.advance(4 * HOUR)
        assert w.service.runner.renew_keys() == []  # a failed rotation
        w.clock.advance(2 * HOUR + 1)  # less than a quarter of its life left
        assert w.service.runner.renew_keys() == [session.id]
        wait_for(
            lambda: len(w.service.runner.transport.opened) == 2, what="the new agent"
        )
        wait_for(
            lambda: (
                w.service.store.get_session(session.id).state == SessionState.IDLE
                and (w.service.store.get_session(session.id).mcp_key or session.mcp_key)
                != session.mcp_key
            ),
            what="the new key",
        )
        assert not w.keys.is_active(session.mcp_key.key_id)
    finally:
        w.service.stop_runner()


def test_with_no_rotation_the_agent_restarts_between_turns_with_a_new_key(
    tmp_path: Path,
):
    w = world(tmp_path, rotates=False)
    w.service.start_runner("engine-1")
    try:
        session = started(w)
        turn = w.service.prompt(session.id, "hold")
        wait_state(w.service, session.id, "running")
        w.clock.advance(4 * HOUR)
        assert w.service.runner.renew_keys() == []  # a turn runs: not now
        assert w.keys.is_active(session.mcp_key.key_id)
        w.service.cancel(session.id)
        wait_turn_end(w.service, session.id, turn)
        wait_state(w.service, session.id, "idle")

        assert w.service.runner.renew_keys() == [session.id]
        _revoked(w, session.mcp_key.key_id, "agent stopped")
        wait_for(
            lambda: len(w.service.runner.transport.opened) == 2,
            what="the new agent",
        )
        wait_for(
            lambda: (
                w.service.store.get_session(session.id).state == SessionState.IDLE
                and w.service.store.get_session(session.id).mcp_key is not None
                and w.service.store.get_session(session.id).mcp_key.key_id
                != session.mcp_key.key_id
            ),
            what="the new key",
        )
        details = [
            e.data.get("detail")
            for e in of_kind(w.service, session.id, EventKind.STATUS)
        ]
        assert "key renewal" in details
        assert w.delivery.rotated == []
        renewed = w.service.store.get_session(session.id)
        assert w.service.mcp_session(resource_of(renewed)).id == session.id
        with pytest.raises(McpKeyRefusedError):
            w.service.mcp_session(resource_of(session))
        turn_of(w.service, session.id, "servers")  # session/load gave the server
        assert json.loads(said(w.service, session.id))["mcp_servers"][0]["name"] == (
            "abi"
        )
    finally:
        w.service.stop_runner()


def test_a_key_renewal_restart_that_the_offer_refuses_leaves_the_session_stopped(
    tmp_path: Path,
):
    w = world(tmp_path, rotates=False)
    w.service.start_runner("engine-1")
    try:
        session = started(w)
        w.service.offers.feature = False  # the workspace stops offering it
        w.clock.advance(4 * HOUR)
        assert w.service.runner.renew_keys() == [session.id]
        _revoked(w, session.mcp_key.key_id, "agent stopped")
        wait_state(w.service, session.id, "stopped")
        stopped = w.service.store.get_session(session.id)
        # As an idle stop leaves it: no engine, no session key, no turn.
        assert (stopped.runner, stopped.mcp_key, stopped.current_turn_id) == (
            None,
            None,
            None,
        )
        refusals = [
            e.data
            for e in of_kind(w.service, session.id, EventKind.ERROR)
            if e.data.get("code") == "offer_refused"
        ]
        assert [r["reason"] for r in refusals] == ["FEATURE_NOT_OFFERED"]
        assert len(w.service.runner.transport.opened) == 1  # no new agent
        assert w.service.runner.renew_keys() == []  # nothing live to renew
        with pytest.raises(McpKeyRefusedError):
            w.service.mcp_session(resource_of(session))
        # Offered again: a prompt loads the session in a new agent.
        w.service.offers.feature = True
        turn = w.service.prompt(session.id, "text")
        wait_turn_end(w.service, session.id, turn)
        assert len(w.service.runner.transport.opened) == 2
    finally:
        w.service.stop_runner()


def test_an_agent_that_cannot_load_is_never_restarted_for_its_key(tmp_path: Path):
    w = world(tmp_path, rotates=False)
    w.service.start_runner("engine-1")
    try:
        session = started(w, "no-load")
        assert session.agent is not None and not session.agent.load_session
        w.clock.advance(4 * HOUR)
        assert w.service.runner.renew_keys() == []
        w.clock.advance(60)
        assert w.service.runner.renew_keys() == []  # no new try: it cannot
        assert len(w.service.runner.transport.opened) == 1
        assert w.service.store.get_session(session.id).state == SessionState.IDLE
        assert w.keys.is_active(session.mcp_key.key_id)  # until it expires
        turn_of(w.service, session.id, "mode")  # the agent still answers
        assert said(w.service, session.id).startswith("mode: ")
    finally:
        w.service.stop_runner()


# -- no key stays active with no session that names it ------------------------------


class _SlowKeys(McpSessionKeyInMemoryAdapter):
    """A mint that waits until the test lets it go."""

    def __init__(self) -> None:
        super().__init__()
        self.started = threading.Event()
        self.release = threading.Event()

    def mint(self, session: Any, **kwargs: Any) -> Any:
        self.started.set()
        assert self.release.wait(15)
        return super().mint(session, **kwargs)


def test_a_close_during_the_mint_revokes_the_key_the_mint_makes(tmp_path: Path):
    w = world(tmp_path)
    slow = _SlowKeys()
    w.service.runner.mcp_keys = w.keys = slow
    w.service.start_runner("engine-1")
    try:
        session = w.service.start(workspace_id="ws-1", profile_id="tooled")
        assert slow.started.wait(15)
        closing = threading.Thread(target=w.service.close, args=(session.id,))
        closing.start()
        wait_state(w.service, session.id, "closed")
        slow.release.set()
        closing.join(15)
        wait_for(lambda: len(slow.minted) == 1, what="the mint")
        wait_for(lambda: slow.active == {}, what="the revocation")
        assert slow.revoked == slow.minted
        assert w.service.store.get_session(session.id).mcp_key is None
    finally:
        slow.release.set()
        w.service.stop_runner()


class _FailOnce:
    """A store whose next session write with a new key fails once."""

    def __init__(self, store: Any) -> None:
        self._store = store
        self.armed = False

    def __getattr__(self, name: str) -> Any:
        return getattr(self._store, name)

    def put_session(self, session: Any) -> Any:
        if self.armed and session.mcp_key is not None and session.mcp_key.previous:
            self.armed = False
            raise RuntimeError("store down")
        return self._store.put_session(session)


def test_a_failed_write_during_a_renewal_keeps_the_old_key_and_revokes_the_new(
    tmp_path: Path,
):
    from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreInMemoryAdapter import (
        SessionStoreInMemoryAdapter,
    )

    store = _FailOnce(SessionStoreInMemoryAdapter())
    w = world(tmp_path, store=store)
    w.service.start_runner("engine-1")
    try:
        session = started(w)
        w.clock.advance(4 * HOUR)
        store.armed = True
        assert w.service.runner.renew_keys() == []
        assert len(w.keys.minted) == 2
        _revoked(w, w.keys.minted[1], "not recorded")
        assert w.keys.is_active(session.mcp_key.key_id)
        assert w.delivery.rotated == []  # the delivery never got it
        assert w.service.mcp_session(resource_of(session)).id == session.id
        w.clock.advance(60)  # the next try, soon (not in 4 hours)
        assert w.service.runner.renew_keys() == [session.id]
    finally:
        w.service.stop_runner()


class _FailPutBack(_FailOnce):
    """A store whose write of a key with no previous one fails once."""

    def put_session(self, session: Any) -> Any:
        key = session.mcp_key
        if self.armed and key is not None and key.previous is None:
            self.armed = False
            raise RuntimeError("store down")
        return self._store.put_session(session)


def test_a_failed_rotation_whose_write_back_fails_keeps_the_agents_key(
    tmp_path: Path,
):
    """One failure is counted, and the grace's end never revokes the key that
    the agent holds."""
    from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreInMemoryAdapter import (
        SessionStoreInMemoryAdapter,
    )

    store = _FailPutBack(SessionStoreInMemoryAdapter())
    w = world(tmp_path, store=store, delivery=_RotationFails())
    w.service.start_runner("engine-1")
    try:
        session = started(w)
        w.clock.advance(4 * HOUR)
        store.armed = True
        assert w.service.runner.renew_keys() == []
        _revoked(w, w.keys.minted[1], "rotation failed")
        assert w.service.runner._lives[session.id].mcp_failures == 1
        w.clock.advance(GRACE + 1)
        w.service.runner.renew_keys()  # no grace to end: the agent's key stays
        assert w.keys.is_active(session.mcp_key.key_id)
        assert w.service.mcp_session(resource_of(session)).id == session.id
    finally:
        w.service.stop_runner()


def test_an_agent_without_http_mcp_gets_no_server_and_no_live_key(tmp_path: Path):
    w = world(tmp_path)
    w.service.start_runner("engine-1")
    try:
        session = started(w, "no-http")
        assert session.mcp_key is None
        assert len(w.keys.minted) == 1  # made before the launch, then revoked
        _revoked(w, w.keys.minted[0], "no HTTP MCP")
        assert w.keys.active == {}
        turn_of(w.service, session.id, "servers")
        assert json.loads(said(w.service, session.id)) == {"mcp_servers": []}
    finally:
        w.service.stop_runner()


# -- the MCP route's check ----------------------------------------------------------


def test_the_route_takes_only_the_current_key_of_a_live_session(tmp_path: Path):
    w = world(tmp_path)
    w.service.start_runner("engine-1")
    try:
        session = started(w)
        other = started(w)
        assert w.service.mcp_session(resource_of(session)).id == session.id
        for wrong in (
            None,
            "",
            "agent_session/nope/ref",
            mcp_resource(session.id, other.mcp_key.ref),  # another session's key
            mcp_resource("ses_missing", session.mcp_key.ref),
        ):
            with pytest.raises(McpKeyRefusedError) as refused:
                w.service.mcp_session(wrong)
            assert refused.value.status == 401
        w.clock.advance(8 * HOUR + 1)  # past its expiry
        with pytest.raises(McpKeyRefusedError):
            w.service.mcp_session(resource_of(session))
    finally:
        w.service.stop_runner()


# -- the tool ask -------------------------------------------------------------------


def test_ask_writes_a_question_and_its_answer_during_a_turn(tmp_path: Path):
    w = world(tmp_path)
    w.service.start_runner("engine-1")
    try:
        session = started(w)
        with pytest.raises(NoTurnError):
            w.service.ask(session.id, "Which colour?")
        turn = w.service.prompt(session.id, "hold")
        wait_state(w.service, session.id, "running")
        request_id = w.service.ask(session.id, "Which colour?", choices=["red", "blue"])
        question = wait_request(w.service, session.id, EventKind.QUESTION)
        assert question.data["request_id"] == request_id
        assert question.data["message"] == "Which colour?"
        assert question.data["schema"]["properties"]["answer"]["enum"] == [
            "red",
            "blue",
        ]
        wait_state(w.service, session.id, "waiting")
        w.service.answer(
            session.id,
            request_id,
            Answer(action="accept", content={"answer": "red"}),
        )
        answer = wait_request(w.service, session.id, EventKind.QUESTION_ANSWER)
        assert answer.data["request_id"] == request_id
        assert answer.data["action"] == "accept"
        assert answer.data["content"] == {"answer": "red"}
        wait_state(w.service, session.id, "running")
        w.service.cancel(session.id)
        wait_turn_end(w.service, session.id, turn)
    finally:
        w.service.stop_runner()


def test_a_cancel_closes_an_open_question(tmp_path: Path):
    w = world(tmp_path)
    w.service.start_runner("engine-1")
    try:
        session = started(w)
        turn = w.service.prompt(session.id, "hold")
        wait_state(w.service, session.id, "running")
        request_id = w.service.ask(session.id, "Go on?")
        wait_state(w.service, session.id, "waiting")
        w.service.cancel(session.id)
        wait_turn_end(w.service, session.id, turn)
        answer = of_kind(w.service, session.id, EventKind.QUESTION_ANSWER)[-1]
        assert answer.data["request_id"] == request_id
        assert answer.data["action"] == "cancel"
        assert w.service.store.get_session(session.id).open_requests == ()
    finally:
        w.service.stop_runner()


@pytest.mark.parametrize(
    ("message", "choices"),
    [
        ("", None),
        ("x" * 4001, None),
        ("Which?", ["a", "a"]),
        ("Which?", [""]),
        ("Which?", ["c"] * 21),
    ],
)
def test_ask_refuses_a_question_out_of_bounds(
    tmp_path: Path, message: str, choices: list[str] | None
):
    w = world(tmp_path)
    w.service.start_runner("engine-1")
    try:
        session = started(w)
        with pytest.raises(InvalidContentError):
            w.service.ask(session.id, message, choices=choices)
    finally:
        w.service.stop_runner()

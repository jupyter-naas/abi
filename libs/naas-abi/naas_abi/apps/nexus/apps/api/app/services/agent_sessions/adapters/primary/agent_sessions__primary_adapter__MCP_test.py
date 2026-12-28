"""ABI's MCP route for the agents of agent sessions, end to end: Nexus's real
identity middleware and credentials, the engine's IAM (session keys are
personal keys of the session's owner), the core service with the fake ACP
agent, and the route served by ``uvicorn``. The fake agent gets the route in
its ``session/new`` and calls its tools with its session key.

The gateway's in-process path is replaced by a fake one (``_gateway``): the
agents ``aia`` and ``scout`` of the module ``acme.agents``. No role holds a
module's agent: a policy lets ``alice`` use ``aia`` in ``ws-1``, not ``scout``.
"""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary import (
    agent_sessions__primary_adapter__FastAPI as routes,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary import (
    agent_sessions__primary_adapter__MCP as mcp_routes,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.testing import (
    FAKE_PROGRAM,
    FAKE_SPEC,
    WITHOUT_FEATURE,
    Served,
    build_service,
    document_root,
    sessions_iam,
    wait_for,
)
from naas_abi.apps.nexus.apps.api.app.services.auth import credentials
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_auth_service,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.port import AuthUserRecord
from naas_abi.apps.nexus.apps.api.app.services.auth.service import AuthService
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.testing import principal_of
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import ModuleScope
from naas_abi.apps.nexus.apps.api.app.services.iam.names import (
    SERVICE,
    WORKSPACE,
    workspace_container,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_events.middleware import (
    RequestIdentityMiddleware,
)
from naas_abi_core import logger
from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    service_account,
    use_call_context,
    user,
)
from naas_abi_core.services.agent_session.adapters.secondary.CredentialDeliveryAdapters import (  # noqa: E501
    CredentialDeliveryInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.McpSessionKeyAdapters import (  # noqa: E501
    McpSessionKeyIAMAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.ProfileStoreDocumentAdapter import (  # noqa: E501
    ProfileStoreDocumentAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.session_codec import (
    session_to_data,
)
from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import FakeClock
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    Answer,
    EventKind,
)
from naas_abi_core.services.agent_session.AgentSessionRunner import RunnerSettings
from naas_abi_core.services.agent_session.McpKeyPorts import ASK, LIST_AGENTS
from naas_abi_core.services.agent_session.McpKeyPorts import WORK_TOOLS as TASK_TOOL_NAMES
from naas_abi_core.services.agent_session.ProfileService import ProfileCatalog
from naas_abi_core.services.iam.IAMPorts import TOKEN_TYPE_API_KEY, TokenExchange
from sse_starlette.sse import AppStatus

MCP_PATH = "/api/agent-sessions/mcp"
MODULE = "acme.agents"
AGENTS = {
    "aia": ModuleScope("agent", MODULE, "Aia"),
    "scout": ModuleScope("agent", MODULE, "Scout"),
}


# -- a fake gateway: two agents of one module, an answer that echoes ------------------


class FakeGateway:
    ChatMessage = SimpleNamespace

    def __init__(self) -> None:
        self.turns: list[dict[str, Any]] = []

    @staticmethod
    def _model_scopes() -> dict[str, ModuleScope]:
        return dict(AGENTS)

    @staticmethod
    def _list_agent_model_ids() -> list[str]:
        return sorted(AGENTS)

    @staticmethod
    def _agent_scope_of(model: str) -> tuple[str, ModuleScope] | None:
        scope = AGENTS.get(model)
        return (f"{MODULE}/{scope.name}", scope) if scope else None

    @staticmethod
    async def _usable_classes(owner: Any, workspace: str) -> frozenset[str]:
        return frozenset(f"{MODULE}/{s.name}" for s in AGENTS.values())

    async def _stream_agent_text(
        self, model: str, messages: list[Any], thread_id: str, **kwargs: Any
    ) -> AsyncIterator[str]:
        self.turns.append({"model": model, "thread_id": thread_id, **kwargs})
        for part in (model, " heard: ", messages[-1].content):
            yield part


# -- the world -------------------------------------------------------------------------


def tooled_profiles() -> ProfileCatalog:
    """``fake`` with no tools, ``tooled`` with ``list_agents`` and ``ask``."""
    return ProfileCatalog(
        programs=[FAKE_PROGRAM],
        builtins=[
            ("fake", FAKE_SPEC),
            ("tooled", replace(FAKE_SPEC, name="Tooled", tools=(LIST_AGENTS, ASK))),
        ],
        store=ProfileStoreDocumentAdapter(),
    )


@dataclass
class World:
    nexus: Any
    service: Any
    served: Served
    delivery: CredentialDeliveryInMemoryAdapter
    clock: FakeClock
    gateway: FakeGateway
    logs: list[str]

    @property
    def mcp_url(self) -> str:
        return self.served.url + MCP_PATH

    def user_id(self, name: str = "alice") -> str:
        """The id Nexus's credentials name the user by (what a session's
        owner is, and what the session key's token names)."""
        iam = self.nexus.iam
        with as_service_account("api"):
            return iam.user_name(iam.get_principal(principal_of(self.nexus, name)))

    def as_user(self, name: str = "alice", container: str | None = None) -> Any:
        return use_call_context(
            CallContext(
                principal=service_account("api"),
                on_behalf_of=user(self.user_id(name)),
                container=container or self.nexus.iam.container(SERVICE, WORKSPACE, "ws-1"),
            )
        )

    def project(self, project_id: str = "7") -> str:
        """A project container in ``ws-1``, registered as the work service does."""
        with as_service_account("engine"):
            return self.nexus.iam.register_container(
                "work", "project", project_id, parent=workspace_container("org-1", "ws-1")
            ).name

    def start(
        self, profile_id: str = "tooled", name: str = "alice", container: str | None = None
    ) -> Any:
        """A session of ``name`` in ``ws-1``, started in ``container`` (the
        workspace's by default; a project's, as a work run starts one)."""
        with self.as_user(name, container):
            session = self.service.start(workspace_id="ws-1", profile_id=profile_id)
        self.wait_state(session.id, "idle")
        return self.service.store.get_session(session.id)

    def wait_state(self, session_id: str, state: str) -> None:
        wait_for(
            lambda: self.service.store.get_session(session_id).state.value == state,
            what=f"state {state}",
        )

    def turn(self, session_id: str, prompt: str, name: str = "alice") -> str:
        with self.as_user(name):
            turn = self.service.prompt(session_id, prompt)
        end = self.turn_end(session_id, turn)
        assert end.data["stop_reason"] == "end_turn", end.data
        return self.said(session_id)

    def turn_end(self, session_id: str, turn: str) -> Any:
        return wait_for(
            lambda: next(
                (
                    e
                    for e in self.events(session_id, EventKind.TURN_END)
                    if e.data.get("turn_id") == turn
                ),
                None,
            ),
            timeout=30,
            what=f"the end of turn {turn}",
        )

    def events(self, session_id: str, kind: EventKind | None = None) -> list[Any]:
        found = self.service.store.read_events(session_id, limit=1000)
        return [e for e in found if kind is None or e.kind == kind]

    def said(self, session_id: str) -> str:
        return self.events(session_id, EventKind.TEXT)[-1].data["text"]

    def key(self, session_id: str) -> str:
        return self.delivery.current[session_id]

    def post(self, value: str, path: str = MCP_PATH) -> httpx.Response:
        """An MCP ``initialize``: the route answers it only for a good key."""
        return httpx.post(
            self.served.url + path,
            headers={
                "Authorization": f"Bearer {value}",
                "Accept": "application/json, text/event-stream",
            },
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "1"},
                },
            },
            timeout=30,
        )

    def call(self, value: str, tool: str, arguments: dict[str, Any] | None = None) -> Any:
        return asyncio.run(_call(self.mcp_url, value, tool, arguments or {}))

    def tools(self, value: str) -> set[str]:
        return asyncio.run(_tools(self.mcp_url, value))


async def _call(url: str, value: str, tool: str, arguments: dict[str, Any]) -> Any:
    transport = StreamableHttpTransport(url, headers={"Authorization": f"Bearer {value}"})
    async with Client(transport) as client:
        return await client.call_tool(tool, arguments, raise_on_error=False)


async def _tools(url: str, value: str) -> set[str]:
    transport = StreamableHttpTransport(url, headers={"Authorization": f"Bearer {value}"})
    async with Client(transport) as client:
        return {tool.name for tool in await client.list_tools()}


def _text(result: Any) -> str:
    return "".join(getattr(block, "text", "") for block in result.content)


def _app(service: Any) -> FastAPI:
    app = FastAPI()
    app.add_middleware(RequestIdentityMiddleware)
    app.include_router(mcp_routes.router, prefix="/api/agent-sessions")
    app.include_router(routes.router, prefix="/api/agent-sessions")
    app.state.agent_session = service
    adapter = AsyncMock()
    adapter.get_user_by_id.side_effect = lambda user_id: AuthUserRecord(
        id=user_id, email="x@example.com", name="X", created_at=datetime.utcnow()
    )
    app.dependency_overrides[get_auth_service] = lambda: AuthService(adapter=adapter)
    app.dependency_overrides[routes.get_agent_session_service] = lambda: service
    return app


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    lines: list[str] = []
    sink = logger.add(lambda message: lines.append(str(message)), level="DEBUG")
    gateway = FakeGateway()
    monkeypatch.setattr(mcp_routes, "_gateway", lambda: gateway)
    # The MCP transport answers with sse_starlette, whose exit event is one per
    # process and bound to the loop that made it: each test serves on a new loop.
    monkeypatch.setattr(AppStatus, "should_exit_event", None)
    with sessions_iam() as nexus, document_root(tmp_path) as root:
        nexus.allow(
            "alice",
            ["module:UseAgent"],
            [f"${{scope}}/module:agent/{MODULE}/Aia"],
            workspace_container("org-1", "ws-1"),
        )
        previous = credentials.configure_iam(lambda: nexus.iam)
        clock = FakeClock(datetime.now(UTC))
        delivery = CredentialDeliveryInMemoryAdapter()
        service = build_service(
            tmp_path,
            nexus,
            root,
            profiles=tooled_profiles(),
            credentials=delivery,
            mcp_keys=McpSessionKeyIAMAdapter(nexus.iam),
            clock=clock,
            settings=RunnerSettings(idle_check_seconds=0, idle_stop_seconds=60),
        )
        served = Served(_app(service))
        service.mcp_url = service.runner.mcp_url = served.url + MCP_PATH
        try:
            with served:
                service.start_runner("engine-1")
                try:
                    yield World(nexus, service, served, delivery, clock, gateway, lines)
                finally:
                    service.stop_runner()
        finally:
            credentials.configure_iam(previous)
            logger.remove(sink)


def _no_value_anywhere(world: World, session_id: str, values: list[str]) -> None:
    stored = json.dumps(session_to_data(world.service.store.get_session(session_id)), default=str)
    written = json.dumps([e.data for e in world.events(session_id)])
    for value in values:
        assert value not in stored and value not in written
        assert all(value not in line for line in world.logs)


# -- the agent calls ABI's tools with its session key -----------------------------------


def test_the_agent_gets_abis_mcp_server_and_lists_the_agents_with_its_key(world: World):
    session = world.start()
    servers = json.loads(world.turn(session.id, "servers"))["mcp_servers"]
    assert servers == [{"name": "abi", "url": world.mcp_url, "headers": ["Authorization"]}]

    said = world.turn(session.id, "agents")
    assert said.startswith("list_agents: ")
    answer = json.loads(said.removeprefix("list_agents: "))
    assert answer["is_error"] is False
    # ``scout`` is an agent of the engine, and alice may not use it.
    assert answer["data"] == {"result": ["aia"]}
    _no_value_anywhere(world, session.id, [world.key(session.id)])


def test_only_the_profiles_tools_are_listed(world: World):
    session = world.start()
    assert world.tools(world.key(session.id)) == {LIST_AGENTS, ASK}
    refused = world.call(world.key(session.id), "ask_agent", {"agent": "aia", "message": "hi"})
    assert refused.is_error


def test_ask_agent_runs_a_turn_as_the_user_in_the_sessions_workspace(world: World):
    _all_tools(world)
    session = world.start("all-tools")
    result = world.call(world.key(session.id), "ask_agent", {"agent": "aia", "message": "hello"})
    assert not result.is_error, _text(result)
    answer = json.loads(_text(result))
    assert answer["agent"] == "aia" and answer["answer"] == "aia heard: hello"
    turn = world.gateway.turns[-1]
    assert turn["thread_id"] == f"agent-session-{session.id}-{answer['conversation']}"
    again = world.call(
        world.key(session.id),
        "ask_agent",
        {"agent": "aia", "message": "more", "conversation": answer["conversation"]},
    )
    assert json.loads(_text(again))["conversation"] == answer["conversation"]
    assert world.gateway.turns[-1]["thread_id"] == turn["thread_id"]
    for agent in ("nobody", "scout"):  # scout: alice may not use it
        unknown = world.call(world.key(session.id), "ask_agent", {"agent": agent, "message": "x"})
        assert unknown.is_error and "Unknown agent" in _text(unknown)


def _all_tools(world: World) -> None:
    tools = replace(FAKE_SPEC, name="All", tools=(LIST_AGENTS, "ask_agent", ASK))
    with world.as_user("ada"):
        world.service.create_profile("all-tools", tools, workspace_id="ws-1")


def test_a_session_started_in_a_project_uses_the_tools_of_its_workspace(world: World):
    """A work run starts its session in a project of the workspace: its key
    reaches the workspace (the feature check, its agents), as a session started
    in the workspace does."""
    project = world.project()
    _all_tools(world)
    session = world.start("all-tools", container=project)
    assert session.container == project
    value = world.key(session.id)
    assert world.post(value).status_code == 200
    listed = world.call(value, LIST_AGENTS)
    assert not listed.is_error, _text(listed)
    assert listed.data == ["aia"]
    result = world.call(value, "ask_agent", {"agent": "aia", "message": "hello"})
    assert not result.is_error, _text(result)
    assert json.loads(_text(result))["answer"] == "aia heard: hello"
    scout = world.call(value, "ask_agent", {"agent": "scout", "message": "x"})
    assert scout.is_error and "Unknown agent" in _text(scout)


def test_a_profile_with_only_ask_reaches_the_route(world: World):
    """The route checks the workspace's feature for each request: a key whose
    tools need nothing else of the workspace may still make that check."""
    only_ask = replace(FAKE_SPEC, name="Ask", tools=(ASK,))
    with world.as_user("ada"):
        world.service.create_profile("only-ask", only_ask, workspace_id="ws-1")
    project = world.project()
    # In a project the session has the Work tools of its own task as well.
    for container, more in ((None, set()), (project, set(TASK_TOOL_NAMES))):
        session = world.start("only-ask", container=container)
        value = world.key(session.id)
        assert world.post(value).status_code == 200, container
        assert world.tools(value) == {ASK} | more


def test_a_user_without_the_feature_gets_404(world: World):
    """A key only narrows: the owner who may not use the feature gets 404, in
    the workspace and in a project of it. The answer says why: the agent has
    nothing else to tell its person."""
    project = world.project()
    for container in (None, project):
        session = world.start("tooled", name=WITHOUT_FEATURE, container=container)
        refused = world.post(world.key(session.id))
        assert refused.status_code == 404, container
        assert "may no longer use agent sessions" in refused.json()["detail"]


# -- the key stops working with its session --------------------------------------------


def _token_of(world: World, value: str) -> str:
    """A token the key buys (what a client caches)."""
    with as_service_account("api"):
        return world.nexus.iam.exchange_token(
            TokenExchange(subject_token=value, subject_token_type=TOKEN_TYPE_API_KEY, audience="")
        ).token


def test_after_a_close_the_key_and_its_token_get_401_at_once(world: World):
    session = world.start()
    value = world.key(session.id)
    token = _token_of(world, value)
    assert world.post(value).status_code == 200
    assert world.post(token).status_code == 200
    with world.as_user():
        world.service.close(session.id)
    assert world.post(value).status_code == 401
    # The token is still valid for minutes; the route refuses it at once.
    assert world.post(token).status_code == 401


def test_after_an_idle_stop_the_key_gets_401_and_a_resume_gives_a_new_one(world: World):
    session = world.start()
    value = world.key(session.id)
    token = _token_of(world, value)
    world.clock.advance(61)
    assert world.service.runner.check_idle() == [session.id]
    assert world.post(value).status_code == 401
    assert world.post(token).status_code == 401
    with world.as_user():
        world.service.resume(session.id)
    world.wait_state(session.id, "idle")
    fresh = world.key(session.id)
    assert fresh != value and world.post(fresh).status_code == 200
    said = world.turn(session.id, "agents")
    assert json.loads(said.removeprefix("list_agents: "))["is_error"] is False


def test_the_key_is_refused_on_every_other_route(world: World):
    session = world.start()
    value = world.key(session.id)
    for path in (
        f"/api/agent-sessions/{session.id}",
        f"/api/agent-sessions/{session.id}/events",
        "/api/agent-sessions?workspace_id=ws-1",
    ):
        response = httpx.get(
            world.served.url + path, headers={"Authorization": f"Bearer {value}"}, timeout=30
        )
        assert response.status_code in (401, 403), (path, response.text)


def test_another_credential_is_refused_on_the_route(world: World):
    world.start()
    with world.as_user():
        api_key = world.nexus.iam.create_key(world.user_id(), description="script").value
    assert world.post(api_key).status_code == 403
    assert world.post("not-a-key").status_code == 401


def test_a_key_acts_on_its_own_session_only(world: World):
    """The session is the key's, never the request's: a question asked with
    one session's key is written in that session, not in another one."""
    first, second = world.start(), world.start()
    with world.as_user():
        turns = [world.service.prompt(s.id, "hold") for s in (first, second)]
    world.wait_state(second.id, "running")
    outcome: dict[str, Any] = {}
    caller = threading.Thread(
        target=lambda: outcome.update(
            result=world.call(world.key(second.id), "ask", {"question": "Which one?"})
        ),
        daemon=True,
    )
    caller.start()
    question = _question(world, second.id)
    assert world.events(first.id, EventKind.QUESTION) == []
    with world.as_user():
        world.service.answer(second.id, question.data["request_id"], Answer(action="decline"))
    caller.join(30)
    assert json.loads(_text(outcome["result"])) == {"action": "decline"}
    with world.as_user():
        for session, turn in zip((first, second), turns, strict=True):
            world.service.cancel(session.id)
            world.turn_end(session.id, turn)


def test_a_renewed_key_works_and_the_old_one_gets_401_after_the_grace(world: World):
    session = world.start()
    old = world.key(session.id)
    world.clock.advance(4 * 3600 + 1)
    assert world.service.runner.renew_keys() == [session.id]
    new = world.key(session.id)
    assert new != old
    assert world.post(new).status_code == 200
    assert world.post(old).status_code == 200  # a call in flight still ends
    world.clock.advance(world.service.runner.settings.mcp_key_grace_seconds + 1)
    world.service.runner.renew_keys()  # ends the grace: the old key is revoked
    assert world.post(old).status_code == 401
    assert world.post(new).status_code == 200
    _no_value_anywhere(world, session.id, [old, new])


def test_revoking_the_users_tokens_ends_the_session_keys(world: World):
    session = world.start()
    value = world.key(session.id)
    assert world.post(value).status_code == 200
    alice = principal_of(world.nexus, "alice")
    assert asyncio.run(credentials.revoke_user_credentials(alice)) is True
    assert world.post(value).status_code == 401


# -- ask: a question to the user, answered with the answer operation --------------------


def _question(world: World, session_id: str) -> Any:
    return wait_for(
        lambda: (world.events(session_id, EventKind.QUESTION) or [None])[-1],
        timeout=30,
        what="the question",
    )


def test_ask_writes_a_question_and_the_answer_comes_back_as_the_tools_result(world: World):
    session = world.start()
    with world.as_user():
        turn = world.service.prompt(session.id, "ask")
    question = _question(world, session.id)
    assert question.data["message"] == "Which colour?"
    assert question.data["schema"]["properties"]["answer"]["enum"] == ["red", "blue"]
    with world.as_user():
        world.service.answer(
            session.id,
            question.data["request_id"],
            Answer(action="accept", content={"answer": "blue"}),
        )
    assert world.turn_end(session.id, turn).data["stop_reason"] == "end_turn"
    said = world.said(session.id)
    result = json.loads(said.removeprefix("ask: "))
    assert result["is_error"] is False
    assert json.loads(result["text"]) == {"action": "accept", "content": {"answer": "blue"}}


def test_a_cancel_of_the_turn_ends_the_ask_call(world: World):
    session = world.start()
    value = world.key(session.id)
    with world.as_user():
        turn = world.service.prompt(session.id, "hold")
    world.wait_state(session.id, "running")
    outcome: dict[str, Any] = {}

    def ask() -> None:
        outcome["result"] = world.call(value, "ask", {"question": "Go on?"})

    caller = threading.Thread(target=ask, daemon=True)
    caller.start()
    question = _question(world, session.id)
    with world.as_user():
        world.service.cancel(session.id)
    world.turn_end(session.id, turn)
    caller.join(30)
    assert not caller.is_alive(), "the ask call did not end"
    answer = json.loads(_text(outcome["result"]))
    assert answer["action"] == "cancel"
    closed = world.events(session.id, EventKind.QUESTION_ANSWER)[-1]
    assert closed.data["request_id"] == question.data["request_id"]
    assert closed.data["action"] == "cancel"
    world.wait_state(session.id, "idle")  # stored just after the turn's end


async def _call_and_go_away(url: str, value: str, tool: str, arguments: dict[str, Any]) -> None:
    """A client that gives up on its call (as an agent's tool timeout does) and
    closes its connection."""
    transport = StreamableHttpTransport(url, headers={"Authorization": f"Bearer {value}"})
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(3):
            async with Client(transport) as client:
                await client.call_tool(tool, arguments, raise_on_error=False)


def test_an_ask_call_that_ends_with_no_answer_withdraws_its_question(world: World):
    session = world.start()
    value = world.key(session.id)
    with world.as_user():
        turn = world.service.prompt(session.id, "hold")
    world.wait_state(session.id, "running")
    asyncio.run(_call_and_go_away(world.mcp_url, value, "ask", {"question": "Still there?"}))
    question = _question(world, session.id)
    request_id = question.data["request_id"]
    closed = wait_for(
        lambda: next(
            (
                e
                for e in world.events(session.id, EventKind.QUESTION_ANSWER)
                if e.data["request_id"] == request_id
            ),
            None,
        ),
        timeout=30,
        what="the question withdrawn",
    )
    assert (closed.data["action"], closed.data["by"]) == ("cancel", "service")
    world.wait_state(session.id, "running")  # the turn goes on, with no question
    assert world.service.store.get_session(session.id).open_requests == ()
    # The withdrawn question cannot be answered; the turn still ends.
    with world.as_user():
        with pytest.raises(Exception, match="not open"):
            world.service.answer(session.id, request_id, Answer(action="decline"))
        world.service.cancel(session.id)
    world.turn_end(session.id, turn)


def test_only_a_question_of_ask_is_withdrawn(world: World):
    """A permission request of the agent is not a question of ``ask``."""
    session = world.start()
    with world.as_user():
        turn = world.service.prompt(session.id, "permission")
    request = wait_for(
        lambda: (world.events(session.id, EventKind.PERMISSION) or [None])[-1],
        timeout=30,
        what="the permission request",
    )
    with world.as_user():
        assert world.service.withdraw_question(session.id, request.data["request_id"]) is False
        world.service.answer(session.id, request.data["request_id"], Answer(option_id="allow"))
    world.turn_end(session.id, turn)


def test_ask_with_no_turn_is_a_tool_error(world: World):
    session = world.start()
    result = world.call(world.key(session.id), "ask", {"question": "Now?"})
    assert result.is_error and "turn" in _text(result).lower()

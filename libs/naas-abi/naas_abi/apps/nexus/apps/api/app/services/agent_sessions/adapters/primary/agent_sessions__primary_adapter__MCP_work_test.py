"""The work agents' tools on ABI's MCP route, end to end: Nexus's identity
middleware and credentials, the engine's IAM, the core ``agent_session`` service
with the fake ACP agent and session keys, the core ``work`` service serving
(coordinators, threads and Masters composed for ``org-1``), a bus in this process
between them, a notification service as the people's inbox (the agent sessions'
items and the work service's), and the route served by ``uvicorn``. On SQLite, and
PostgreSQL with ``DOCUMENT_TEST_POSTGRES_DSN``.

The coordinators start the profile ``coordinator`` (tools ``coordinator`` and
``ask``), the Masters ``master``, and the runs ``run`` (which names the group
``coordinator`` too: a run's session must still get none of its tools). Each
agent calls its tools with its own session key, as the fake agent does.
"""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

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
    Served,
    document_root,
)
from naas_abi.apps.nexus.apps.api.app.services.auth import credentials
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_auth_service,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.port import AuthUserRecord
from naas_abi.apps.nexus.apps.api.app.services.auth.service import AuthService
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.testing import principal_of
from naas_abi.apps.nexus.apps.api.app.services.iam.names import SERVICE, WORKSPACE
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.identity_events.middleware import (
    RequestIdentityMiddleware,
)
from naas_abi.apps.nexus.apps.api.app.services.work.testing import PEOPLE, work_iam
from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    service_account,
    use_call_context,
    user,
)
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.agent_session.adapters.secondary.AgentTransportInMemoryAdapter import (  # noqa: E501
    AgentTransportInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.CredentialDeliveryAdapters import (  # noqa: E501
    CredentialDeliveryInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.LivePublisherAdapters import (
    LivePublisherBusAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.McpSessionKeyAdapters import (  # noqa: E501
    McpSessionKeyIAMAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.ProfileStoreDocumentAdapter import (  # noqa: E501
    ProfileStoreDocumentAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreDocumentAdapter import (  # noqa: E501
    SessionStoreDocumentAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
    FakeClock,
    OfferCheckStaticAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.WaitNotifierNotificationAdapter import (  # noqa: E501
    WaitNotifierNotificationAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    Answer,
    EventKind,
    TurnRunningError,
)
from naas_abi_core.services.agent_session.AgentSessionRunner import RunnerSettings
from naas_abi_core.services.agent_session.AgentSessionService import AgentSessionService
from naas_abi_core.services.agent_session.McpKeyPorts import ASK, COORDINATOR, MASTER
from naas_abi_core.services.agent_session.ProfilePorts import SecretSlot
from naas_abi_core.services.agent_session.ProfileService import ProfileCatalog
from naas_abi_core.services.agent_session.tests.own_logins import (
    KEY_ENV,
    LOGIN,
    ORG_KEY,
    add_login,
    login_services,
)
from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_core.services.notification.adapters.secondary.NotificationMemoryStore import (  # noqa: E501
    NotificationMemoryStore,
)
from naas_abi_core.services.notification.NotificationPorts import NEEDS_YOU, Notification, OpenGate
from naas_abi_core.services.notification.NotificationService import NotificationService
from naas_abi_core.services.object_storage.adapters.secondary.ObjectStorageSecondaryAdapterFS import (  # noqa: E501
    ObjectStorageSecondaryAdapterFS,
)
from naas_abi_core.services.object_storage.ObjectStorageService import ObjectStorageService
from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.coordinators.domain.models import CoordinatorKey, project_key
from naas_abi_core.services.work.host.history import InMemoryHistory
from naas_abi_core.services.work.host.host import WorkHost
from naas_abi_core.services.work.master.domain.models import MasterSettings
from naas_abi_core.services.work.runs.adapters.secondary.agent_session_runs import (
    AgentSessionRunEvents,
    AgentSessionRuns,
)
from naas_abi_core.services.work.runs.domain.agent_tools import group_tools
from naas_abi_core.services.work.store.change_events import OutboxChangeEvents
from naas_abi_core.services.work.store.documents import NAMESPACE, WorkStore
from naas_abi_core.services.work.WorkPorts import NewProject, NewTask, WorkBusy
from naas_abi_core.services.work.WorkService import WorkService
from sse_starlette.sse import AppStatus

MCP_PATH = "/api/agent-sessions/mcp"
WS = "ws-1"
# What the program of the work agents gives in ``session/new``: ABI's tools ask
# for no permission.
ALLOW_ABI = {"claudeCode": {"options": {"allowedTools": ["mcp__abi"]}}}
COORDINATOR_TOOLS = {t.name for t in group_tools(COORDINATOR)}
THREAD_ONLY = {"coordinator_follow", "coordinator_unfollow", "coordinator_wrap_up"}
MASTER_TOOLS = {t.name for t in group_tools(MASTER)}
# The fake agent's word in the build's first prompt: it asks its person a permission.
ASKS = "permission"
# The profile of a run's agent with the Work tools: that of the provider ``opencode`` here.
BUILDER = "builder"


class Audit:
    """The event service as the work service uses it: what it emitted, in order."""

    def __init__(self) -> None:
        self.emitted: list[Any] = []

    def emit(self, event: Any) -> None:
        self.emitted.append(event)

    def of(self, operation: str) -> list[Any]:
        return [event for event in self.emitted if event.operation == operation]


class LocalBus:
    """The bus's publish and subscribe in this process."""

    def __init__(self) -> None:
        self._subscribers: list[tuple[str, Callable[[bytes], None]]] = []
        self._lock = threading.Lock()

    def publish(self, topic: str, routing_key: str, payload: bytes) -> None:
        with self._lock:
            subscribers = [cb for t, cb in self._subscribers if t == topic]
        for callback in subscribers:
            callback(payload)

    def subscribe(self, topic: str, routing_key: str, callback: Callable[[bytes], None]) -> None:
        with self._lock:
            self._subscribers.append((topic, callback))


def _profiles() -> ProfileCatalog:
    """``run`` on the fake agent, which acts only on ``permission`` (its brief also
    says "ask": one request per turn); ``coordinator`` and ``master`` on the same
    agent, which acts only on ``meta`` (it echoes the briefs and the wakes, so a
    test's calls are the only ones) and gives ABI's tools no permission request;
    ``builder`` is ``run`` with no tool of its own, so its agent has the Work tools
    of its task. A
    coordinator and a Master run on their person's own login, so the work agent's
    program takes one."""
    program = replace(FAKE_PROGRAM, tools_meta=ALLOW_ABI)
    work_agent = replace(
        program,
        id="fake-work",
        name="Fake work agent",
        env={"FAKE_ACP_WORDS": "meta"},
        secrets=(SecretSlot(name="model_key", env=KEY_ENV, provider="fake-key", logins=(LOGIN,)),),
    )
    run_agent = replace(
        program, id="fake-run", name="Fake run agent", env={"FAKE_ACP_WORDS": "permission"}
    )
    on_work_agent = replace(FAKE_SPEC, program="fake-work", secrets={"model_key": ORG_KEY})
    return ProfileCatalog(
        programs=[program, work_agent, run_agent],
        builtins=[
            ("coordinator", replace(on_work_agent, name="Coordinator", tools=(COORDINATOR, ASK))),
            ("master", replace(on_work_agent, name="Master", tools=(MASTER, ASK))),
            (
                "run",
                replace(FAKE_SPEC, program="fake-run", name="Run", tools=(COORDINATOR, ASK)),
            ),
            (BUILDER, replace(FAKE_SPEC, program="fake-run", name="Builder")),
        ],
        store=ProfileStoreDocumentAdapter(),
    )


@dataclass
class World:
    nexus: NexusIam
    agent: AgentSessionService
    work: WorkService
    served: Served
    delivery: CredentialDeliveryInMemoryAdapter
    history: InMemoryHistory
    notifications: NotificationService
    audit: Audit

    @property
    def mcp_url(self) -> str:
        return self.served.url + MCP_PATH

    @property
    def host(self) -> WorkHost:
        return self.work.host

    def user_id(self, name: str) -> str:
        iam = self.nexus.iam
        with as_service_account("api"):
            return iam.user_name(iam.get_principal(principal_of(self.nexus, name)))

    def as_(self, name: str) -> Any:
        return use_call_context(
            CallContext(
                principal=service_account("api"),
                on_behalf_of=user(self.user_id(name)),
                container=self.nexus.iam.container(SERVICE, WORKSPACE, WS),
            )
        )

    def on_loop(self, operation: Callable[[], Any], who: str | None = None) -> Any:
        if who is None:
            with as_service_account("engine"):
                return self.host.run(operation)
        with self.as_(who):
            return self.host.run(operation)

    def organisation(self) -> Any:
        org = self.work.organisation_of(WS)
        return self.on_loop(lambda: self.host.organisation(org))

    def key(self, session_id: str) -> str:
        return wait_for(lambda: self.delivery.current.get(session_id), what="the session key")

    def call(self, session_id: str, tool: str, **arguments: Any) -> Any:
        return asyncio.run(_call(self.mcp_url, self.key(session_id), tool, arguments))

    def tools(self, session_id: str) -> set[str]:
        return asyncio.run(_tools(self.mcp_url, self.key(session_id)))

    def turn(self, session_id: str, prompt: str, who: str = "mia") -> str:
        """A turn of the session's fake agent: what it said. A turn of the work
        agent's own (its brief, a wake: the fake agent acts on their words, and
        may wait) is cancelled first."""

        def prompted() -> str | None:
            with self.as_(who):
                if self.state(session_id) != "idle":
                    try:
                        self.agent.cancel(session_id)
                    except Exception:  # noqa: BLE001 - it may have ended meanwhile
                        pass
                    return None
                try:
                    return str(self.agent.prompt(session_id, prompt))
                except TurnRunningError:
                    return None

        turn = wait_for(prompted, timeout=60, what="an idle session to prompt")
        wait_for(
            lambda: any(
                e.data.get("turn_id") == turn for e in self.events(session_id, EventKind.TURN_END)
            ),
            timeout=60,
            what=f"the end of turn {turn}",
        )
        return self.events(session_id, EventKind.TEXT)[-1].data["text"]

    def events(self, session_id: str, kind: EventKind) -> list[Any]:
        return [e for e in self.agent.store.read_events(session_id, limit=1000) if e.kind == kind]

    def state(self, session_id: str) -> str:
        return self.agent.store.get_session(session_id).state.value

    def items(self, name: str, bucket: str = "needs_you") -> list[Notification]:
        """``name``'s open items (``needs_you``), or every item they had (``recent``)."""
        return self.notifications._store.list_items(
            self.user_id(name), bucket, newest_first=False, limit=100, cursor=None
        ).items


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


def _data(result: Any) -> dict[str, Any]:
    assert not result.is_error, _text(result)
    data: dict[str, Any] = json.loads(_text(result))
    return data


def wait_for(check: Callable[[], Any], timeout: float = 30.0, what: str = "") -> Any:
    import time

    deadline = time.monotonic() + timeout
    while True:
        value = check()
        if value:
            return value
        if time.monotonic() > deadline:
            raise AssertionError(f"Timed out waiting for {what or check}")
        time.sleep(0.05)


def _app(agent: AgentSessionService, work: WorkService) -> FastAPI:
    app = FastAPI()
    app.add_middleware(RequestIdentityMiddleware)
    app.include_router(mcp_routes.router, prefix="/api/agent-sessions")
    app.include_router(routes.router, prefix="/api/agent-sessions")
    app.state.agent_session = agent
    app.state.work = work
    adapter = AsyncMock()
    adapter.get_user_by_id.side_effect = lambda user_id: AuthUserRecord(
        id=user_id, email="x@example.com", name="X", created_at=datetime.utcnow()
    )
    app.dependency_overrides[get_auth_service] = lambda: AuthService(adapter=adapter)
    app.dependency_overrides[routes.get_agent_session_service] = lambda: agent
    return app


@pytest.fixture
def world(request: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    kind = getattr(request, "param", "sqlite")
    monkeypatch.setattr(AppStatus, "should_exit_event", None)
    with work_iam() as nexus, document_root(tmp_path, kind) as root:
        previous = credentials.configure_iam(lambda: nexus.iam)
        bus = LocalBus()
        clock = FakeClock(datetime.now(UTC))
        logins = login_services(clock.now)
        delivery = logins.pop("credentials")
        notifications = NotificationService(NotificationMemoryStore(), gate=OpenGate())
        profiles = _profiles()
        agent = AgentSessionService(
            store=SessionStoreDocumentAdapter(),
            transport=AgentTransportInMemoryAdapter(
                state_root=str(tmp_path / "agents"), files_root=str(tmp_path / "files")
            ),
            publisher=LivePublisherBusAdapter(bus),
            waits=WaitNotifierNotificationAdapter(profiles),
            profiles=profiles,
            settings=RunnerSettings(idle_check_seconds=0, idle_stop_seconds=600),
            stream_poll_seconds=0.5,
            offers=OfferCheckStaticAdapter(),
            credentials=delivery,
            mcp_keys=McpSessionKeyIAMAdapter(nexus.iam),
            clock=clock,
            **logins,
        )
        agent.set_services(
            IEngine.Services(iam=nexus.iam, document=root, notification=notifications)
        )
        for name in PEOPLE:  # each person's own login, for their coordinators and Master
            with _as_person(nexus, name):
                add_login(agent)
        audit = Audit()
        work, history = _served_work(nexus, root, tmp_path, agent, bus, notifications, audit)
        served = Served(_app(agent, work))
        agent.mcp_url = agent.runner.mcp_url = served.url + MCP_PATH
        try:
            with served:
                agent.start_runner("engine-1")
                work.host.start()
                wait_for(lambda: work.host.serving, what="the work lease")
                try:
                    yield World(nexus, agent, work, served, delivery, history, notifications, audit)
                finally:
                    work.host.stop()
                    agent.stop_runner()
        finally:
            credentials.configure_iam(previous)


def _served_work(
    nexus: NexusIam,
    root: DocumentService,
    tmp_path: Path,
    agent: AgentSessionService,
    bus: LocalBus,
    notifications: NotificationService,
    audit: Audit,
) -> tuple[WorkService, InMemoryHistory]:
    """The core work service (not started): its runs, coordinators, threads and
    Masters on ``agent``'s sessions."""
    store = WorkStore(root.for_namespace(NAMESPACE), OutboxChangeEvents())
    objects = ObjectStorageService(ObjectStorageSecondaryAdapterFS(str(tmp_path / "objects")))
    history = InMemoryHistory()
    holder: list[WorkService] = []
    profiles = {"claude": "run", "opencode": BUILDER}
    runs = AgentSessionRuns(agent, lambda w, p: holder[0]._project_container(w, p), profiles)
    host = WorkHost(
        store,
        objects,
        sessions=runs,
        lease_seconds=5.0,
        organisation_of=lambda w: holder[0].organisation_of(w),
    )
    work = WorkService(
        host,
        history,
        profiles=profiles,
        coordinator_profile="coordinator",
        master_profile="master",
    )
    holder.append(work)
    work.set_services(
        IEngine.Services(iam=nexus.iam, notification=notifications, events=audit)  # type: ignore[arg-type]
    )
    host.bind_organisations(work.organisation_binding(agent, runs))
    AgentSessionRunEvents(bus).follow(host.session_reported)
    return work, history


# -- helpers ---------------------------------------------------------------------------


def _as_person(nexus: NexusIam, name: str) -> Any:
    """Nexus's api for name, as on a signed-in route."""
    iam = nexus.iam
    with as_service_account("api"):
        person = iam.user_name(iam.get_principal(principal_of(nexus, name)))
    return use_call_context(
        CallContext(principal=service_account("api"), on_behalf_of=user(person))
    )


def _project(world: World, name: str = "web") -> Any:
    with world.as_("ada"):
        return world.work.create_project(WS, NewProject(name))


def _switch_on(world: World, key: CoordinatorKey, who: str) -> None:
    found = world.nexus.iam.container("work", "project", str(key.id))
    assert found is not None
    org = world.organisation()

    async def switch() -> Any:
        return await org.switch(key, True, by=key.person, reach=[found])

    world.on_loop(switch, who)


def _coordinator_session(world: World, key: CoordinatorKey, run: str | None = None) -> str:
    """The coordinator's live session. On a time-out, the failure says what was seen: the coordinator's state (live,
    starting, its session, the reason of a refused or failed start), whether it is halted, and its agent session's
    state, so that a failure in CI explains itself."""
    org = world.organisation()
    try:
        return wait_for(
            lambda: next(
                (
                    sid
                    for sid, s in org.coordinators.live_sessions().items()
                    if s.key == key and s.thread_id is None
                ),
                None,
            ),
            what="the coordinator's live session",
        )
    except AssertionError as timed_out:
        seen = _coordinator_seen(world, key) + (_run_seen(world, run) if run else "")
        raise AssertionError(f"{timed_out}; seen: {seen}") from None


def _run_seen(world: World, run: str) -> str:
    """Whether the host serves, and its lease's term. What it saw of a run's session: whether it follows it, its last
    read state and whether it took its requests' waits, the session's state and taken requests, and the open waits."""
    host = world.host
    # A lease lost under load drops what the host followed, until it adopts again.
    serving = f"; host: serving={host.serving} term={host._lease.term}"
    try:
        stored = world.agent.store.get_session(run)
        waits = host._waits.open() if host._waits is not None else None
        return (
            f"{serving}; run: followed={run in host._following} seen={host._run_seen.get(run)!r} "
            f"state={stored.state.value} taken={stored.taken_requests!r} "
            f"open_waits={[(w.kind.value, w.task_id) for w in waits] if waits is not None else None}"
        )
    except Exception as failed:  # noqa: BLE001 - what was seen, whatever it is
        return f"{serving}; run: unread ({failed!r})"


def _coordinator_seen(world: World, key: CoordinatorKey) -> str:
    org = world.organisation()
    try:
        state = world.on_loop(lambda: org.coordinators.state(key))
    except Exception as failed:  # noqa: BLE001 - what was seen, whatever it is
        return f"no state ({failed!r})"
    seen = (
        f"live={state.live} starting={state.starting} session={state.session_id} "
        f"queued={state.queued} error={state.error!r} halted={org.coordinators.halted(key)!r} "
        f"waits_held={org.routing.held().get(key)}"
    )
    if state.session_id:
        try:
            with as_service_account("engine"):
                session = world.agent.store.get_session(state.session_id)
            seen += f" session_state={session.state.value}"
        except Exception as failed:  # noqa: BLE001
            seen += f" session_state=unread ({failed!r})"
    return seen


def _coordinator(world: World, who: str = "mia", project: Any = None) -> tuple[Any, Any, str]:
    """``who``'s coordinator of ``project`` (a new one by default), switched on and
    woken: the project, its key and its live session, which has its session key."""
    project = project if project is not None else _project(world, f"web-{who}")
    key = project_key(project.id, world.user_id(who))
    _switch_on(world, key, who)
    org = world.organisation()

    async def wake() -> Any:
        return await org.coordinators.wake(key, "Look at the board")

    world.on_loop(wake)
    session = _coordinator_session(world, key)
    world.key(session)
    return project, key, session


def _asking(work: WorkService) -> None:
    """The build agent's recipe says ``permission``: its first turn asks its person."""
    _build_recipe(work, prompt=ASKS)


def _build_recipe(work: WorkService, **changes: str) -> None:
    """Changes the build agent's recipe in the default workflow of ``ws-1``."""
    with as_service_account("engine"):
        standard = next(w for w in work.list_workflows(WS) if w.default)
        definition = dict(standard.definition)
        columns = [dict(c) for c in definition["columns"]]
        for column in columns:
            for agent in column.get("agents", []):
                if agent["id"] == "build":
                    agent["recipe"] = {**agent["recipe"], **changes}
        definition["columns"] = columns
        work.update_workflow(WS, standard.id, definition, standard.version)


# -- the tests -------------------------------------------------------------------------


@pytest.mark.parametrize("world", ["sqlite", "postgresql"], indirect=True)
def test_a_coordinator_calls_its_tools_over_the_route_with_its_key(world: World):
    project, _key, session = _coordinator(world)
    stored = world.agent.store.get_session(session)
    # Placed under its project: the route serves it (no 404).
    assert stored.container is not None and stored.container.endswith(f"/work:project/{project.id}")
    assert world.tools(session) == (COORDINATOR_TOOLS - THREAD_ONLY) | {ASK}

    with world.as_("mia"):
        task = world.work.create_task(project.id, NewTask("Fix the login", stage="ready"))
    status = _data(world.call(session, "coordinator_status"))
    assert task.id in {t["id"] for t in status["tasks"]}
    noted = _data(world.call(session, "coordinator_note", task=task.id, text="Seen."))
    assert noted["done"].startswith(f"Noted on #{task.id}")
    with world.as_("mia"):
        assert any("Seen." in n.body for n in world.work.get_task(task.id).notes)
    # A wrong argument: the tool's error, saying which.
    wrong = world.call(session, "coordinator_show", task="44")
    assert wrong.is_error and "task: integer" in _text(wrong)

    # The fake agent itself: its session/new had the program's meta, and it calls
    # the tool with the key it was given.
    meta = json.loads(world.turn(session, "meta"))["meta"]
    assert meta["claudeCode"] == ALLOW_ABI["claudeCode"]
    said = world.turn(session, "call coordinator_status {}")
    assert said.startswith("coordinator_status: ")
    answer = json.loads(said.removeprefix("coordinator_status: "))
    assert answer["is_error"] is False, answer
    assert task.id in {t["id"] for t in answer["data"]["tasks"]}


def test_a_coordinator_escalates_the_wait_it_holds_over_the_route(world: World):
    project = _project(world)
    _asking(world.work)
    key = project_key(project.id, world.user_id("mia"))
    _switch_on(world, key, "mia")
    with world.as_("mia"):
        task = world.work.create_task(project.id, NewTask("Fix the login", stage="ready"))
        world.work.move_task(task.id, "in_progress")
    org = world.organisation()
    session = _coordinator_session(world, key)
    # The wait of the open request: under load an earlier report can hold another wait for a moment, which closes.
    wait_for(
        lambda: (
            org.routing.held().get(key) == 1
            and any(
                w.get("task_id") == task.id and w.get("kind") == "blocked"
                for w in _data(world.call(session, "coordinator_status"))["waits"]
            )
        ),
        what="the open request's wait at the coordinator",
    )

    read = _data(world.call(session, "coordinator_session", task=task.id))
    assert read["session_id"]
    escalated = _data(
        world.call(session, "coordinator_escalate", task=task.id, why="It needs Mia.")
    )
    assert escalated["waits"] == 1
    assert org.routing.held().get(key) is None
    assert any(
        a == "agent_tool_called" and attrs.get("tool") == "coordinator_escalate"
        for _, a, attrs in world.history.records
    )


@pytest.mark.parametrize("world", ["sqlite", "postgresql"], indirect=True)
def test_a_wait_its_coordinator_escalates_is_its_persons_one_item(world: World):
    """Mia's coordinator of the project is on. Her run asks her a permission: the
    wait goes to her coordinator, which reads it and escalates it over the route.
    One "Needs you" item opens for her, her answer closes it, and she had no item
    while her coordinator held the wait."""
    project = _project(world)
    _asking(world.work)
    key = project_key(project.id, world.user_id("mia"))
    _switch_on(world, key, "mia")
    with world.as_("mia"):
        task = world.work.create_task(project.id, NewTask("Fix the login", stage="ready"))
        world.work.move_task(task.id, "in_progress")
        run = wait_for(
            lambda: next((r.session_id for r in world.work.get_task(task.id).runs), None),
            what="the build's session",
        )
    # The build asks first: a time-out here is the run's, not the coordinator's.
    wait_for(lambda: world.events(run, EventKind.PERMISSION), what="the build's permission request")
    org = world.organisation()
    session = _coordinator_session(world, key, run)
    wait_for(
        lambda: (
            org.routing.held().get(key) == 1
            and any(
                w.get("task_id") == task.id and w.get("kind") == "blocked"
                for w in _data(world.call(session, "coordinator_status"))["waits"]
            )
        ),
        what="the open request's wait at the coordinator",
    )
    [request] = world.events(run, EventKind.PERMISSION)
    # The agent sessions asked the work service as the request opened, and recorded its answer: no item of theirs.
    assert world.agent.store.get_session(run).taken_requests == (request.data["request_id"],)
    assert world.items("mia") == []

    read = _data(world.call(session, "coordinator_session", task=task.id))
    assert read["session_id"] == run
    escalated = _data(
        world.call(session, "coordinator_escalate", task=task.id, why="It needs Mia.")
    )
    assert escalated["waits"] == 1
    [item] = wait_for(lambda: world.items("mia"), what="Mia's item")
    assert item.category == NEEDS_YOU and item.source == "engine"
    assert item.key.startswith("work/org-1/wait/")
    assert item.title == f"Task {task.id} waits on you"
    assert "It needs Mia." not in item.title + item.body
    assert item.link == f"/workspace/{WS}/work/tasks/{task.id}"
    assert world.items("max") == [] and world.items("ada") == []

    with world.as_("mia"):
        world.agent.answer(run, request.data["request_id"], Answer(option_id="allow"))
    wait_for(lambda: not world.items("mia"), what="the item to close")
    [had] = world.items("mia", "recent")
    assert had.key == item.key and not had.is_open


@pytest.mark.parametrize("world", ["sqlite", "postgresql"], indirect=True)
def test_a_workspace_admins_coordinator_does_not_list_another_persons_task(world: World):
    """Ada is the workspace's admin: her coordinator of the project still lists
    only her own tasks, and is refused on Mia's."""
    project, _key, _session = _coordinator(world)
    with world.as_("mia"):
        task = world.work.create_task(project.id, NewTask("Mia's task", stage="ready"))
    _, _, hers = _coordinator(world, "ada", project)
    status = _data(world.call(hers, "coordinator_status"))
    assert task.id not in {t["id"] for t in status["tasks"]}
    for tool, arguments in (
        ("coordinator_show", {"task": task.id}),
        ("coordinator_session", {"task": task.id}),
        ("coordinator_note", {"task": task.id, "text": "Mine now."}),
    ):
        refused = world.call(hers, tool, **arguments)
        assert refused.is_error, tool
    with world.as_("mia"):
        assert all("Mine now." not in n.body for n in world.work.get_task(task.id).notes)


def test_another_persons_coordinator_is_refused_on_a_task_it_does_not_own(world: World):
    project, _key, _session = _coordinator(world)
    with world.as_("mia"):
        task = world.work.create_task(project.id, NewTask("Mia's task", stage="ready"))
    _, _, his = _coordinator(world, "max", project)
    shown = world.call(his, "coordinator_show", task=task.id)
    assert shown.is_error and "is not your person's task" in _text(shown)
    noted = world.call(his, "coordinator_note", task=task.id, text="Mine now.")
    assert noted.is_error
    with world.as_("mia"):
        assert all("Mine now." not in n.body for n in world.work.get_task(task.id).notes)


def test_a_threads_agent_calls_a_threads_tools(world: World):
    project, key, session = _coordinator(world)
    with world.as_("mia"):
        task = world.work.create_task(project.id, NewTask("Stuck", stage="ready"))
    opened = _data(
        world.call(
            session,
            "coordinator_thread_open",
            title="Unstick it",
            text="Its build waits.",
            tasks=[task.id],
        )
    )
    thread_id = opened["thread"]["id"]
    org = world.organisation()
    thread = wait_for(
        lambda: next(
            (
                sid
                for sid, s in org.coordinators.live_sessions().items()
                if s.thread_id == thread_id
            ),
            None,
        ),
        what="the thread's agent",
    )
    tools = world.tools(thread)
    assert THREAD_ONLY <= tools and "coordinator_thread_open" not in tools
    assert _data(world.call(thread, "coordinator_status"))["thread"]["id"] == thread_id
    refused = world.call(thread, "coordinator_thread_open", title="x", text="y")
    assert refused.is_error and "never opens threads" in _text(refused)


def test_a_master_calls_its_tools_over_the_route(world: World):
    project = _project(world, "work")
    mia = world.user_id("mia")
    with world.as_("mia"):
        task = world.work.create_task(project.id, NewTask("Mine", stage="ready"))
    org = world.organisation()

    async def start() -> Any:
        await org.master_agent.configure(MasterSettings(project.id))
        return await org.master_agent.start(Actor(mia, "Mia"))

    world.on_loop(start, "mia")
    session = wait_for(
        lambda: world.on_loop(lambda: org.master_agent.state(mia)).session_id,
        what="Mia's Master",
    )
    # A person's Master is in the organisation: Mia, a Member of one of its workspaces, gets its tools.
    assert world.tools(session) == MASTER_TOOLS | {ASK}
    listed = _data(world.call(session, "master_tasks"))
    assert task.id in {t["id"] for t in listed["tasks"]}
    # A coordinator's tool is not in a Master's profile.
    other = world.call(session, "coordinator_status")
    assert other.is_error and "Unknown tool" in _text(other)
    # With no role left in the organisation (her workspace's projects hidden from her), she gets none of them.
    world.nexus.deny(
        "mia",
        ["work:ListProjects"],
        ["${scope}/work:project/*"],
        world.nexus.workspace("org-1", WS),
    )
    assert world.tools(session) == {ASK}


def test_any_refusal_of_the_work_service_reaches_the_agent_with_its_reason(
    world: World, monkeypatch: pytest.MonkeyPatch
):
    """A refusal with no clause of its own (``WorkBusy``) is the tool's error with its reason, never masked."""
    _project_, _key, session = _coordinator(world)

    def busy(*_args: Any) -> Any:
        raise WorkBusy("The last run's task #7 is still open.", task_id=7)

    monkeypatch.setattr(world.work, "agent_operation", busy)
    refused = world.call(session, "coordinator_status")
    assert refused.is_error and "task #7 is still open" in _text(refused)


def test_a_run_session_gets_no_coordinator_tool(world: World):
    """The run's profile names the group: the work service still gives none."""
    project = _project(world)
    with world.as_("mia"):
        task = world.work.create_task(project.id, NewTask("Fix the login", stage="ready"))
        world.work.move_task(task.id, "in_progress")
        session = wait_for(
            lambda: next((r.session_id for r in world.work.get_task(task.id).runs), None),
            what="the build's session",
        )
    assert world.tools(session) == {ASK}
    refused = world.call(session, "coordinator_status")
    assert refused.is_error and "isn't a live coordinator" in _text(refused)


def test_what_a_runs_agent_proposes_its_persons_coordinator_settles(world: World):
    """The whole way of a proposal, each agent with its own session key: with the project's
    coordinator on, ``task_new`` makes a proposal and no task; the coordinator files one, makes
    one a subtask and folds one. Each act has its event, by ids, as the person's whose agents
    they are, and never a word of theirs."""
    _build_recipe(world.work, provider="opencode")
    project, _key, coordinator = _coordinator(world)
    with world.as_("mia"):
        task = world.work.create_task(project.id, NewTask("Fix the login", stage="ready"))
        world.work.move_task(task.id, "in_progress")
        builder = wait_for(
            lambda: next((r.session_id for r in world.work.get_task(task.id).runs), None),
            what="the build's session",
        )
    assert "task_new" in world.tools(builder) and "task_new" not in world.tools(coordinator)

    titles = ("Clean the CSS", "Test the logout", "Rename a flag")
    proposals = []
    for title in titles:
        called = world.call(builder, "task_new", text=f"=== {title}\nSeen on the way.")
        assert not called.is_error, _text(called)
        made = called.structured_content
        assert "task" not in made, made
        proposals.append(made["proposal"]["id"])
    with world.as_("mia"):
        assert [t.id for t in world.work.board(WS, project.id).tasks] == [task.id]
    listed = _data(world.call(coordinator, "coordinator_proposals"))
    assert all(title in json.dumps(listed) for title in titles)

    filed, subtask, folded = proposals
    why = "It is worth it."
    _data(world.call(coordinator, "coordinator_file", proposal=filed, reason=why))
    _data(
        world.call(coordinator, "coordinator_subtask", proposal=subtask, parent=task.id, reason=why)
    )
    _data(world.call(coordinator, "coordinator_fold", proposal=folded, task=task.id, reason=why))

    mia = world.user_id("mia")
    with world.as_("mia"):
        tasks = {t.title: t.id for t in world.work.board(WS, project.id).tasks}
    assert set(tasks) == {"Fix the login", "Clean the CSS", "Test the logout"}
    proposed = world.audit.of("agent_create_task")
    assert [(type(e).__name__, e.task_id, e.proposal_id, e.made) for e in proposed] == [
        ("WorkTaskProposed", str(task.id), str(number), None) for number in proposals
    ]
    [file_event] = world.audit.of("proposal_file")
    assert (type(file_event).__name__, file_event.task_id, file_event.proposal_id) == (
        "WorkTaskCreated",
        str(tasks["Clean the CSS"]),
        str(filed),
    )
    [subtask_event] = world.audit.of("proposal_subtask")
    assert (type(subtask_event).__name__, subtask_event.task_id, subtask_event.other_task_id) == (
        "WorkTaskCreated",
        str(tasks["Test the logout"]),
        str(task.id),
    )
    notes = world.audit.of("proposal_note")
    # The folded one, and the note on their origin for each of the three.
    assert [(type(e).__name__, e.task_id) for e in notes] == [("WorkNoteAdded", str(task.id))] * 4
    events = [*proposed, file_event, subtask_event, *notes]
    assert {e.user for e in events} == {mia}
    assert file_event.person == subtask_event.person == mia
    for text in (*titles, "Seen on the way", why):
        assert text not in repr(world.audit.emitted)


def test_after_the_stop_the_key_gets_401(world: World):
    _project_, _key, session = _coordinator(world)
    value = world.key(session)
    assert _post(world, value) == 200
    with world.as_("mia"):
        world.agent.close(session)
    wait_for(lambda: world.state(session) == "closed", what="the close")
    assert _post(world, value) == 401


def _post(world: World, value: str) -> int:
    import httpx

    return httpx.post(
        world.mcp_url,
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
    ).status_code

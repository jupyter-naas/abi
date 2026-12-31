"""Coordinators in the work host on real services: the work service with a real IAM, the `agent_session` service with
the fake ACP agent (in process), a bus in this process between them. On the SQLite and the PostgreSQL document
adapters.

In workspace `ws-1` of organisation `org-1`: `mia` and `max` are members. Mia switches her coordinator of a project on,
in her own call: its account is made, with her consent. Her task's build asks her a permission: the wait on her is
routed to her project coordinator, whose agent session starts as its account on her behalf (hers, started by the
account), in the project. Max's chain takes nothing of it. A coordinator whose person left the workspace, or was
suspended, stops with the reason, its threads' agents too. An organisation coordinator whose start a restart cut starts
again at the adoption, in the home project.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import Any

import pytest

from naas_abi_core.engine.call_context import as_service_account, current_call_context
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.agent_session.adapters.secondary.LivePublisherAdapters import (
    LivePublisherBusAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
    FakeClock,
    OfferCheckStaticAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.WaitNotifierNotificationAdapter import (
    WaitNotifierNotificationAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    LIVE_STATES,
)
from naas_abi_core.services.agent_session.AgentSessionRunner import RunnerSettings
from naas_abi_core.services.agent_session.AgentSessionService import (
    AgentSessionService,
)
from naas_abi_core.services.agent_session.iam_catalog import (
    CATALOG as AGENT_SESSION_CATALOG,
)
from naas_abi_core.services.agent_session.tests.own_logins import (
    login_catalog,
    login_services,
    own_login,
)
from naas_abi_core.services.agent_session.tests.support import FAKE, build
from naas_abi_core.services.iam import agent_accounts
from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import IAMStoreMemory
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.roles import WORK_ACCOUNT
from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness
from naas_abi_core.services.notification.adapters.secondary.NotificationMemoryStore import (
    NotificationMemoryStore,
)
from naas_abi_core.services.notification.NotificationPorts import OpenGate
from naas_abi_core.services.notification.NotificationService import (
    NotificationService,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.document_coordinator_sessions import (
    DocumentCoordinatorSessions,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    ChatKey,
    CoordinatorKey,
    CoordinatorSession,
    Opener,
    organisation_key,
    project_key,
)
from naas_abi_core.services.work.host.history import InMemoryHistory
from naas_abi_core.services.work.host.host import WorkHost
from naas_abi_core.services.work.iam_catalog import CATALOG
from naas_abi_core.services.work.runs.adapters.secondary.agent_session_runs import (
    AgentSessionRunEvents,
    AgentSessionRuns,
)
from naas_abi_core.services.work.tests.unswept_host import start_unswept
from naas_abi_core.services.work.WorkPorts import NewProject, NewTask
from naas_abi_core.services.work.WorkService import WorkService

WS = "ws-1"
ORG = "org-1"
# The fake agent's word in the build's first prompt: it asks its person a permission.
ASKS = "permission"


def wait_for(check: Callable[[], Any], seconds: float = 30.0, what: str = "") -> Any:
    end = time.monotonic() + seconds
    while True:
        value = check()
        if value:
            return value
        if time.monotonic() > end:
            raise AssertionError(f"Timed out waiting for {what or check}")
        time.sleep(0.05)


class LocalBus:
    """The bus's publish and subscribe in this process."""

    def __init__(self) -> None:
        self._subscribers: list[tuple[str, Callable[[bytes], None]]] = []
        self._lock = threading.Lock()
        self._idle = threading.Condition(self._lock)
        self._delivering = 0
        self.dropping = False  # a bus can lose messages

    def publish(self, topic: str, routing_key: str, payload: bytes) -> None:
        with self._lock:
            if self.dropping:
                return
            subscribers = [cb for t, cb in self._subscribers if t == topic]
            self._delivering += 1
        try:
            for callback in subscribers:
                callback(payload)
        finally:
            with self._lock:
                self._delivering -= 1
                self._idle.notify_all()

    def drop_from_now(self) -> None:
        """It loses every message from now on, once the ones it delivers now are given."""
        with self._idle:
            self.dropping = True
            assert self._idle.wait_for(lambda: self._delivering == 0, 10.0)

    def subscribe(
        self, topic: str, routing_key: str, callback: Callable[[bytes], None]
    ) -> None:
        with self._lock:
            self._subscribers.append((topic, callback))


@dataclasses.dataclass
class World:
    h: IAMHarness
    work: WorkService
    agent: AgentSessionService
    history: InMemoryHistory
    people: dict[str, Any]
    # The people's inbox, for a module that sets `NEEDS_YOU_INBOX = True`: the agent sessions' waits and the work
    # service's items go to it. Else None, and the agent sessions' waits are only recorded.
    notifications: NotificationService | None = None
    bus: LocalBus | None = None  # the bus of the agent sessions' reports
    # The work service's audit events (`EventService.emit`).
    audit: list[Any] = dataclasses.field(default_factory=list)

    @property
    def host(self) -> WorkHost:
        return self.work.host

    def as_(self, name: str):
        return self.h.as_(self.people[name])

    def on_loop(self, operation: Callable[[], Any], who: str | None = None) -> Any:
        if who is None:
            with as_service_account("engine"):
                return self.host.run(operation)
        with self.as_(who):
            return self.host.run(operation)


def _asking(work: WorkService, prompt: str = ASKS) -> None:
    """The build agent's recipe says `permission` (or `prompt`): its first turn asks its person."""
    with as_service_account("engine"):
        standard = next(w for w in work.list_workflows(WS) if w.default)
        definition = dict(standard.definition)
        columns = [dict(c) for c in definition["columns"]]
        for column in columns:
            for agent in column.get("agents", []):
                if agent["id"] == "build":
                    agent["recipe"] = {**agent["recipe"], "prompt": prompt}
        definition["columns"] = columns
        work.update_workflow(WS, standard.id, definition, standard.version)


# A fake agent that acts on no word of a prompt (it echoes it), but for ``call`` lines: a work agent's brief and its wakes
# are full of the fake agent's words. A test module that sets `QUIET_WORK_AGENTS = True` starts its coordinators and
# Masters on it, so that only the test's own calls act; `QUIET_RUNS = True`, its tasks' agents.
QUIET = dataclasses.replace(
    FAKE, id="fake-quiet", env={**FAKE.env, "FAKE_ACP_WORDS": "meta"}
)


class _Audit:
    def __init__(self, emitted: list[Any]) -> None:
        self.emitted = emitted

    def emit(self, event: Any) -> None:
        self.emitted.append(event)


@pytest.fixture
def world(request, work_store, object_storage, tmp_path) -> Iterator[World]:
    iam = IAMService(IAMStoreMemory())
    iam.bootstrap()
    for catalog in (NEXUS, CATALOG, AGENT_SESSION_CATALOG):
        iam._register_catalog(catalog)
    h = IAMHarness(iam)
    workspace = h.register(WS, ORG)
    people = {name: h.user(name) for name in ("mia", "max", "ada")}
    for name in ("mia", "max"):
        h.attach("builtin.member", people[name].id, workspace)
    h.attach("builtin.admin", people["ada"].id, workspace)

    bus = LocalBus()
    # Coordinators and Masters run on their person's own login: the fake programs take one, and each person has one
    # (below). A run's session, started for its person, runs on the organisation's key.
    profiles_ = login_catalog(FAKE, QUIET)
    notifications = (
        NotificationService(NotificationMemoryStore(), gate=OpenGate())
        if getattr(request.module, "NEEDS_YOU_INBOX", False)
        else None
    )
    inbox: dict[str, Any] = (
        {"waits": WaitNotifierNotificationAdapter(profiles_)}
        if notifications is not None
        else {}
    )
    clock = FakeClock(datetime.now(UTC))
    agent = build(
        tmp_path,
        offers=OfferCheckStaticAdapter(),
        publisher=LivePublisherBusAdapter(bus),
        profiles=profiles_,
        clock=clock,
        settings=RunnerSettings(idle_check_seconds=0, idle_stop_seconds=600),
        **login_services(clock.now),
        **inbox,
    )
    agent.set_services(IEngine.Services(iam=iam, notification=notifications))
    for person in people.values():
        own_login(agent, person)
    agent.start_runner("engine-1")

    holder: list[WorkService] = []
    quiet_runs = getattr(request.module, "QUIET_RUNS", False)
    profiles = {"claude": QUIET.id if quiet_runs else FAKE.id}
    runs = AgentSessionRuns(
        agent, lambda w, p: holder[0]._project_container(w, p), profiles
    )
    host = WorkHost(
        work_store,
        object_storage,
        sessions=runs,
        # Long enough for a loaded test machine: a lease that runs out fences the host in the middle of a test, and
        # nothing here takes it over.
        lease_seconds=10.0,
        organisation_of=lambda w: holder[0].organisation_of(w),
    )
    history = InMemoryHistory()
    quiet = QUIET.id if getattr(request.module, "QUIET_WORK_AGENTS", False) else None
    work = WorkService(
        host,
        history,
        profiles=profiles,
        coordinator_profile=quiet,
        master_profile=quiet,
    )
    holder.append(work)
    audit: list[Any] = []
    work.set_services(
        IEngine.Services(
            iam=iam,
            notification=notifications,
            events=_Audit(audit),  # type: ignore[arg-type]
        )
    )
    host.bind_organisations(work.organisation_binding(agent, runs))
    AgentSessionRunEvents(bus).follow(host.session_reported)
    start_unswept(host)
    wait_for(lambda: host.serving, what="the work lease")
    try:
        yield World(h, work, agent, history, people, notifications, bus, audit)
    finally:
        host.stop()
        agent.stop_runner()


def _switch_on(
    world: World, key: CoordinatorKey, who: str, reach: list[str] | None = None
) -> None:
    """`who` switches their own coordinator on, in their own call: reach, its project (or `reach`)."""
    if reach is None:
        found = world.h.iam.container("work", "project", str(key.id))
        assert found is not None
        reach = [found]

    async def switch() -> Any:
        org = await world.host.organisation(ORG)
        return await org.switch(key, True, by=key.person, reach=reach)

    world.on_loop(switch, who)


def _coordinator_sessions(world: World, project_id: int) -> list[Any]:
    """The agent sessions of the project that are no run's: the coordinators'."""
    with as_service_account("engine"):
        runs = {
            r.session_id
            for task in world.work.board(WS).tasks
            for r in world.work.get_task(task.id).runs
        }
    return [
        s
        for s in world.agent.store.list_sessions(limit=200).items
        if s.id not in runs
        and s.container is not None
        and s.container.endswith(f"/work:project/{project_id}")
    ]


def test_a_wait_on_a_persons_run_starts_their_coordinator_as_its_account(world):
    with world.as_("ada"):
        project = world.work.create_project(WS, NewProject("web"))
    _asking(world.work)
    mia, max_ = world.people["mia"].id, world.people["max"].id
    key = project_key(project.id, mia)
    _switch_on(world, key, "mia")
    account = agent_accounts.coordinator_account_name(ORG, mia, f"project:{project.id}")
    made = [
        attrs
        for _, action, attrs in world.history.records
        if action == "agent_account_created" and attrs.get("account") == account
    ]
    assert len(made) == 1
    account_id = made[0]["account_id"]
    assert any(
        action == "coordinator_consent_given" and attrs.get("person") == mia
        for _, action, attrs in world.history.records
    )

    with world.as_("mia"):
        task = world.work.create_task(
            project.id, NewTask("Fix the login", stage="ready")
        )
        world.work.move_task(task.id, "in_progress")

    org = world.on_loop(lambda: world.host.organisation(ORG))
    wait_for(
        lambda: org.routing.held().get(key) == 1,
        what="the wait to reach Mia's coordinator",
    )
    sessions = wait_for(
        lambda: _coordinator_sessions(world, project.id),
        what="the coordinator's session",
    )
    session = sessions[0]
    # Mia's session, started by her coordinator's account, in her project.
    assert session.owner == mia
    assert session.started_by == account_id
    # Routed to Mia's chain alone.
    assert all(k.person == mia for k in org.routing.held())
    assert not any(k.person == max_ for k in org.routing.held())
    # Its start is recorded with its account and its person, a moment after its session is there.
    starts = wait_for(
        lambda: [
            attrs
            for _, action, attrs in world.history.records
            if action == "coordinator_started"
        ],
        what="the coordinator's start to be recorded",
    )
    assert starts[0]["person"] == mia
    assert account in (starts[0]["account"], starts[0]["account_id"]) or (
        starts[0]["account_id"] == account_id
    )


def test_a_coordinator_whose_person_left_the_workspace_stops_with_the_reason(world):
    with world.as_("ada"):
        project = world.work.create_project(WS, NewProject("web"))
    mia = world.people["mia"].id
    key = project_key(project.id, mia)
    _switch_on(world, key, "mia")
    org = world.on_loop(lambda: world.host.organisation(ORG))

    async def wake() -> Any:
        return await org.coordinators.wake(key, "Look at the board")

    world.on_loop(wake)
    wait_for(
        lambda: _coordinator_sessions(world, project.id),
        what="the coordinator's session",
    )
    wait_for(lambda: world.on_loop(lambda: org.coordinators.state(key)).live)
    world.on_loop(org.check_rights)
    assert org.coordinators.halted(key) is None  # she still may

    workspace = world.h.iam.container("nexus", "workspace", WS)
    with as_service_account("engine"):
        world.h.iam.detach_policy("builtin.member", mia, workspace)
    world.on_loop(org.check_rights)

    state = world.on_loop(lambda: org.coordinators.state(key))
    assert not state.live
    assert state.error is not None and "no role in its workspace" in state.error


def test_a_coordinator_with_no_login_of_its_person_fails_once_and_starts_again_with_one(
    world,
):
    """Its person has no login its program can run on: its session is refused (`no_credential`), and that is the
    only one: the coordinator does not start again by itself, its state says why, and a wake of the work service
    starts nothing. Its person adds a login: it starts again at once, and runs."""
    from naas_abi_core.services.agent_session.AgentSessionPorts import (
        SessionState as AgentState,
    )
    from naas_abi_core.services.agent_session.tests.machine_support import as_user

    with world.as_("ada"):
        project = world.work.create_project(WS, NewProject("web"))
    mia = world.people["mia"]
    with as_user(mia):
        for login in world.agent.logins.list_logins().logins:
            world.agent.logins.remove_login(login.id)
    key = project_key(project.id, mia.id)
    _switch_on(world, key, "mia")
    org = world.on_loop(lambda: world.host.organisation(ORG))

    async def wake(reason: str) -> Any:
        return await org.coordinators.wake(key, reason)

    world.on_loop(lambda: wake("Look at the board"))
    [failed] = wait_for(
        lambda: [
            s
            for s in _coordinator_sessions(world, project.id)
            if s.state is AgentState.FAILED
        ],
        what="the refused session",
    )
    state = wait_for(
        lambda: (
            st
            if (st := world.on_loop(lambda: org.coordinators.state(key))).error
            and not st.live
            else None
        ),
        what="the reason in its state",
    )
    assert "login" in state.error
    world.on_loop(lambda: wake("News of a task"))
    for _ in range(3):
        world.on_loop(org.coordinators.tick)
    time.sleep(1.0)
    assert [s.id for s in _coordinator_sessions(world, project.id)] == [failed.id]

    own_login(world.agent, mia)

    running = wait_for(
        lambda: [
            s
            for s in _coordinator_sessions(world, project.id)
            if s.id != failed.id and s.state is not AgentState.FAILED
        ],
        what="a new session once she has a login",
    )
    assert len(running) == 1
    wait_for(lambda: world.on_loop(lambda: org.coordinators.state(key)).live)


def test_a_start_refused_before_its_session_is_saved_is_read_at_once(
    world, monkeypatch
):
    """The service refuses the session and reports it before the coordinator has saved whose it is: that report is no
    one's. The state says why all the same, with no look of the sweep."""
    from naas_abi_core.services.agent_session.AgentSessionPorts import (
        SessionState as AgentState,
    )
    from naas_abi_core.services.agent_session.tests.machine_support import as_user

    with world.as_("ada"):
        project = world.work.create_project(WS, NewProject("web"))
    mia = world.people["mia"]
    with as_user(mia):
        for login in world.agent.logins.list_logins().logins:
            world.agent.logins.remove_login(login.id)
    key = project_key(project.id, mia.id)
    _switch_on(world, key, "mia")
    org = world.on_loop(lambda: world.host.organisation(ORG))
    launch = org.launcher.launch

    async def late(asked: Any) -> Any:
        launched = await launch(asked)
        await asyncio.to_thread(
            wait_for,
            lambda: (
                world.agent.store.get_session(launched.session_id).state
                is AgentState.FAILED
            ),
        )
        await asyncio.sleep(0.5)  # its report came and went
        return launched

    monkeypatch.setattr(org.launcher, "launch", late)

    async def wake() -> Any:
        return await org.coordinators.wake(key, "Look at the board")

    world.on_loop(wake)
    state = wait_for(
        lambda: (
            st
            if (st := world.on_loop(lambda: org.coordinators.state(key))).error
            and not st.live
            else None
        ),
        seconds=10.0,
        what="the reason in its state",
    )
    assert "login" in state.error


def _live(world: World, session_ids: set[str]) -> set[str]:
    """Those of the sessions whose agent is live at the service."""
    return {
        s.id
        for s in world.agent.store.list_sessions(limit=200).items
        if s.id in session_ids and s.state in LIVE_STATES
    }


def test_a_suspended_persons_coordinator_and_its_threads_agents_all_stop(world):
    with world.as_("ada"):
        project = world.work.create_project(WS, NewProject("web"))
    mia = world.people["mia"].id
    key = project_key(project.id, mia)
    _switch_on(world, key, "mia")
    org = world.on_loop(lambda: world.host.organisation(ORG))

    async def wake() -> Any:
        return await org.coordinators.wake(key, "Look at the board")

    async def open_thread() -> Any:
        return await org.threads.open(key, "The login", "Fix it.", Opener("Mia", mia))

    world.on_loop(wake)
    world.on_loop(open_thread)
    sessions = wait_for(
        lambda: (
            len(_coordinator_sessions(world, project.id)) >= 2
            and _coordinator_sessions(world, project.id)
        ),
        what="the coordinator's and its thread's sessions",
    )
    ids = {s.id for s in sessions}
    wait_for(lambda: _live(world, ids) == ids, what="both sessions live")
    # And both starts recorded: a halt during one stops its agent only once the start ends.
    wait_for(
        lambda: ids <= set(org.coordinators.live_sessions()),
        what="both sessions recorded as live",
    )

    # Who stops each agent, as whom.
    stopped: dict[str, str] = {}
    stop = world.agent.stop

    def stopping(session_id: str, *args: Any, **kwargs: Any) -> Any:
        stopped[session_id] = current_call_context().principal.id
        return stop(session_id, *args, **kwargs)

    world.agent.stop = stopping  # type: ignore[method-assign]

    async def suspend() -> None:
        # Between two reads of each session: one that began as the account of an active person and ends after the
        # suspension finds no session, and the coordinator then takes the session for gone.
        async with contextlib.AsyncExitStack() as looks:
            for chat in (ChatKey(key), *org.coordinators._thread_chats(key)):
                await looks.enter_async_context(org.coordinators._runtime(chat).lock)
            with as_service_account("engine"):
                world.h.iam.suspend_principal(mia)

    world.on_loop(suspend)
    world.on_loop(org.check_rights)

    # Halted with the reason, and every session of it stopped: its account could no longer act, the system did.
    assert org.coordinators.halted(key) is not None
    assert set(stopped) == ids
    assert set(stopped.values()) == {WORK_ACCOUNT}
    wait_for(
        lambda: not _live(world, ids), what="both agents to give their places back"
    )
    assert not ids & set(org.coordinators.live_sessions())
    state = world.on_loop(lambda: org.coordinators.state(key))
    assert not state.live
    assert state.error is not None and "suspended" in state.error


@pytest.mark.parametrize("how", ["suspended", "removed"])
@pytest.mark.parametrize("through", ["a check", "a wake"])
def test_a_person_who_is_back_has_their_coordinator_back_with_no_switch(
    world, how, through
):
    """Mia is suspended, or removed from the workspace: her coordinator stops. Her suspension is taken back, or she
    is invited again: it works again at the next check of the rights, or at once at her Wake, and nobody switches
    it."""
    with world.as_("ada"):
        project = world.work.create_project(WS, NewProject("web"))
    mia = world.people["mia"].id
    key = project_key(project.id, mia)
    name = f"project:{project.id}"
    _switch_on(world, key, "mia")
    org = world.on_loop(lambda: world.host.organisation(ORG))
    workspace = world.h.iam.container("nexus", "workspace", WS)
    with world.as_("mia"):
        world.work.wake_coordinator(name)

    def state() -> Any:
        return world.on_loop(lambda: org.coordinators.state(key))

    wait_for(lambda: state().live, what="her coordinator live")
    version = next(
        c.version
        for c in world.on_loop(org.coordinators.switched_on_configs)
        if c.key == key
    )

    with as_service_account("engine"):
        if how == "suspended":
            world.h.iam.suspend_principal(mia)
        else:
            world.h.iam.detach_policy("builtin.member", mia, workspace)
    world.on_loop(org.check_rights)
    assert org.coordinators.halted(key) is not None
    assert not state().live
    world.on_loop(org.check_rights)  # still lost: nothing changes
    assert org.coordinators.halted(key) is not None

    with as_service_account("engine"):
        if how == "suspended":
            world.h.iam.resume_principal(mia)
        else:
            world.h.iam.attach_policy("builtin.member", mia, workspace)
    if through == "a check":
        world.on_loop(org.check_rights)
        assert org.coordinators.halted(key) is None
        assert state().error is None
    with world.as_("mia"):
        world.work.wake_coordinator(name)

    wait_for(lambda: state().live, what="her coordinator live again")
    assert org.coordinators.halted(key) is None
    # The switch is the one she made: nobody touched it.
    [config] = [
        c for c in world.on_loop(org.coordinators.switched_on_configs) if c.key == key
    ]
    assert config.version == version


def test_news_that_came_before_the_check_starts_the_coordinator_when_its_person_is_back(
    world,
):
    """Mia is suspended, and news wakes her coordinator before a check of the rights: its start is refused. Once her
    suspension is taken back, the next check starts it with that news, and nothing else wakes it."""
    with world.as_("ada"):
        project = world.work.create_project(WS, NewProject("web"))
    mia = world.people["mia"].id
    key = project_key(project.id, mia)
    _switch_on(world, key, "mia")
    org = world.on_loop(lambda: world.host.organisation(ORG))

    def state() -> Any:
        return world.on_loop(lambda: org.coordinators.state(key))

    with as_service_account("engine"):
        world.h.iam.suspend_principal(mia)
    world.on_loop(lambda: org.coordinators.wake(key, "The build ended"))
    wait_for(lambda: not state().starting, what="its start to be refused")
    refused = state()
    assert (refused.live, refused.queued) == (False, 1)
    assert "suspended" in refused.error
    world.on_loop(org.check_rights)
    assert org.coordinators.halted(key) is not None

    with as_service_account("engine"):
        world.h.iam.resume_principal(mia)
    world.on_loop(org.check_rights)

    wait_for(lambda: state().live, what="her coordinator live")
    # The news is kept for it: this agent waits at a request first, as after any fresh start.
    assert state().queued == 1


def test_a_right_that_cannot_be_read_neither_stops_a_coordinator_nor_brings_it_back(
    world, monkeypatch
):
    with world.as_("ada"):
        project = world.work.create_project(WS, NewProject("web"))
    mia = world.people["mia"].id
    key = project_key(project.id, mia)
    _switch_on(world, key, "mia")
    org = world.on_loop(lambda: world.host.organisation(ORG))
    member = world.work._member

    def away(*args: Any, **kwargs: Any) -> bool:
        raise ConnectionError("IAM does not answer")

    monkeypatch.setattr(world.work, "_member", away)
    world.on_loop(org.check_rights)
    assert org.coordinators.halted(key) is None

    monkeypatch.setattr(world.work, "_member", member)
    with as_service_account("engine"):
        world.h.iam.suspend_principal(mia)
    world.on_loop(org.check_rights)
    halted = org.coordinators.halted(key)
    assert halted is not None and "suspended" in halted
    with as_service_account("engine"):
        world.h.iam.resume_principal(mia)

    monkeypatch.setattr(world.work, "_member", away)
    world.on_loop(org.check_rights)
    assert org.coordinators.halted(key) == halted

    monkeypatch.setattr(world.work, "_member", member)
    world.on_loop(org.check_rights)
    assert org.coordinators.halted(key) is None


def test_an_organisation_coordinator_whose_start_a_restart_cut_starts_again_at_adoption(
    world,
):
    with world.as_("ada"):
        project = world.work.create_project(WS, NewProject("home"))
    mia = world.people["mia"].id
    org = world.on_loop(lambda: world.host.organisation(ORG))

    async def home() -> Any:
        settings = await org.coordinators.settings()
        return await org.coordinators.configure_settings(
            dataclasses.replace(settings, home_project=project.id)
        )

    world.on_loop(home)
    key = organisation_key(ORG, mia)
    organisation = world.h.iam.container("nexus", "organization", ORG)
    assert organisation is not None
    # Her organisation coordinator is hers to configure as a member of the organisation.
    with as_service_account("engine"):
        world.h.attach("builtin.member", mia, organisation)
    home_container = world.h.iam.container("work", "project", str(project.id))
    assert home_container is not None
    _switch_on(world, key, "mia", [organisation, home_container])

    # A start the stop cut: saved launching, with its run id, never asked.
    async def cut() -> None:
        await DocumentCoordinatorSessions(world.host._store, ORG).save(
            CoordinatorSession(key, "claude", run_id="cut-1", launching=True)
        )

    world.on_loop(cut)
    world.host.stop()
    start_unswept(world.host)
    wait_for(lambda: world.host.serving, what="the work lease again")

    # Adopted: asked again, in the home project, as Mia's organisation coordinator.
    sessions = wait_for(
        lambda: _coordinator_sessions(world, project.id),
        what="the organisation coordinator's session",
    )
    assert sessions[0].owner == mia
    org = world.on_loop(lambda: world.host.organisation(ORG))
    state = world.on_loop(lambda: org.coordinators.state(key))
    wait_for(
        lambda: world.on_loop(lambda: org.coordinators.state(key)).live,
        what="it live",
    )
    assert state.error is None

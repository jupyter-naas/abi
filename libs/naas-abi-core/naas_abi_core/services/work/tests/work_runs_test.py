"""Runs on agent sessions: the work service with a real IAM, the `agent_session` service with the fake ACP agent (in
process), and a bus in this process between them. On the SQLite and the PostgreSQL document adapters.

In workspace `ws-1`: `mia` and `max` are members, `vera` a viewer; `sam` is an admin of `ws-2`. A run's agent
session belongs to the person whose call starts it, under the task's project. The work service's account (`work`)
reads it and cancels its turn; only its owner prompts it.
"""

from __future__ import annotations

import asyncio
import dataclasses
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from naas_abi_core.engine.call_context import (
    CallContext,
    Principal,
    as_service_account,
    use_call_context,
)
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.agent_session.adapters.secondary.LivePublisherAdapters import (
    LivePublisherBusAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
    FakeClock,
    OfferCheckStaticAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    Answer,
    EventKind,
    NotOwnerError,
    ServiceNotRunningError,
    Session,
    SessionNotFoundError,
    TurnRunningError,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    SessionState as AgentState,
)
from naas_abi_core.services.agent_session.AgentSessionRunner import RunnerSettings
from naas_abi_core.services.agent_session.AgentSessionService import (
    AgentSessionService,
    _cancels_for_owners,
)
from naas_abi_core.services.agent_session.iam_catalog import (
    CATALOG as AGENT_SESSION_CATALOG,
)
from naas_abi_core.services.agent_session.tests.support import FAKE, build
from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import IAMStoreMemory
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness, statement
from naas_abi_core.services.work.board.domain.models import AgentLink
from naas_abi_core.services.work.host.history import InMemoryHistory
from naas_abi_core.services.work.host.host import WorkHost, _Followed
from naas_abi_core.services.work.iam_catalog import CATALOG
from naas_abi_core.services.work.runs.adapters.secondary.agent_session_runs import (
    _STATES,
    NOT_THE_OWNER,
    AgentSessionRunEvents,
    AgentSessionRuns,
    _failing,
)
from naas_abi_core.services.work.runs.domain.models import (
    SessionFailed,
    SessionStarted,
    SessionUnavailable,
    StopDue,
    StopKind,
)
from naas_abi_core.services.work.runs.domain.models import (
    SessionState as RunSessionState,
)
from naas_abi_core.services.work.runs.domain.service import RunService
from naas_abi_core.services.work.WorkPorts import (
    NewProject,
    NewTask,
    Run,
    WorkInvalid,
    WorkNotFound,
    WorkUnavailable,
)
from naas_abi_core.services.work.WorkService import WorkService

WS = "ws-1"
# Words of the fake agent in a run's first prompt: it holds its turn until it is released, or cancelled.
HOLD = "hold"


def wait_for(check: Callable[[], Any], seconds: float = 20.0, what: str = "") -> Any:

    end = time.monotonic() + seconds
    while True:
        value = check()
        if value:
            return value
        if time.monotonic() > end:
            raise AssertionError(f"Timed out waiting for {what or check}")
        time.sleep(0.02)


class SlowOffers(OfferCheckStaticAdapter):
    """Every workspace offers everything, after `delay` seconds: an agent brought up again checks the offer first,
    and its session says `stopped` until then."""

    delay = 0.0

    def feature_offered(self, container: str | None) -> bool:
        time.sleep(self.delay)
        return super().feature_offered(container)


class LocalBus:
    """The bus's publish and subscribe in this process: each message goes to each subscriber of its topic at once,
    from the publisher's thread."""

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
        """It loses every message from now on, once the ones it delivers now are given: a report given before stays
        given, and the host's `settled` waits for its read."""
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
    runs: AgentSessionRuns
    bus: LocalBus
    people: dict[str, Any]
    state_root: Path
    offers: SlowOffers
    clock: FakeClock
    # The work service's audit events (`EventService.emit`).
    audit: list[Any] = dataclasses.field(default_factory=list)

    def as_(self, name: str):
        return self.h.as_(self.people[name])

    def run_of(self, task_id: int, agent: str = "build") -> Run:
        with as_service_account("engine"):
            runs = self.work.get_task(task_id).runs
        return next(r for r in runs if r.agent == agent)

    def live_run(self, task_id: int, agent: str = "build") -> Run:
        """The agent's run, once it names its session."""

        def found() -> Run | None:
            run = self.run_of_or_none(task_id, agent)
            return run if run is not None and run.session_id else None

        return wait_for(found, what=f"the session of {agent}")

    def run_of_or_none(self, task_id: int, agent: str) -> Run | None:
        with as_service_account("engine"):
            runs = self.work.get_task(task_id).runs
        return next((r for r in runs if r.agent == agent), None)

    def release(self, session_id: str) -> None:
        """Ends the fake agent's held turn."""
        owner = self.agent.store.get_session(session_id).owner
        folder = self.state_root / owner / session_id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "release").write_text("go")

    def state(self, session_id: str) -> str:
        return self.agent.store.get_session(session_id).state.value

    def kinds(self, session_id: str) -> list[str]:
        return [
            e.kind.value for e in self.agent.store.read_events(session_id, limit=1000)
        ]

    def turn_ends(self, session_id: str) -> list[str | None]:
        return [
            e.data.get("stop_reason")
            for e in self.agent.store.read_events(session_id, limit=1000)
            if e.kind is EventKind.TURN_END
        ]


def sid(run: Run) -> str:
    """The run's session id, once it has one."""
    assert run.session_id is not None, run
    return run.session_id


def _holding(work: WorkService, workspace: str) -> None:
    """The build agent's recipe says `hold`: its first turn waits until a test releases it."""
    with as_service_account("engine"):
        standard = next(w for w in work.list_workflows(workspace) if w.default)
        definition = dict(standard.definition)
        columns = [dict(c) for c in definition["columns"]]
        for column in columns:
            for agent in column.get("agents", []):
                if agent["id"] == "build":
                    agent["recipe"] = {**agent["recipe"], "prompt": HOLD}
        definition["columns"] = columns
        work.update_workflow(workspace, standard.id, definition, standard.version)


class _Audit:
    def __init__(self, emitted: list[Any]) -> None:
        self.emitted = emitted

    def emit(self, event: Any) -> None:
        self.emitted.append(event)


@pytest.fixture
def world(work_store, object_storage, tmp_path) -> Iterator[World]:
    iam = IAMService(IAMStoreMemory())
    iam.bootstrap()
    for catalog in (NEXUS, CATALOG, AGENT_SESSION_CATALOG):
        iam._register_catalog(catalog)
    h = IAMHarness(iam)
    workspace = h.register(WS)
    people = {name: h.user(name) for name in ("mia", "max", "vera", "sam")}
    for name, role in (("mia", "member"), ("max", "member"), ("vera", "viewer")):
        h.attach(f"builtin.{role}", people[name].id, workspace)
    h.attach("builtin.admin", people["sam"].id, h.register("ws-2"))

    bus = LocalBus()
    state_root = tmp_path / "agents"
    offers = SlowOffers()
    clock = FakeClock(datetime.now(UTC))
    agent = build(
        tmp_path,
        offers=offers,
        publisher=LivePublisherBusAdapter(bus),
        profiles=(FAKE,),
        clock=clock,
        settings=RunnerSettings(idle_check_seconds=0, idle_stop_seconds=60),
    )
    agent.set_services(IEngine.Services(iam=iam))
    agent.start_runner("engine-1")

    holder: list[WorkService] = []
    runs = AgentSessionRuns(
        agent,
        lambda w, p: holder[0]._project_container(w, p),
        {"claude": FAKE.id},
    )
    # One host: a short lease is lost on a loaded machine, and nothing here takes it over
    host = WorkHost(work_store, object_storage, sessions=runs, lease_seconds=10.0)
    work = WorkService(host, InMemoryHistory())
    holder.append(work)
    audit: list[Any] = []
    work.set_services(
        IEngine.Services(iam=iam, events=_Audit(audit))  # type: ignore[arg-type]
    )
    AgentSessionRunEvents(bus).follow(host.session_reported)
    host.start()
    wait_for(lambda: host.serving, what="the work lease")
    try:
        yield World(h, work, agent, runs, bus, people, state_root, offers, clock, audit)
    finally:
        host.stop()
        agent.stop_runner()


@pytest.fixture
def project(world: World):
    admin = world.h.user("ada")
    world.h.attach(
        "builtin.admin", admin.id, world.h.iam.container("nexus", "workspace", WS)
    )
    world.people["ada"] = admin
    with world.as_("ada"):
        project = world.work.create_project(WS, NewProject("web"))
    _holding(world.work, WS)
    return project


def first_sweep_ended(world: World) -> None:
    """Waits for the host's first sweep, which follows its start by a renewal of its lease (the next one is 5 minutes
    later). `run_settled` does not wait for it: on a slow machine, it can read a session that the test closes after
    its reports are lost."""
    wait_for(lambda: world.work.host.sweeps, what="the host's first sweep")


def _started_task(world: World, project, who: str = "mia") -> tuple[int, Run]:
    """A task that `who` moves into In progress: its build starts, and holds its first turn."""
    with world.as_(who):
        task = world.work.create_task(
            project.id, NewTask("Fix the login", stage="ready")
        )
        world.work.move_task(task.id, "in_progress")
    run = world.live_run(task.id)
    wait_for(lambda: world.state(sid(run)) == "running", what="the held turn")
    world.work.host.run_settled()  # the start's own work ends
    return task.id, world.run_of(task.id)


def test_a_task_that_enters_a_stage_with_an_agent_starts_its_session(
    world: World, project
):
    _, run = _started_task(world, project)
    session = world.agent.store.get_session(sid(run))
    # The session is the person's who moved the task, under the task's project.
    assert session.owner == world.people["mia"].id
    assert session.container is not None and session.container.endswith(
        f"/nexus:workspace/{WS}/work:project/{project.id}"
    )
    assert session.profile_id == FAKE.id
    assert run.status in ("running", "needs_you")
    # Its first prompt is the run's brief.
    wait_for(lambda: "user_message" in world.kinds(sid(run)), what="the brief")
    world.release(sid(run))
    wait_for(lambda: world.turn_ends(sid(run)) == ["end_turn"], what="the turn's end")


def test_a_turn_end_moves_the_task_on_as_its_workflow_says(world: World, project):
    """The build moves its task to Review while its turn runs (its `task.move`): its session stops once that turn
    ends, and Review's agent starts."""
    task_id, build = _started_task(world, project)

    async def agent_moves() -> Any:
        work = await world.work.host.workspace(WS)
        return await work.board.agent_move(AgentLink(sid(build)), "review")

    with world.as_("mia"):
        moved = world.work.host.run(agent_moves)
    assert moved.stage == "review"
    # Its turn still runs: the build goes on until it ends.
    assert world.run_of(task_id).status in ("running", "needs_you")
    world.release(sid(build))
    wait_for(lambda: world.turn_ends(sid(build)) == ["end_turn"], what="the turn's end")
    wait_for(
        lambda: world.run_of(task_id).status == "stopped", what="the build to stop"
    )
    review = world.live_run(task_id, "review")
    assert sid(review) != sid(build)
    assert world.agent.store.get_session(sid(review)).owner == world.people["mia"].id


def test_a_request_and_the_end_of_a_session_reach_the_run(world: World, project):
    """The bus's reports move the run: a request opened (it needs you), answered (it runs), the session closed (it
    exited). A report that comes twice changes nothing more."""
    task_id, build = _started_task(world, project)
    session_id = sid(build)
    world.release(session_id)
    wait_for(lambda: world.turn_ends(session_id) == ["end_turn"], what="the turn's end")
    with world.as_("mia"):
        world.agent.prompt(session_id, "permission")
    wait_for(lambda: world.run_of(task_id).status == "needs_you", what="the request")
    request = world.agent.store.get_session(session_id).open_request_ids[0]
    with world.as_("mia"):
        world.agent.answer(session_id, request, Answer(option_id="allow"))
    wait_for(lambda: world.run_of(task_id).status == "running", what="the answer")
    world.work.host.session_reported(session_id)  # again
    world.work.host.run_settled()
    assert world.run_of(task_id).status == "running"
    with world.as_("mia"):
        world.agent.close(session_id)
    wait_for(lambda: world.run_of(task_id).status == "exited", what="the run to exit")
    world.work.host.session_reported(session_id)  # again
    world.work.host.run_settled()
    assert world.run_of(task_id).status == "exited"


def test_a_lost_report_is_read_again_by_the_sweep(world: World, project):
    task_id, build = _started_task(world, project)
    first_sweep_ended(world)
    world.bus.drop_from_now()
    world.work.host.run_settled()  # the reports given before are read, before the close
    with world.as_("mia"):
        world.agent.close(sid(build))
    world.work.host.run_settled()
    assert world.run_of(task_id).status in ("running", "needs_you")

    async def follow_up() -> None:
        await (await world.work.host.workspace(WS)).follow_up()

    with as_service_account("engine"):
        world.work.host.run(follow_up)
    assert world.run_of(task_id).status == "exited"


def test_a_session_read_as_gone_keeps_its_read_number_only_while_the_host_follows_it(
    world: World, project, monkeypatch
):
    """A read that finds no session records its read number (an older read never writes over it), and no state: the
    number goes once the host no longer follows the session, so an ended session leaves nothing behind."""
    task_id, build = _started_task(world, project)
    session = sid(build)
    host = world.work.host

    async def gone(session_id: str) -> None:
        return None

    monkeypatch.setattr(world.runs, "state", gone)

    async def read() -> None:
        await host._read_run(session, task_id)

    async def facts() -> None:
        await host._agent_facts()

    with as_service_account("engine"):
        host.run(read)
        host.run(facts)
        assert session in host._run_written and session not in host._run_seen
        host._following.pop(session)  # the sweep no longer follows it
        host.run(facts)
    assert session not in host._run_written


def test_who_reads_a_run_s_session_and_who_prompts_it(world: World, project):
    task_id, build = _started_task(world, project)
    session_id = sid(build)
    # Another person reads it through the task only: the session is personal to its owner.
    with world.as_("vera"):
        assert world.work.get_task(task_id).runs
        with pytest.raises(SessionNotFoundError):
            world.agent.events(session_id)
    # The work service's account reads it, as the task's route does for a reader of the task.
    with as_service_account("work"):
        assert world.agent.events(session_id)
        assert world.agent.get(session_id).id == session_id
        # It prompts nothing and answers nothing. (It may close a session under a project, for the Master of a person
        # who left whose own account may no longer act: `work_agent_tools_test`.)
        with pytest.raises(PermissionDeniedError):
            world.agent.prompt(session_id, "text")
    with world.as_("max"), pytest.raises((PermissionDeniedError, SessionNotFoundError)):
        world.agent.prompt(session_id, "text")
    # Its owner does.
    world.release(session_id)
    wait_for(lambda: world.turn_ends(session_id) == ["end_turn"], what="the turn's end")
    with world.as_("mia"):
        world.agent.prompt(session_id, "text")
    wait_for(lambda: len(world.turn_ends(session_id)) == 2, what="the owner's turn")


def test_the_work_account_reads_no_session_outside_a_project(world: World, project):
    with world.as_("mia"):
        container = world.h.iam.container("nexus", "workspace", WS)
        from naas_abi_core.engine.call_context import inside

        with inside(container):
            own = world.agent.start(workspace_id=WS, profile_id=FAKE.id, prompt="text")
    with as_service_account("work"):
        with pytest.raises((SessionNotFoundError, PermissionDeniedError)):
            world.agent.events(own.id)
        with pytest.raises((SessionNotFoundError, PermissionDeniedError)):
            world.agent.cancel(own.id)
    # Nor does a platform admin cancel another person's session.
    root = world.h.user("root")
    world.h.attach("builtin.platform_admin", root.id)
    with world.h.as_(root), pytest.raises(PermissionDeniedError):
        world.agent.cancel(own.id)


def test_stop_run_cancels_the_session_as_the_work_account(world: World, project):
    task_id, build = _started_task(world, project)
    session_id = sid(build)
    # Another member stops it: the turn is cancelled, though the session is mia's.
    with world.as_("max"):
        stopped = world.work.stop_run(task_id, build.id)
    assert stopped.status == "stopped"
    # Its audit event: the run, by its stopper.
    (event,) = [e for e in world.audit if type(e).__name__ == "WorkRunStopped"]
    assert (event.user, event.task_id, event.run_id) == (
        world.people["max"].id,
        str(task_id),
        build.id,
    )
    wait_for(
        lambda: world.turn_ends(session_id) == ["cancelled"], what="the cancelled turn"
    )
    assert world.agent.store.get_session(session_id).owner == world.people["mia"].id


def test_a_stop_where_no_agent_runs_is_unavailable_and_changes_nothing(
    world: World, project, tmp_path, monkeypatch
):
    task_id, started = _started_task(world, project)
    elsewhere = build(tmp_path / "elsewhere", store=world.agent.store, profiles=(FAKE,))
    elsewhere.set_services(
        IEngine.Services(iam=world.h.iam)
    )  # no runner: another process
    monkeypatch.setattr(world.runs, "_sessions", elsewhere)
    with world.as_("max"), pytest.raises(WorkUnavailable):
        world.work.stop_run(task_id, started.id)
    run = world.run_of(task_id)
    assert run.status in ("running", "needs_you") and run.error is None
    assert "turn_end" not in world.kinds(sid(started))
    # A service this process cannot reach at all (a client engine whose serving engine is away): not even the
    # session's state is read, and that is never "nothing to stop".
    monkeypatch.setattr(world.runs, "_sessions", Unreachable())
    with world.as_("max"), pytest.raises(WorkUnavailable):
        world.work.stop_run(task_id, started.id)
    assert world.run_of(task_id).status in ("running", "needs_you")
    world.release(sid(started))


class Unreachable:
    """An agent session service that does not answer: each call fails."""

    def __getattr__(self, name: str) -> Callable[..., Any]:
        def call(*args: Any, **kwargs: Any) -> Any:
            raise ServiceNotRunningError("the agent session service does not answer")

        return call


def test_a_start_needs_start_session_as_the_caller(world: World, project):
    """A caller with `StartRun` and no `agent_session:StartSession` under the project is refused at once."""
    with world.as_("mia"):
        task = world.work.create_task(
            project.id, NewTask("Fix the login", stage="ready")
        )
    workspace = world.h.iam.container("nexus", "workspace", WS)
    world.h.grant(
        world.people["max"].id,
        statement("Deny", ["agent_session:StartSession"], ["*"]),
        scope=workspace,
    )
    with world.as_("max"), pytest.raises(PermissionDeniedError):
        world.work.start_run(task.id, "build")
    with world.as_("mia"):
        run = world.work.start_run(task.id, "build")
    assert run.agent == "build"
    world.live_run(task.id)


def test_a_person_without_get_task_reads_no_run(world: World, project):
    task_id, build = _started_task(world, project)
    with world.as_("sam"):
        with pytest.raises(WorkNotFound):
            world.work.get_task(task_id)
        with pytest.raises(WorkNotFound):
            world.work.stop_run(task_id, build.id)
    # One who sees the task (it lists it) but may not read it is refused.
    world.h.grant(
        world.people["sam"].id,
        statement("Allow", ["work:ListTasks"], ["*"]),
    )
    with world.as_("sam"), pytest.raises(PermissionDeniedError):
        world.work.get_task(task_id)


def _agent_moves(world: World, session_id: str, stage: str) -> None:
    """The agent of `session_id` moves its task (its `task.move`)."""

    async def moves() -> Any:
        work = await world.work.host.workspace(WS)
        return await work.board.agent_move(AgentLink(session_id), stage)

    with world.as_("mia"):
        world.work.host.run(moves)


def _sweep(world: World) -> None:
    """The host's follow-up of the workspace, as a sweep runs it."""
    host = world.work.host

    async def sweep() -> None:
        await host._follow_up(WS, await host.workspace(WS))

    with as_service_account("engine"):
        host.run(sweep)
    host.run_settled()  # what it started in the background (a stop tried again)


def test_a_task_sent_back_resumes_its_agent_that_stopped_when_idle(
    world: World, project
):
    """The build's agent stopped when idle (`stopped`), and a sweep forgot its ended run. The task comes back to In
    progress: the session is brought up again, slowly, and the run stays live meanwhile; the host follows it again,
    so a request reaches the run with no sweep."""
    task_id, started = _started_task(world, project)
    session_id = sid(started)
    _agent_moves(world, session_id, "review")
    world.release(session_id)
    wait_for(
        lambda: world.run_of(task_id).status == "stopped", what="the build to stop"
    )
    wait_for(lambda: world.state(session_id) == "idle", what="the build's turn end")
    world.clock.advance(61)
    world.agent.runner.check_idle()
    wait_for(lambda: world.state(session_id) == "stopped", what="the idle stop")
    world.work.host.run_settled()
    _sweep(world)
    assert session_id not in world.work.host._following

    world.offers.delay = 0.5
    with world.as_("mia"):
        world.work.move_task(task_id, "in_progress")
    wait_for(
        lambda: world.run_of(task_id).status in ("running", "needs_you"),
        what="the resume",
    )
    assert sid(world.run_of(task_id)) == session_id
    world.work.host.run_settled()
    assert world.run_of(task_id).status in ("running", "needs_you")
    wait_for(lambda: world.state(session_id) == "idle", what="the agent up again")
    world.work.host.run_settled()
    assert world.run_of(task_id).status == "running"
    assert session_id in world.work.host._following

    world.offers.delay = 0.0
    with world.as_("mia"):
        world.agent.prompt(session_id, "permission")
    wait_for(
        lambda: world.run_of(task_id).status == "needs_you",
        what="the request, with no sweep",
    )


def test_a_session_followed_during_a_sweep_stays_followed(world: World, project):
    host = world.work.host

    class Racing:
        """A follow-up during which a session starts; `complete`: every project was read."""

        def __init__(self, complete: bool) -> None:
            self.complete = complete

        async def follow_up(self) -> tuple[dict[str, int], bool]:
            host._following["started-meanwhile"] = (WS, 7)
            return {}, self.complete

    def follow(complete: bool) -> None:
        with as_service_account("engine"):
            host.run(lambda: host._follow_up(WS, cast(Any, Racing(complete))))

    host._following["ended-before"] = (WS, 1)
    follow(complete=False)  # a project was not read: nothing is forgotten
    assert {"ended-before", "started-meanwhile"} <= set(host._following)
    follow(complete=True)
    assert "started-meanwhile" in host._following
    assert "ended-before" not in host._following


def test_a_session_started_just_before_a_sweep_stays_followed_until_its_run_names_it(
    world: World, project
):
    """A run's start follows its session as the start returns, and writes the run's session after: a sweep that reads
    the runs in between does not find it. It stays followed (its wait still reaches its coordinator); the next sweep
    forgets it if its run still does not name it."""
    host = world.work.host

    class Unnamed:
        """A complete read of the runs that names no session yet: no run of the task names it either."""

        class runs:
            @staticmethod
            async def sessions(task_id: int) -> list[Any]:
                return []

        async def follow_up(self) -> tuple[dict[str, int], bool]:
            return {}, True

    class Sessions:
        async def start(self, spec: Any) -> SessionStarted:
            return SessionStarted("just-started")

    async def start() -> None:  # the stage engine's start of a run, through the host
        followed = _Followed(
            cast(Any, Sessions()),
            host._following,
            WS,
            host._followed,
            host._follows_soon,
        )
        await followed.start(cast(Any, SimpleNamespace(task_id=7)))

    def follow() -> None:
        host.run(lambda: host._follow_up(WS, cast(Any, Unnamed())))

    with as_service_account("engine"):
        host.run(start)
        follow()
        assert "just-started" in host._following
        follow()
        assert "just-started" not in host._following


def test_an_automatic_stop_where_no_agent_runs_keeps_the_run_and_says_why(
    world: World, project, tmp_path, monkeypatch
):
    task_id, started = _started_task(world, project)
    elsewhere = build(tmp_path / "elsewhere", store=world.agent.store, profiles=(FAKE,))
    elsewhere.set_services(IEngine.Services(iam=world.h.iam))  # no runner
    monkeypatch.setattr(world.runs, "_sessions", elsewhere)
    with world.as_("ada"):
        world.work.move_task(task_id, "done")  # its build stops once its turn ends
        world.work.archive_task(task_id)  # its build stops now
    run = wait_for(
        lambda: (r := world.run_of(task_id)).error is not None and r,
        what="the reason it did not stop",
    )
    assert run.status in ("running", "needs_you")
    assert run.error.startswith("Couldn't stop it")
    assert "turn_end" not in world.kinds(sid(started))
    world.release(sid(started))  # the stop at the turn's end is refused too
    wait_for(lambda: world.turn_ends(sid(started)) == ["end_turn"], what="the turn end")
    world.work.host.run_settled()
    assert world.run_of(task_id).status in ("running", "needs_you")
    # Once an agent runs where it is asked again, the next follow-up stops it.
    monkeypatch.undo()
    _sweep(world)
    run = world.run_of(task_id)
    assert (run.status, run.error) == ("stopped", None)


def _no_runner(world: World, tmp_path: Path, monkeypatch) -> None:
    """From now on, the work service's sessions are those of a process that runs no agent."""
    elsewhere = build(tmp_path / "elsewhere", store=world.agent.store, profiles=(FAKE,))
    elsewhere.set_services(IEngine.Services(iam=world.h.iam))
    monkeypatch.setattr(world.runs, "_sessions", elsewhere)


def _run_service(world: World) -> RunService:
    async def runs() -> RunService:
        return (await world.work.host.workspace(WS)).runs

    with as_service_account("engine"):
        return cast(RunService, world.work.host.run(runs))


def _idle_task(world: World, project) -> tuple[int, Run]:
    task_id, started = _started_task(world, project)
    world.release(sid(started))
    wait_for(lambda: world.state(sid(started)) == "idle", what="idle")
    world.work.host.run_settled()
    return task_id, started


def test_a_task_back_in_its_column_keeps_the_run_whose_stop_was_missed(
    world: World, project, tmp_path, monkeypatch
):
    task_id, started = _idle_task(world, project)
    _no_runner(world, tmp_path, monkeypatch)
    with world.as_("ada"):
        world.work.move_task(task_id, "ready")  # leaving In progress stops its build
    world.work.host.run_settled()
    error = world.run_of(task_id).error
    assert error is not None and error.startswith("Couldn't stop it")
    with world.as_("ada"):
        world.work.move_task(task_id, "in_progress")  # its build is the column's again
    world.work.host.run_settled()
    monkeypatch.undo()
    _sweep(world)
    run = world.run_of(task_id)
    assert run.id == started.id and run.status in ("running", "needs_you")
    _sweep(world)  # nothing is due any more
    assert world.run_of(task_id).status in ("running", "needs_you")


def test_a_stop_tried_again_and_refused_is_not_tried_again(
    world: World, project, tmp_path, monkeypatch
):
    task_id, _ = _idle_task(world, project)
    _no_runner(world, tmp_path, monkeypatch)
    with world.as_("ada"):
        world.work.move_task(task_id, "ready")
    world.work.host.run_settled()
    monkeypatch.undo()
    tries: list[str] = []

    async def refused(session_id: str) -> None:
        tries.append(session_id)
        raise SessionFailed("There is no such agent session.")

    monkeypatch.setattr(world.runs, "stop", refused)
    _sweep(world)
    _sweep(world)
    assert len(tries) == 1
    run = world.run_of(task_id)
    assert run.status in ("running", "needs_you")
    assert run.error is not None and "There is no such agent session" in run.error


def test_a_base_refusal_tried_again_fails_the_run(
    world: World, project, tmp_path, monkeypatch
):
    task_id, started = _idle_task(world, project)
    _no_runner(world, tmp_path, monkeypatch)
    runs = _run_service(world)

    async def refuse() -> None:
        await runs._reject_base(started.id, "Its base is not the task's.")

    with as_service_account("engine"):
        world.work.host.run(refuse)
    assert world.run_of(task_id).status in ("running", "needs_you")
    monkeypatch.undo()
    _sweep(world)
    run = world.run_of(task_id)
    assert (run.status, run.error) == ("failed", "Its base is not the task's.")


def _stored(world: World, run_id: str) -> Any:
    """The run as the stage engine stores it, with its `stop_due`."""
    runs = _run_service(world)

    async def read() -> Any:
        return await runs._runs.get(run_id)

    with as_service_account("engine"):
        return world.work.host.run(read)


def test_a_stop_refused_for_now_stays_due(world: World, project, tmp_path, monkeypatch):
    """Another stop of it in flight (yours) may still fail: the automatic one stays due."""
    task_id, started = _idle_task(world, project)
    _no_runner(world, tmp_path, monkeypatch)
    with world.as_("ada"):
        world.work.move_task(task_id, "ready")
    world.work.host.run_settled()
    monkeypatch.undo()
    runs = _run_service(world)
    runs._stopping.add(started.id)  # a stop of it is in flight
    try:
        _sweep(world)
    finally:
        runs._stopping.discard(started.id)
    assert world.run_of(task_id).status in ("running", "needs_you")
    assert _stored(world, started.id).stop_due is not None
    _sweep(world)
    assert world.run_of(task_id).status == "stopped"


def test_a_base_stop_tried_again_leaves_a_run_that_ended_as_it_ended(
    world: World, project, tmp_path, monkeypatch
):
    task_id, started = _idle_task(world, project)
    _no_runner(world, tmp_path, monkeypatch)
    runs = _run_service(world)

    async def refuse() -> None:
        await runs._reject_base(started.id, "Its base is not the task's.")

    with as_service_account("engine"):
        world.work.host.run(refuse)
    read = _stored(world, started.id)  # as a follow-up read it, before it ended
    assert read.stop_due is not None
    monkeypatch.undo()
    with world.as_("max"):
        world.work.stop_run(task_id, started.id)  # it ends meanwhile

    async def retry() -> None:
        await runs._retry_stop(read, read.stop_due)

    with as_service_account("engine"):
        world.work.host.run(retry)
    stored = _stored(world, started.id)
    assert (stored.status.value, stored.end_reason, stored.error) == (
        "stopped",
        "you stopped it",
        None,
    )


def test_a_stop_of_a_task_off_its_board_stays_due(
    world: World, project, tmp_path, monkeypatch
):
    task_id, started = _idle_task(world, project)
    _no_runner(world, tmp_path, monkeypatch)
    runs = _run_service(world)

    async def off_the_board() -> None:
        await runs._end_sessions(task_id, "the task left the board")

    with as_service_account("engine"):
        world.work.host.run(off_the_board)
    read = _stored(world, started.id)
    assert read.stop_due == StopDue(
        StopKind.GONE, "the task left the board", read.stop_due.stamp
    )
    monkeypatch.undo()
    tasks = runs._tasks
    task = tasks.task

    async def elsewhere(asked: int) -> Any:  # in no project of the run's board
        info = await task(asked)
        return dataclasses.replace(info, project_id=info.project_id + 1000)

    monkeypatch.setattr(tasks, "task", elsewhere)

    async def retry() -> None:
        await runs._retry_stop(read, read.stop_due)

    with as_service_account("engine"):
        world.work.host.run(retry)
    stored = _stored(world, started.id)
    assert (stored.status.value, stored.end_reason) == (
        "stopped",
        "the task left the board",
    )


def test_an_agent_that_does_not_answer_gets_its_time_before_its_stop(
    world: World, project, monkeypatch
):
    """No answer is no telling: it may still write its reply, as a busy agent does."""
    task_id, _ = _idle_task(world, project)
    runs = _run_service(world)
    monkeypatch.setattr(runs, "_stop_wait", 2.0)
    monkeypatch.setattr(world.runs, "_sessions", Unreachable())
    asked = time.monotonic()
    with world.as_("ada"):
        world.work.move_task(task_id, "ready")
    run = wait_for(
        lambda: (r := world.run_of(task_id)).error is not None and r,
        what="the stop that is not done",
    )
    assert time.monotonic() - asked >= 2.0
    assert run.error.startswith("Couldn't stop it")
    world.work.host.run_settled()


def test_one_run_that_cannot_be_read_does_not_stop_the_follow_up(
    world: World, project, monkeypatch
):
    _, unreadable = _started_task(world, project)
    closed_task, closed = _started_task(world, project)
    first_sweep_ended(world)
    world.bus.drop_from_now()
    world.work.host.run_settled()  # the reports given before are read, before the close
    with world.as_("mia"):
        world.agent.close(sid(closed))
    world.work.host.run_settled()
    state = world.runs.state

    async def failing(session_id: str) -> Any:
        if session_id == sid(unreadable):
            raise RuntimeError("unreadable")
        return await state(session_id)

    monkeypatch.setattr(world.runs, "state", failing)

    async def follow_up() -> tuple[dict[str, int], bool]:
        return await (await world.work.host.workspace(WS)).follow_up()

    with as_service_account("engine"):
        live, complete = world.work.host.run(follow_up)
    assert complete and {sid(unreadable), sid(closed)} <= set(live)
    assert world.run_of(closed_task).status == "exited"


def test_only_the_built_in_work_account_in_process_cancels_for_owners():
    with as_service_account("work"):
        assert _cancels_for_owners()
    named_work = CallContext(
        principal=Principal(
            id="sa_0123456789abcdef", kind="service_account", name="work"
        )
    )
    with use_call_context(named_work):
        assert not _cancels_for_owners()


def test_a_refusal_to_a_non_owner_names_the_run_only_for_the_callers_own_calls():
    """A resume or a prompt as the caller says whose session it is; a call as the work service's account gives the
    service's own text (so does each refusal over NATS, where it is a plain `PermissionDeniedError`)."""

    def refused() -> None:
        raise NotOwnerError(
            "agent_session:Cancel",
            "agent_session:session/u/s",
            message="Only the owner of a session acts on it",
        )

    with pytest.raises(SessionFailed) as as_caller:
        _failing(refused, NOT_THE_OWNER)
    assert str(as_caller.value) == NOT_THE_OWNER
    with pytest.raises(SessionFailed) as as_account:
        _failing(refused)
    assert "Only the owner of a session acts on it" in str(as_account.value)


def test_a_prompt_while_a_turn_runs_says_so_when_the_state_cannot_be_read():
    """The state tells only whether the turn waits for an answer: no answer keeps "a turn runs"."""

    class Busy:
        def prompt(self, session_id: str, text: str) -> None:
            raise TurnRunningError("A turn runs")

        def get(self, session_id: str) -> None:
            raise ServiceNotRunningError("the agent session service does not answer")

    runs = AgentSessionRuns(Busy(), lambda workspace, project: "c")
    with pytest.raises(SessionFailed) as failed:
        asyncio.run(runs.prompt("s1", "text"))
    assert not isinstance(failed.value, SessionUnavailable)
    assert isinstance(failed.value.__cause__, TurnRunningError)


class ReadRefused:
    """The `agent_session` service as an account that may not read a session finds it: `error` for each read of a
    session, the service itself for the rest."""

    def __init__(self, inner: Any, error: Callable[[str], Exception]) -> None:
        self._inner = inner
        self._error = error

    def get(self, session_id: str) -> Any:
        raise self._error(session_id)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def _not_seen(session_id: str) -> Exception:
    # What IAM gives a caller that may not see the session.
    return SessionNotFoundError(session_id)


def _refused(session_id: str) -> Exception:
    return PermissionDeniedError(
        "agent_session:GetSession", f"agent_session:session/u/{session_id}"
    )


@pytest.mark.parametrize("refusal", [_not_seen, _refused], ids=["not_seen", "refused"])
def test_a_stop_that_may_not_read_the_session_is_not_done(
    world: World, project, monkeypatch, refusal
):
    """A run's agent session is never deleted: a stop whose read of it is refused (the session is not under a
    project, or the work account has no `builtin.work` yet) cancels nothing, and never says "stopped"."""
    task_id, started = _started_task(world, project)
    monkeypatch.setattr(world.runs, "_sessions", ReadRefused(world.agent, refusal))
    with world.as_("max"), pytest.raises(WorkInvalid) as refused:
        world.work.stop_run(task_id, started.id)
    assert "Couldn't stop it" in str(refused.value)
    run = world.run_of(task_id)
    assert run.status in ("running", "needs_you")
    assert run.error is not None and "Couldn't stop it" in run.error
    assert "turn_end" not in world.kinds(sid(started))
    monkeypatch.undo()
    world.release(sid(started))


def test_a_refused_read_of_a_session_s_state_is_no_telling_and_not_gone():
    class Sessions:
        def __init__(self, error: Exception) -> None:
            self.error = error
            self.cancels: list[str] = []

        def get(self, session_id: str) -> Any:
            raise self.error

        def cancel(self, session_id: str) -> bool:
            self.cancels.append(session_id)
            return True

    refused = Sessions(_refused("s1"))
    runs = AgentSessionRuns(refused, lambda workspace, project: "c")
    with pytest.raises(SessionUnavailable):
        asyncio.run(runs.state("s1"))
    with pytest.raises(SessionFailed) as failed:
        asyncio.run(runs.stop("s1"))
    assert not isinstance(failed.value, SessionUnavailable)

    not_seen = Sessions(_not_seen("s1"))
    runs = AgentSessionRuns(not_seen, lambda workspace, project: "c")
    assert asyncio.run(runs.state("s1")) is None
    with pytest.raises(SessionFailed) as failed:
        asyncio.run(runs.stop("s1"))
    assert not isinstance(failed.value, SessionUnavailable)
    assert refused.cancels == not_seen.cancels == []


def test_each_agent_session_state_has_a_run_state():
    assert set(_STATES) == set(AgentState)


def test_a_taken_over_session_is_busy_and_a_stop_cancels_no_turn():
    """The owner of a task's agent session may take it over: the run reads it
    as running (not ended), and a stop cancels nothing (no turn runs)."""

    class Sessions:
        def __init__(self) -> None:
            self.cancels: list[str] = []

        def get(self, session_id: str) -> Any:
            return dataclasses.replace(
                _session_of(session_id), state=AgentState.TAKEN_OVER
            )

        def cancel(self, session_id: str) -> bool:
            self.cancels.append(session_id)
            return False

    sessions = Sessions()
    runs = AgentSessionRuns(sessions, lambda workspace, project: "c")
    state = asyncio.run(runs.state("s1"))
    assert state == RunSessionState.RUNNING and not state.ended
    asyncio.run(runs.stop("s1"))
    assert sessions.cancels == ["s1"]


def _session_of(session_id: str) -> Session:
    at = datetime(2026, 12, 1, tzinfo=UTC)
    return Session(
        id=session_id,
        owner="u",
        workspace_id="ws-1",
        profile_id="fake",
        state=AgentState.IDLE,
        created_at=at,
        updated_at=at,
        last_activity_at=at,
    )


def test_the_service_s_runs_clone_the_project_s_repository(world: World, project):
    """`WorkService.agent_sessions` binds `repository_of` to `Project.repository`, read from a thread that is not
    the host's (as `AgentSessionRuns.start` reads it)."""
    runs = world.work.agent_sessions(world.agent)
    assert runs._repository_of(WS, project.id) is None
    world.work._in(
        WS,
        lambda work: work.projects.update_project(
            project.id, repository="forge:acme/app"
        ),
    )
    assert runs._repository_of(WS, project.id) == "forge:acme/app"

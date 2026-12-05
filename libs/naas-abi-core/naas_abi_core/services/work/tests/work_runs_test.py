"""Runs on agent sessions: the work service with a real IAM, the `agent_session` service with the fake ACP agent (in
process), and a bus in this process between them. On the SQLite and the PostgreSQL document adapters.

In workspace `ws-1`: `mia` and `max` are members, `vera` a viewer; `sam` is an admin of `ws-2`. A run's agent
session belongs to the person whose call starts it, under the task's project. The work service's account (`work`)
reads it and cancels its turn; only its owner prompts it.
"""

from __future__ import annotations

import dataclasses
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.agent_session.adapters.secondary.LivePublisherAdapters import (
    LivePublisherBusAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    Answer,
    EventKind,
    SessionNotFoundError,
)
from naas_abi_core.services.agent_session.AgentSessionService import (
    AgentSessionService,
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
from naas_abi_core.services.work.host.host import WorkHost
from naas_abi_core.services.work.iam_catalog import CATALOG
from naas_abi_core.services.work.runs.adapters.secondary.agent_session_runs import (
    AgentSessionRunEvents,
    AgentSessionRuns,
)
from naas_abi_core.services.work.WorkPorts import (
    NewProject,
    NewTask,
    Run,
    WorkNotFound,
    WorkUnavailable,
)
from naas_abi_core.services.work.WorkService import WorkService

WS = "ws-1"
# Words of the fake agent in a run's first prompt: it holds its turn until it is released, or cancelled.
HOLD = "hold"


def wait_for(check: Callable[[], Any], seconds: float = 20.0, what: str = "") -> Any:
    import time

    end = time.monotonic() + seconds
    while True:
        value = check()
        if value:
            return value
        if time.monotonic() > end:
            raise AssertionError(f"Timed out waiting for {what or check}")
        time.sleep(0.02)


class LocalBus:
    """The bus's publish and subscribe in this process: each message goes to each subscriber of its topic at once,
    from the publisher's thread."""

    def __init__(self) -> None:
        self._subscribers: list[tuple[str, Callable[[bytes], None]]] = []
        self._lock = threading.Lock()
        self.dropping = False  # a bus can lose messages

    def publish(self, topic: str, routing_key: str, payload: bytes) -> None:
        if self.dropping:
            return
        with self._lock:
            subscribers = [cb for t, cb in self._subscribers if t == topic]
        for callback in subscribers:
            callback(payload)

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
    agent = build(tmp_path, publisher=LivePublisherBusAdapter(bus), profiles=(FAKE,))
    agent.set_services(IEngine.Services(iam=iam))
    agent.start_runner("engine-1")

    holder: list[WorkService] = []
    runs = AgentSessionRuns(
        agent,
        lambda w, p: holder[0]._project_container(w, p),
        {"claude": FAKE.id},
    )
    host = WorkHost(work_store, object_storage, sessions=runs, lease_seconds=1.0)
    work = WorkService(host, InMemoryHistory())
    holder.append(work)
    work.set_services(IEngine.Services(iam=iam))
    AgentSessionRunEvents(bus).follow(host.session_reported)
    host.start()
    wait_for(lambda: host.serving, what="the work lease")
    try:
        yield World(h, work, agent, runs, bus, people, state_root)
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
    world.bus.dropping = True
    with world.as_("mia"):
        world.agent.close(sid(build))
    world.work.host.run_settled()
    assert world.run_of(task_id).status in ("running", "needs_you")

    async def follow_up() -> None:
        await (await world.work.host.workspace(WS)).follow_up()

    with as_service_account("engine"):
        world.work.host.run(follow_up)
    assert world.run_of(task_id).status == "exited"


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
        # It prompts nothing, answers nothing, closes nothing.
        with pytest.raises(PermissionDeniedError):
            world.agent.prompt(session_id, "text")
        with pytest.raises(PermissionDeniedError):
            world.agent.close(session_id)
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

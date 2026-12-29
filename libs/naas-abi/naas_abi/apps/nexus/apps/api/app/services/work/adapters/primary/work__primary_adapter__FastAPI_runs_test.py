"""A run's agent session through the routes: the work service on the core
``agent_session`` service with the fake ACP agent, both on the document store
(SQLite, and PostgreSQL with ``DOCUMENT_TEST_POSTGRES_DSN``), and the work and agent
session routes served by ``uvicorn``, so that a run's events arrive one by one.

The people and workspaces are those of ``services/work/testing.py``. The build
agent's recipe says ``hold``: the fake agent holds its first turn until the test
writes its ``release`` file.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI, Request
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import User, get_current_user_required
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary import (
    agent_sessions__primary_adapter__FastAPI as session_routes,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.testing import (
    AsHeaderUser,
    Served,
    SseReader,
    build_service,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary import (
    work__primary_adapter__FastAPI as routes,
)
from naas_abi.apps.nexus.apps.api.app.services.work.testing import (
    PREFIX,
    TEST_LEASE_SECONDS,
    WITHOUT_FEATURE,
    activity,
    document_root,
    wait_for,
    work_iam,
)
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.agent_session.AgentSessionPorts import EventKind
from naas_abi_core.services.agent_session.AgentSessionService import AgentSessionService
from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_core.services.object_storage.adapters.secondary.ObjectStorageSecondaryAdapterFS import (  # noqa: E501
    ObjectStorageSecondaryAdapterFS,
)
from naas_abi_core.services.object_storage.ObjectStorageService import ObjectStorageService
from naas_abi_core.services.work.host.history import InMemoryHistory
from naas_abi_core.services.work.host.host import WorkHost
from naas_abi_core.services.work.store.change_events import OutboxChangeEvents
from naas_abi_core.services.work.store.documents import NAMESPACE, WorkStore
from naas_abi_core.services.work.WorkService import WorkService

SESSIONS = "/api/agent-sessions"
# The fake agent's word in the build agent's recipe.
HOLD = "hold"


@dataclass
class World:
    nexus: NexusIam
    work: WorkService
    agent: AgentSessionService
    served: Served
    state_root: Path

    def client(self, name: str) -> Any:
        return self.served.client(name)

    def events_url(self, task_id: int, run_id: str) -> str:
        return f"{self.served.url}{PREFIX}/tasks/{task_id}/runs/{run_id}/events"

    def release(self, session_id: str) -> None:
        """Ends the fake agent's held turn."""
        owner = self.agent.store.get_session(session_id).owner
        folder = self.state_root / owner / session_id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "release").write_text("go")

    def state(self, session_id: str) -> str:
        return self.agent.store.get_session(session_id).state.value

    def turn_ends(self, session_id: str) -> list[str | None]:
        return [
            e.data.get("stop_reason")
            for e in self.agent.store.read_events(session_id, limit=1000)
            if e.kind is EventKind.TURN_END
        ]


def build_app(nexus: NexusIam, work: Any, sessions: Any) -> FastAPI:
    """The work routes and the agent session routes, as Nexus mounts them."""
    app = FastAPI()
    app.include_router(routes.router, prefix=PREFIX)
    app.include_router(session_routes.router, prefix=SESSIONS)
    app.add_middleware(AsHeaderUser, nexus=nexus)

    def signed_in(request: Request) -> User:
        name = request.headers.get("x-test-user", "ada")
        return User.model_construct(id=name, email=f"{name}@example.com", name=name.title())

    app.dependency_overrides[get_current_user_required] = signed_in
    app.dependency_overrides[routes.get_work_service] = lambda: work
    app.dependency_overrides[session_routes.get_agent_session_service] = lambda: sessions
    return app


def _holding(work: WorkService, workspace: str) -> None:
    """The build agent's recipe says ``hold``."""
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
def world(request, tmp_path) -> Iterator[World]:
    kind = getattr(request, "param", "sqlite")
    with work_iam() as nexus, document_root(tmp_path, kind) as root, activity():
        agent = build_service(tmp_path, nexus, root)
        agent.start_runner("engine-1")
        work = _served_work(nexus, root, tmp_path, agent)
        try:
            with Served(build_app(nexus, work, agent)) as served:
                yield World(nexus, work, agent, served, tmp_path / "agents")
        finally:
            work.host.stop()
            agent.stop_runner()


def _served_work(
    nexus: NexusIam, root: DocumentService, tmp_path: Path, agent: AgentSessionService
) -> WorkService:
    """The core work service, serving, its runs on ``agent``'s sessions."""
    store = WorkStore(root.for_namespace(NAMESPACE), OutboxChangeEvents())
    objects = ObjectStorageService(ObjectStorageSecondaryAdapterFS(str(tmp_path / "objects")))
    service = WorkService(None, InMemoryHistory(), profiles={"claude": "fake"})
    host = WorkHost(
        store, objects, sessions=service.agent_sessions(agent), lease_seconds=TEST_LEASE_SECONDS
    )
    service._host = host
    service.set_services(IEngine.Services(iam=nexus.iam))
    host.start()
    wait_for(lambda: host.serving, what="the work lease")
    return service


def _started(world: World, who: str = "mia") -> tuple[int, dict[str, Any]]:
    """A task that ``who`` moves into In progress: its build starts a session of
    ``who``'s, which holds its first turn."""
    ada = world.client("ada")
    project = ada.post(f"{PREFIX}/workspaces/ws-1/projects", json={"name": "web"})
    assert project.status_code == 201, project.text
    _holding(world.work, "ws-1")
    task = ada.post(
        f"{PREFIX}/projects/{project.json()['id']}/tasks",
        json={"title": "Fix the login", "stage": "ready"},
    )
    assert task.status_code == 201, task.text
    task_id = task.json()["id"]
    moved = world.client(who).post(f"{PREFIX}/tasks/{task_id}/move", json={"stage": "in_progress"})
    assert moved.status_code == 200, moved.text

    def live() -> dict[str, Any] | None:
        runs = ada.get(f"{PREFIX}/tasks/{task_id}/runs").json()["items"]
        return next((r for r in runs if r["agent"] == "build" and r["session_id"]), None)

    run = wait_for(live, what="the build's session")
    wait_for(lambda: world.state(run["session_id"]) == "running", what="the held turn")
    world.work.host.run_settled()
    return task_id, run


def _ends_cancelled(reader: SseReader) -> bool:
    """The stream's last turn end is a cancel, only the session's state comes after it,
    and the stream's ``end`` closes it. The stop cancels the turn, then ends the run:
    when the cancel is quick, the session's ``idle`` comes before the run's end, so it is
    part of the run."""
    assert [name for name, _ in reader.without_id] == ["end"]
    events = reader.events
    ends = [i for i, e in enumerate(events) if e.event == "turn_end"]
    assert ends, [e.event for e in events]
    last = events[ends[-1]]
    after = [e.event for e in events[ends[-1] + 1 :]]
    assert last.data["data"]["stop_reason"] == "cancelled", last.data
    assert set(after) <= {"status"}, after
    return True


@pytest.mark.parametrize("world", ["sqlite", "postgresql"], indirect=True)
def test_a_reader_of_the_task_follows_its_run_and_only_the_owner_prompts(world):
    task_id, run = _started(world)
    session_id = run["session_id"]
    # Vera, a viewer, reads the task: she follows the run's events to the end of its turn.
    reader = SseReader(
        world.events_url(task_id, run["id"]),
        user="vera",
        stop_when=lambda e: e.event == "turn_end",
    ).start()
    reader.wait(lambda e: e.event == "user_message", "the brief")
    assert reader.status == 200
    assert reader.response_headers["content-type"].startswith("text/event-stream")
    assert all(e.data["session_id"] == session_id for e in reader.events)
    world.release(session_id)
    reader.join()
    assert reader.events[-1].data["data"]["stop_reason"] == "end_turn"
    # A stream starts after ``Last-Event-ID``: the events after it, and only those.
    last = reader.events[-1].id
    later = SseReader(
        world.events_url(task_id, run["id"]),
        user="vera",
        headers={"Last-Event-ID": str(last - 1)},
        stop_when=lambda e: True,
    ).start()
    later.join()
    assert [e.id for e in later.events] == [last]

    # The session is not hers: she does not see it, nor prompt it.
    wait_for(lambda: world.state(session_id) == "idle", what="idle")
    vera, max_, mia = world.client("vera"), world.client("max"), world.client("mia")
    assert vera.get(f"{SESSIONS}/{session_id}").status_code == 404
    prompt = {"content": "text"}
    assert vera.post(f"{SESSIONS}/{session_id}/prompt", json=prompt).status_code == 404
    # Max, a member who may stop the run, does not prompt it either; Mia, its owner, does.
    assert max_.post(f"{SESSIONS}/{session_id}/prompt", json=prompt).status_code in (403, 404)
    assert mia.post(f"{SESSIONS}/{session_id}/prompt", json=prompt).status_code == 202


def test_a_stop_of_the_run_cancels_its_turn_and_ends_its_events(world):
    task_id, run = _started(world)
    session_id = run["session_id"]
    reader = SseReader(world.events_url(task_id, run["id"]), user="max").start()
    reader.wait(lambda e: e.event == "user_message", "the brief")

    stopped = world.client("max").post(f"{PREFIX}/tasks/{task_id}/runs/{run['id']}/stop")

    assert stopped.status_code == 200, stopped.text
    reader.join()  # the server ends the stream: the run ended, and its last turn
    assert reader.ended
    assert _ends_cancelled(reader)
    assert world.turn_ends(session_id) == ["cancelled"]
    # Vera reads the task but may not stop its run.
    vera = world.client("vera").post(f"{PREFIX}/tasks/{task_id}/runs/{run['id']}/stop")
    assert vera.status_code == 403


def test_a_start_with_no_free_place_waits_and_a_stop_of_its_run_ends_the_wait(world):
    task_id, _ = _started(world)
    runner = world.agent.runner
    runner.settings = dataclasses.replace(runner.settings, max_live_agents=1)
    mia, runs = world.client("mia"), f"{PREFIX}/tasks/{{}}/runs"
    project = world.client("ada").get(f"{PREFIX}/tasks/{task_id}").json()["task"]["project_id"]
    waiting = []
    for title in ("Second", "Third"):
        made = world.client("ada").post(
            f"{PREFIX}/projects/{project}/tasks", json={"title": title, "stage": "ready"}
        )
        other = made.json()["id"]
        assert (
            mia.post(f"{PREFIX}/tasks/{other}/move", json={"stage": "scoping"}).status_code == 200
        )
        world.work.host.run_settled()
        [run] = mia.get(runs.format(other)).json()["items"]
        waiting.append((other, run))

    assert [(r["status"], r["ahead"], r["session_id"]) for _, r in waiting] == [
        ("waiting", 0, None),
        ("waiting", 1, None),
    ]
    first, run = waiting[0]
    assert run["id"].startswith(f"{first}:")  # the board hears of it

    stopped = mia.post(f"{runs.format(first)}/{run['id']}/stop")

    assert (stopped.status_code, stopped.json()["status"]) == (200, "stopped")
    world.work.host.run_settled()
    assert mia.get(runs.format(first)).json()["items"] == []
    [run] = mia.get(runs.format(waiting[1][0])).json()["items"]
    assert (run["status"], run["ahead"]) == ("waiting", 0)


def test_what_the_owner_does_with_the_session_after_the_run_is_not_given(world):
    """A stop ends the run, not the session: it stays its owner's. What she does with it then is hers."""
    task_id, run = _started(world)
    session_id = run["session_id"]
    stopped = world.client("max").post(f"{PREFIX}/tasks/{task_id}/runs/{run['id']}/stop")
    assert stopped.status_code == 200, stopped.text
    wait_for(lambda: world.turn_ends(session_id) == ["cancelled"], what="the cancel")
    wait_for(lambda: world.state(session_id) == "stopped", what="its agent's stop")
    mia = world.client("mia")
    later = mia.post(f"{SESSIONS}/{session_id}/prompt", json={"content": "text"})
    assert later.status_code == 202, later.text
    turn = later.json()["turn_id"]
    wait_for(lambda: len(world.turn_ends(session_id)) == 2, what="her own turn")

    reader = SseReader(world.events_url(task_id, run["id"]), user="vera").start().join()

    assert reader.status == 200 and reader.ended
    assert turn not in {e.data["turn_id"] for e in reader.events}
    assert _ends_cancelled(reader)
    # Her own stream of the session has it.
    own = SseReader(
        f"{world.served.url}{SESSIONS}/{session_id}/stream",
        user="mia",
        stop_when=lambda e: e.event == "turn_end" and e.data["turn_id"] == turn,
    ).start()
    assert own.join().stopped


def test_without_the_task_or_the_service_the_events_are_not_given(world):
    task_id, run = _started(world)
    url = f"{PREFIX}/tasks/{task_id}/runs/{run['id']}/events"
    # Carol, an admin of ws-2, may not read the task; Dave may not use the feature.
    for person in ("carol", WITHOUT_FEATURE):
        reader = SseReader(f"{world.served.url}{url}", user=person).start().join()
        assert reader.status == 404, person
    # Without ``GetTask``, a read of the run's events is refused.
    workspace = world.nexus.workspace("org-1", "ws-1")
    world.nexus.deny("vera", ["work:GetTask"], ["${scope}/*"], workspace)
    assert world.client("vera").get(url).status_code in (403, 404)
    # A run that does not exist, and a task that does not exist, are not found.
    ada = world.client("ada")
    assert ada.get(f"{PREFIX}/tasks/{task_id}/runs/no-such-run/events").status_code == 404
    assert ada.get(f"{PREFIX}/tasks/999999/runs/{run['id']}/events").status_code == 404
    # The route needs no agent session service in its process: the work service reads
    # them (a client engine's, over NATS: work__primary_adapter__run_events_two_processes_test).
    with Served(build_app(world.nexus, world.work, None)) as elsewhere:
        reader = SseReader(
            f"{elsewhere.url}{url}", user="ada", stop_when=lambda e: e.event == "user_message"
        ).start()
        assert reader.join().stopped and reader.status == 200
    world.release(run["session_id"])

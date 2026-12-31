"""The audit records of one task, from Ready to Done: exactly what happened, nothing missing and nothing false.

The world of `landing_world.py` (the work service, the agent sessions and IAM, all real; a fake ACP agent) with an event
service that keeps each event, and IAM's action log on. The agents run on their person's own login: `ada` may not use the
organisation's key, and nobody asks for it."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from naas_abi_core.services.agent_session.tests.own_logins import ORG_KEY, add_login
from naas_abi_core.services.event.EventService import stamp
from naas_abi_core.services.iam import action_log
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_source_control import (
    SourceControlWorld,
)
from naas_abi_core.services.work.tests.landing_world import (
    FIRST,
    WS,
    InMemoryForge,
    World,
    ended,
    landing_world,
    project_on,
    uses_the_features,
)
from naas_abi_core.services.work.WorkPorts import NewProject, NewTask, SendBack

REPOSITORY = "acme/web"
VALUE = "-".join(("sk", "test", "4f9c2a7e1b8d6053", "a1b2c3d4e5f60718"))  # noqa: FLY002


class Recorded:
    """An event service that keeps each event as `EventService` stamps it."""

    def __init__(self) -> None:
        self.events: list[Any] = []

    def emit(self, event: Any) -> None:
        self.events.append(stamp(event))

    def publish_many(self, events: list[Any]) -> None:
        self.events.extend(events)

    def named(self, *names: str) -> list[Any]:
        return [e for e in self.events if type(e).__name__ in names]

    def of_work(self, task_id: int) -> list[tuple[Any, ...]]:
        """The events of the work service about the task: the type, the operation, the person, and where a move went."""
        return [
            (type(e).__name__, e.operation, e.user, e.source, e.target)
            for e in self.events
            if type(e).__name__.startswith("Work") and e.task_id == str(task_id)
        ]


@pytest.fixture
def recorded() -> Iterator[Recorded]:
    events = Recorded()
    log = action_log.configure(action_log.ActionLogPolicy(), events.publish_many)
    assert log is not None
    try:
        yield events
    finally:
        action_log.close()


@pytest.fixture
def world(work_store, object_storage, tmp_path, recorded) -> Iterator[World]:
    forges = SourceControlWorld()
    with landing_world(
        work_store,
        object_storage,
        tmp_path,
        forges.source_control,
        InMemoryForge(forges),
        given={ORG_KEY: VALUE},
        logins=True,
        events=recorded,
    ) as world:
        with world.as_ada():
            add_login(world.agent)
        grace = world.people["grace"] = world.h.user("grace")
        workspace = world.h.register(WS)
        world.h.attach("builtin.admin", grace.id, workspace)
        uses_the_features(world.h, grace.id, workspace)
        with world.h.as_(grace):
            add_login(world.agent)
        yield world


def denials(recorded: Recorded) -> list[tuple[str, str, str]]:
    log = action_log.current()
    assert log is not None
    log.flush()
    return [
        (e.action_name, e.resource_name, e.actor_id)
        for e in recorded.named("ActionDenied")
    ]


def test_a_task_from_ready_to_done_has_exactly_its_records(
    world: World, recorded: Recorded
):
    """`ada` moves the task from Ready, its agents take it to QA, and `grace` approves it into Done."""
    project_id = project_on(world, REPOSITORY)
    ada, grace = world.people["ada"].id, world.people["grace"].id
    with world.as_ada():
        task_id = world.work.create_task(
            project_id, NewTask(world.title, stage="ready")
        ).id
    world.move(task_id, "in_progress")
    build = world.working(task_id)
    with world.as_ada():
        branch = world.work.get_changes(task_id).branch
    assert branch
    world.push(REPOSITORY, branch, FIRST, "Check the password")
    world.agent_calls(build, "move", stage="review")
    world.release(build)

    def working(agent: str) -> str:
        def live() -> str | None:
            run = world.run_of(task_id, agent)
            return (
                run.session_id
                if run is not None and run.status in ("running", "needs_you")
                else None
            )

        return world.wait(live, f"{agent} to work")

    review = working("review")
    world.agent_calls(review, "note", body="It is good.")
    world.agent_calls(review, "move", stage="security")
    security = working("security")
    world.agent_calls(security, "approve")
    world.wait(lambda: world.stage(task_id) == "qa", "QA")
    working("qa")
    world.quiet(task_id, "qa")
    world.wait(lambda: world.landing(task_id).pull_request, "the pull request")
    with world.h.as_(world.people["grace"]):
        world.work.move_task(task_id, "done")
    ended(world, task_id, "landed")
    world.host.run_settled()

    seen = recorded.of_work(task_id)
    started = [e for e in recorded.named("WorkRunStarted")]
    runs = {}
    with world.as_ada():
        for run in world.work.get_task(task_id).runs:
            runs[run.id] = run.agent
    assert sorted(runs[e.run_id] for e in started) == [
        "build",
        "qa",
        "review",
        "security",
    ]
    assert [row for row in seen if row[0] != "WorkRunStarted"] == [
        ("WorkTaskCreated", "create_task", ada, None, None),
        ("WorkTaskMoved", "move_task", ada, "ready", "in_progress"),
        ("WorkTaskMoved", "agent_move", ada, "in_progress", "review"),
        ("WorkNoteAdded", "agent_note", ada, None, None),
        ("WorkTaskMoved", "agent_move", ada, "review", "security"),
        ("WorkTaskMoved", "agent_approve", ada, "security", "qa"),
        ("WorkTaskMoved", "move_task", grace, "qa", "done"),
    ]
    assert all((e.operation, e.user) == ("start_run", ada) for e in started)
    assert denials(recorded) == []


def test_a_task_sent_back_by_another_person_starts_a_new_build_and_refuses_nothing(
    world: World, recorded: Recorded
):
    """Only `ada` may prompt her own build: the one that `grace` sends the task back to is a new one, `grace`'s."""
    project_id = project_on(world, REPOSITORY)
    ada, grace = world.people["ada"].id, world.people["grace"].id
    with world.as_ada():
        task_id = world.work.create_task(
            project_id, NewTask(world.title, stage="ready")
        ).id
    world.move(task_id, "in_progress")
    first = world.working(task_id)
    with world.as_ada():
        branch = world.work.get_changes(task_id).branch
    assert branch
    world.push(REPOSITORY, branch, FIRST, "Check the password")
    world.agent_calls(first, "move", stage="review")
    world.release(first)
    world.quiet(task_id, "review")
    with world.h.as_(world.people["grace"]):
        world.work.send_back(task_id, SendBack("Compare the password."))

    def again() -> str | None:
        run = world.run_of(task_id, "build")
        return run.session_id if run is not None and run.session_id != first else None

    second = world.wait(again, "the second build")
    world.host.run_settled()
    builds = [
        (e.operation, e.user, e.session_id)
        for e in recorded.named("WorkRunStarted")
        if e.session_id in (first, second)
    ]
    assert builds == [("start_run", ada, first), ("start_run", grace, second)]
    assert denials(recorded) == []


def test_an_agent_that_goes_on_with_its_session_is_one_more_start(
    world: World, recorded: Recorded
):
    """`ada` sends the task back herself: her build resumes its session."""
    project_id = project_on(world, REPOSITORY)
    ada = world.people["ada"].id
    with world.as_ada():
        task_id = world.work.create_task(
            project_id, NewTask(world.title, stage="ready")
        ).id
    world.move(task_id, "in_progress")
    session = world.working(task_id)
    with world.as_ada():
        branch = world.work.get_changes(task_id).branch
    assert branch
    world.push(REPOSITORY, branch, FIRST, "Check the password")
    world.agent_calls(session, "move", stage="review")
    world.release(session)
    world.quiet(task_id, "review")
    with world.as_ada():
        world.work.send_back(task_id, SendBack("Compare the password."))
    assert world.working(task_id, held=False) == session
    world.host.run_settled()
    assert [
        (e.operation, e.user)
        for e in recorded.named("WorkRunStarted")
        if e.session_id == session
    ] == [("start_run", ada), ("resume_run", ada)]
    assert denials(recorded) == []


def test_a_direct_start_from_ready_records_the_move_and_one_start(
    world: World, recorded: Recorded
):
    project_id = project_on(world, REPOSITORY)
    ada = world.people["ada"].id
    with world.as_ada():
        task_id = world.work.create_task(
            project_id, NewTask(world.title, stage="ready")
        ).id
        run = world.work.start_run(task_id, "build")
    world.working(task_id)
    world.host.run_settled()
    assert recorded.of_work(task_id) == [
        ("WorkTaskCreated", "create_task", ada, None, None),
        ("WorkTaskMoved", "start_move", ada, "ready", "in_progress"),
        ("WorkRunStarted", "start_run", ada, None, None),
    ]
    [started] = recorded.named("WorkRunStarted")
    assert (started.run_id, started.workspace_id) == (run.id, WS)


def test_a_start_that_fails_is_no_start(world: World, recorded: Recorded, monkeypatch):
    project_id = project_on(world, REPOSITORY)
    monkeypatch.setattr(
        world.agent, "start", lambda *a, **k: (_ for _ in ()).throw(ValueError("No."))
    )
    with world.as_ada():
        task_id = world.work.create_task(
            project_id, NewTask(world.title, stage="ready")
        ).id
        world.work.start_run(task_id, "build")
    world.wait(lambda: world.status(task_id) == "failed", "the start to fail")
    world.host.run_settled()
    assert recorded.named("WorkRunStarted") == []


def test_a_create_sent_again_records_one_task(world: World, recorded: Recorded):
    project_id = project_on(world, REPOSITORY)
    with world.as_ada():
        made = {
            world.work.create_task(
                project_id, NewTask("One", stage="ready", idempotency_key="k-1")
            ).id
            for _ in range(2)
        }
    [task_id] = made
    assert [row[0] for row in recorded.of_work(task_id)] == ["WorkTaskCreated"]


def test_a_move_to_done_over_a_gate_records_the_approval_with_the_move(
    world: World, recorded: Recorded
):
    """A task with no repository lands nothing: an administrator approves it, by a move or by an approval."""
    grace = world.people["grace"].id
    with world.h.as_(world.people["grace"]):
        project = world.work.create_project(WS, NewProject("docs"))
        first = world.work.create_task(project.id, NewTask("One", stage="qa")).id
        second = world.work.create_task(project.id, NewTask("Two", stage="qa")).id
        world.work.move_task(first, "done")
        world.work.approve_stage(second)
    for task_id, operation in ((first, "move_task"), (second, "approve_stage")):
        rows = [r for r in recorded.of_work(task_id) if r[0] != "WorkRunStarted"]
        assert rows[1:] == [
            ("WorkTaskMoved", operation, grace, "qa", "done"),
            ("WorkStageApproved", operation, grace, "qa", "done"),
        ]

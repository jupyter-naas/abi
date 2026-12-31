"""A coordinator resumes an ended agent of its person's task and reminds a live reviewer, on real services (the world of
`work_coordinators_test.py`): the work service with a real IAM, the `agent_session` service with the fake ACP agent, on
the SQLite and the PostgreSQL document adapters.

The host follows live sessions alone: a sweep forgets the session of a run that ended. Each resume is tried before and
after one."""

# ruff: noqa: F811 - the fixture of `work_coordinators_test.py`

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.agent_session.AgentSessionPorts import EventKind
from naas_abi_core.services.iam.tests.iam_harness import statement
from naas_abi_core.services.work.board.domain.models import AgentLink
from naas_abi_core.services.work.coordinators.domain.models import ActionRefused
from naas_abi_core.services.work.tests.work_agent_tools_test import (
    _agent_state,
    _coordinator,
    _tool,
)
from naas_abi_core.services.work.tests.work_coordinators_test import (  # noqa: F401 - the fixture
    ORG,
    WS,
    World,
    wait_for,
    world,
)
from naas_abi_core.services.work.WorkPorts import NewProject, NewTask, Run, WorkInvalid

# The coordinators and the tasks' agents echo their briefs: each ends its turn at once.
QUIET_WORK_AGENTS = QUIET_RUNS = True


@pytest.fixture
def project(world: World) -> Any:
    with world.as_("ada"):
        return world.work.create_project(WS, NewProject("web"))


def _run(world: World, task_id: int, agent: str) -> Run | None:
    with as_service_account("engine"):
        runs = world.work.get_task(task_id).runs
    return next((r for r in runs if r.agent == agent), None)


def _idle_agent(world: World, task_id: int, agent: str) -> tuple[Run, str]:
    """The live run of `agent` whose turn ended, and its session."""

    def idle() -> Run | None:
        run = _run(world, task_id, agent)
        if run is None or run.session_id is None or run.status != "running":
            return None
        return run if _agent_state(world, run.session_id) == "idle" else None

    run = wait_for(idle, what=f"the end of {agent}'s turn")
    world.host.run_settled()
    assert run.session_id is not None
    return run, run.session_id


def _started(
    world: World, project: Any, column: str = "in_progress", who: str = "mia"
) -> int:
    """Mia's task, which `who` moves into `column`: its agent starts for them."""
    with world.as_("mia"):
        task = world.work.create_task(
            project.id, NewTask("Fix the login", stage="ready")
        )
    with world.as_(who):
        world.work.move_task(task.id, column)
    return task.id


def _stopped(world: World, task_id: int, run: Run, session_id: str, who="mia") -> None:
    """Its person stops the run."""
    with world.as_(who):
        world.work.stop_run(task_id, run.id)


def _idled_out(world: World, task_id: int, run: Run, session_id: str) -> None:
    """The agent session service stops the idle agent; the coordinators, switched on later, keep the usual limit."""
    runner = world.agent.runner
    usual = runner.settings
    runner.settings = dataclasses.replace(usual, idle_stop_seconds=0)
    runner._call(runner._stop_idle())
    wait_for(lambda: _agent_state(world, session_id) == "stopped", what="the idle stop")
    runner.settings = usual


ENDS = {"stopped": _stopped, "exited": _idled_out}


def _ended(
    world: World, project: Any, how: str = "stopped", who: str = "mia"
) -> tuple[int, Run, str]:
    """A task whose build ended: its person stopped it (`stopped`), or it stopped when idle (`exited`)."""
    task_id = _started(world, project, who=who)
    run, session_id = _idle_agent(world, task_id, "build")
    if how == "stopped":
        _stopped(world, task_id, run, session_id, who)
    else:
        _idled_out(world, task_id, run, session_id)
    wait_for(
        lambda: (r := _run(world, task_id, "build")) and r.status == how,
        what=f"the run to be {how}",
    )
    world.host.run_settled()
    return task_id, run, session_id


def _sweep(world: World, session_id: str) -> None:
    """The host's follow-up of the workspace, as a sweep runs it: it forgets the ended session."""

    async def sweep() -> None:
        await world.host._follow_up(WS, await world.host.workspace(WS))

    world.on_loop(sweep)
    world.host.run_settled()
    assert session_id not in world.host._following


def _runs_again(world: World, task_id: int, run: Run, session_id: str) -> None:
    """The same run, live in the same session, which the host follows."""
    again, session = _idle_agent(world, task_id, "build")
    assert (again.id, session) == (run.id, session_id)
    assert world.host._following[session_id] == (WS, task_id)
    with as_service_account("engine"):
        assert [r.id for r in world.work.get_task(task_id).runs] == [run.id]


def _prompts(world: World, session_id: str) -> list[str]:
    return [
        str(e.data)
        for e in world.agent.store.read_events(session_id, limit=1000)
        if e.kind is EventKind.USER_MESSAGE
    ]


def _audited(world: World, operation: str) -> list[tuple[str, str, str]]:
    return [
        (e.user, e.task_id, e.run_id)
        for e in world.audit
        if getattr(e, "operation", None) == operation
    ]


@pytest.mark.parametrize("swept", [False, True], ids=["before", "after-a-sweep"])
@pytest.mark.parametrize("how", ["stopped", "exited"])
def test_a_coordinator_resumes_an_ended_agent(world, project, how, swept):
    task_id, run, session_id = _ended(world, project, how)
    if swept:
        _sweep(world, session_id)
    _, _, coordinator = _coordinator(world, project=project)

    done = _tool(world, "mia", coordinator, "coordinator_resume", task=task_id)

    assert done["done"] == f"Resumed #{task_id}'s Build."
    _runs_again(world, task_id, run, session_id)
    world.host.run_settled()
    assert _audited(world, "coordinator_resume_run") == [
        (world.people["mia"].id, str(task_id), run.id)
    ]
    # Named after the coordinator that asked, by its key.
    [event] = [e for e in world.audit if e.operation == "coordinator_resume_run"]
    assert (type(event).__name__, event.coordinator) == (
        "WorkRunStarted",
        f"project:{project.id}",
    )


@pytest.mark.parametrize("named", ["build", "Build", "session"])
def test_a_coordinator_names_the_agent_to_resume(world, project, named):
    """By its id, its label, or its agent session."""
    task_id, run, session_id = _ended(world, project)
    _sweep(world, session_id)
    _, _, coordinator = _coordinator(world, project=project)

    _tool(
        world,
        "mia",
        coordinator,
        "coordinator_resume",
        task=task_id,
        agent=session_id if named == "session" else named,
    )

    _runs_again(world, task_id, run, session_id)


# What is refused, and why


def _refused(
    world: World, coordinator: str, op: str, task_id: int, match: str, **args: Any
) -> None:
    with pytest.raises(WorkInvalid, match=match):
        _tool(world, "mia", coordinator, f"coordinator_{op}", task=task_id, **args)
    world.host.run_settled()
    assert _audited(world, f"coordinator_{op}") == []
    assert _audited(world, f"coordinator_{op}_run") == []


def _still_ended(world: World, task_id: int, run: Run, session_id: str) -> None:
    now = _run(world, task_id, "build")
    assert now is not None and (now.id, now.status) == (run.id, "stopped")
    assert _agent_state(world, session_id) == "stopped"


def test_a_coordinator_resumes_no_agent_its_person_may_not_start(world, project):
    """Mia may not start a run (a Deny): her coordinator, acting for her, may not resume one."""
    task_id, run, session_id = _ended(world, project)
    _sweep(world, session_id)
    _, _, coordinator = _coordinator(world, project=project)
    world.h.grant(world.people["mia"].id, statement("Deny", ["work:StartRun"], ["*"]))

    _refused(world, coordinator, "resume", task_id, "work:StartRun")
    _still_ended(world, task_id, run, session_id)


def test_a_coordinator_resumes_no_agent_of_another_person(world, project):
    """Max started the agent of Mia's task: the session is his, and her coordinator doesn't resume it."""
    task_id, run, session_id = _ended(world, project, who="max")
    _, _, coordinator = _coordinator(world, project=project)

    for named in ({}, {"agent": "build"}, {"agent": session_id}):
        _refused(
            world,
            coordinator,
            "resume",
            task_id,
            "no ended session of your person's to resume",
            **named,
        )
    _still_ended(world, task_id, run, session_id)


@pytest.mark.parametrize("op", ["resume", "remind"])
def test_a_run_of_another_task_is_refused(world, project, op):
    """The right is checked on the task named: a run of another task is no run of it."""
    task_id, run, session_id = _ended(world, project)
    with world.as_("mia"):
        other = world.work.create_task(project.id, NewTask("Another", stage="ready"))
    _coordinator(world, project=project)

    async def act() -> None:
        agents = (await world.host.organisation(ORG)).ops._tasks
        await getattr(agents, op)(other.id, run.id)

    with pytest.raises(ActionRefused, match=f"#{other.id} has no run {run.id}"):
        world.on_loop(act, "mia")
    assert _audited(world, f"coordinator_{op}") == []
    assert _audited(world, f"coordinator_{op}_run") == []
    _still_ended(world, task_id, run, session_id)


def test_a_coordinator_resumes_nothing_on_a_held_task(world, project):
    """The reviewer sent the task back as often as its workflow allows: the task is held, and only Mia lifts that."""
    with as_service_account("engine"):
        standard = next(w for w in world.work.list_workflows(WS) if w.default)
        once = {**standard.definition, "send_back_limit": 1}
        world.work.update_workflow(WS, standard.id, once, standard.version)
    task_id = _started(world, project)
    run, session_id = _idle_agent(world, task_id, "build")

    def moves(agent: str, stage: str, note: str | None = None) -> Any:
        async def move() -> Any:
            board = (await world.host.workspace(WS)).board
            if note is not None:
                await board.agent_note(AgentLink(agent), note)
            return await board.agent_move(AgentLink(agent), stage)

        world.on_loop(move, "mia")
        world.host.run_settled()

    moves(session_id, "review")
    _, reviewer = _idle_agent(world, task_id, "review")
    moves(reviewer, "in_progress", "It needs a test.")
    wait_for(
        lambda: _agent_state(world, session_id) == "stopped", what="the build's stop"
    )

    async def held() -> str | None:
        board = (await world.host.workspace(WS)).board
        return await board.held(await board.task(task_id))

    why = world.on_loop(held)
    assert why is not None and "Sent back" in why
    _, _, coordinator = _coordinator(world, project=project)

    _refused(world, coordinator, "resume", task_id, "held, a hold only your person")
    assert world.on_loop(held) == why
    _still_ended(world, task_id, run, session_id)


# A reminder


@pytest.mark.parametrize("named", [None, "review", "session"])
def test_a_coordinator_reminds_a_reviewer_whose_turn_ended(world, project, named):
    task_id = _started(world, project, "review")
    run, session_id = _idle_agent(world, task_id, "review")
    before = _prompts(world, session_id)
    _, _, coordinator = _coordinator(world, project=project)
    args = {"agent": session_id if named == "session" else named} if named else {}

    done = _tool(world, "mia", coordinator, "coordinator_remind", task=task_id, **args)

    assert done["done"] == f"Reminded #{task_id}'s Review."
    [reminder] = wait_for(
        lambda: _prompts(world, session_id)[len(before) :], what="the reminder"
    )
    assert f"#{task_id} is still in Review" in reminder
    assert _audited(world, "coordinator_remind") == [
        (world.people["mia"].id, str(task_id), run.id)
    ]


def test_a_reminder_is_refused_with_the_reason_of_the_runs(world, project):
    """The build doesn't review: the refusal is the run service's own."""
    task_id = _started(world, project)
    _, session_id = _idle_agent(world, task_id, "build")
    before = _prompts(world, session_id)
    _, _, coordinator = _coordinator(world, project=project)

    _refused(world, coordinator, "remind", task_id, "doesn't review")
    assert _prompts(world, session_id) == before


def test_a_coordinator_reminds_no_agent_its_person_may_not_start(world, project):
    task_id = _started(world, project, "review")
    _, session_id = _idle_agent(world, task_id, "review")
    before = _prompts(world, session_id)
    _, _, coordinator = _coordinator(world, project=project)
    world.h.grant(world.people["mia"].id, statement("Deny", ["work:StartRun"], ["*"]))

    _refused(world, coordinator, "remind", task_id, "work:StartRun")
    assert _prompts(world, session_id) == before

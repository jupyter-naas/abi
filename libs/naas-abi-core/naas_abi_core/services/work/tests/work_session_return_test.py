"""A run's agent session that stopped at the idle limit, and that its person answers later: it goes on with its run, its
task and its tools, in the same session. In process and with the agent sessions over a local `nats-server`, on the world
of `work_runs_test.py` (the fake agent, a clock the test moves, and a bus that can lose messages)."""

# ruff: noqa: F811 - the fixtures of `work_runs_test.py`

from __future__ import annotations

import copy
import dataclasses
from collections.abc import Callable
from typing import Any

import pytest

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    AgentValue,
    EventKind,
    SessionState,
)
from naas_abi_core.services.agent_session.ProfileService import ProfileCatalog
from naas_abi_core.services.agent_session.tests.nats_support import (
    Served as ServedSessions,
)
from naas_abi_core.services.agent_session.tests.support import (
    FAKE,
    Sandboxes,
    build,
    program_of,
    spec_of,
)
from naas_abi_core.services.iam.tests.authorization_contract import nats_server
from naas_abi_core.services.iam.tests.iam_harness import statement
from naas_abi_core.services.work.runs.domain.models import SessionUnavailable
from naas_abi_core.services.work.tests import work_runs_test
from naas_abi_core.services.work.tests.landing_world import FEATURES
from naas_abi_core.services.work.tests.work_runs_test import (  # noqa: F401 - the fixtures
    WS,
    World,
    _started_task,
    _sweep,
    project,
    sid,
    wait_for,
    world,
)
from naas_abi_core.services.work.WorkPorts import (
    WorkError,
    WorkNotFound,
    WorkUnavailable,
)
from naas_abi_core.services.work.WorkService import NO_LINKED_TASK

TASK_TOOLS = {"claudeCode": {"options": {"allowedTools": ["mcp__abi__task_show"]}}}


@pytest.fixture
def program(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """With a parameter: the world's fake agent reports its model and its effort as that program does, and the program
    allows a tool of its task."""
    name = getattr(request, "param", None)
    if name is None:
        return
    fake = dataclasses.replace(FAKE, env={"FAKE_ACP_AS": name})
    catalog = ProfileCatalog(
        programs=[program_of(fake, task_tools_meta=TASK_TOOLS)],
        builtins=[(fake.id, spec_of(fake))],
    )
    monkeypatch.setattr(
        work_runs_test,
        "build",
        lambda path, **options: build(path, **{**options, "profiles": catalog}),
    )


@pytest.fixture(autouse=True)
def feature(program: None, world: World) -> None:
    """Mia may use Work in the workspace, as its tools ask."""
    world.h.iam._register_catalog(FEATURES)
    world.h.grant(
        world.people["mia"].id,
        statement("Allow", ["nexus:UseFeature"], ["${scope}/nexus:feature/work"]),
        scope=world.h.register(WS),
    )


def _tool(world: World, session_id: str, op: str, who: str = "mia", **args: Any) -> Any:
    """A Work tool of the session's agent, as ABI's MCP route calls it."""
    container = world.agent.store.get_session(session_id).container
    assert container
    with world.as_(who):
        return world.work.agent_task(session_id, container, op, args)


def _stops_idle(world: World, session_id: str) -> None:
    world.release(session_id)
    wait_for(lambda: world.state(session_id) == "idle", what="the turn's end")
    world.clock.advance(61)
    world.agent.runner.check_idle()
    wait_for(lambda: world.state(session_id) == "stopped", what="the idle stop")


def _away(
    world: World, project: Any, started: Callable[[], None] = lambda: None
) -> tuple[int, str]:
    """A task whose build ended its turn on a question, and stopped at the idle limit: its run exited, unlinked.
    `started`: what happens once it works."""
    task_id, run = _started_task(world, project)
    started()
    _stops_idle(world, sid(run))
    wait_for(lambda: world.run_of(task_id).status == "exited", what="the run's end")
    world.work.host.run_settled()
    assert _linked(world, task_id) == ()
    return task_id, sid(run)


def _linked(world: World, task_id: int) -> tuple[str, ...]:
    async def read() -> tuple[str, ...]:
        card = await world.work.host.task(task_id)
        assert card is not None
        return tuple(agent.session_id for agent in card.agents)

    found: tuple[str, ...] = world.work.host.run(read)
    return found


def _answers(world: World, session_id: str, text: str = "Yes, do it.") -> None:
    with world.as_("mia"):
        world.agent.prompt(session_id, text)


def _goes_on(world: World, task_id: int, session_id: str) -> None:
    run = world.run_of(task_id)
    assert (run.status, run.session_id, run.ended_at) == ("running", session_id, None)
    assert _linked(world, task_id) == (session_id,)
    with as_service_account("engine"):
        assert len(world.work.get_task(task_id).runs) == 1  # the same run


@pytest.mark.parametrize("swept", [False, True])
def test_an_agent_answered_after_its_idle_stop_goes_on_with_its_task(
    world: World,
    project,
    swept,
):
    """Also when a sweep read the runs meanwhile: the host then follows the ended session no longer."""
    task_id, session_id = _away(world, project)
    if swept:
        _sweep(world)
        assert session_id not in world.work.host._following

    _answers(world, session_id)

    wait_for(lambda: world.run_of(task_id).status == "running", what="the run's return")
    world.work.host.run_settled()
    _goes_on(world, task_id, session_id)
    assert session_id in world.work.host._following
    assert _tool(world, session_id, "show")["id"] == task_id
    _tool(world, session_id, "note", body="Going on.")
    assert _tool(world, session_id, "move", stage="review")["moved"] is True

    # Followed again: its move ended its run as any other's.
    wait_for(lambda: world.run_of(task_id).status == "stopped", what="the stop")


def _chosen_effort(world: World, effort: str) -> None:
    """The build agent's recipe asks for `effort`."""
    with as_service_account("engine"):
        workflow = next(w for w in world.work.list_workflows(WS) if w.default)
        definition = copy.deepcopy(dict(workflow.definition))
        for column in definition["columns"]:
            for agent in column.get("agents", []):
                if agent["id"] == "build":
                    agent["recipe"]["effort"] = effort
        world.work.update_workflow(WS, workflow.id, definition, workflow.version)


@pytest.mark.parametrize("program", ["claude-code"], indirect=True)
def test_an_agent_answered_after_its_idle_stop_keeps_its_effort_and_its_tools(
    world: World,
    project,
):
    """Its recipe's effort is set again in the agent that comes back, and its program still allows the task's tools."""
    _chosen_effort(world, "max")
    task_id, session_id = _away(world, project)
    stopped = world.agent.store.get_session(session_id)
    assert stopped.agent_settings is not None and stopped.profile is not None
    assert stopped.agent_settings.effort == AgentValue("max", used="max", option="max")
    assert stopped.profile.task_meta == TASK_TOOLS
    # Changed meanwhile: the run that comes back keeps what it started with.
    _chosen_effort(world, "low")

    _answers(world, session_id, "meta")

    wait_for(lambda: world.run_of(task_id).status == "running", what="the run's return")
    wait_for(lambda: len(world.turn_ends(session_id)) == 2, what="the answer")
    world.work.host.run_settled()
    _goes_on(world, task_id, session_id)
    back = world.agent.store.get_session(session_id)
    assert back.agent_settings is not None
    # The new agent worked with it: with no effort asked for, it works with `high`.
    assert back.agent_settings.effort == AgentValue("max", used="max", option="max")
    said = "".join(
        str(e.data.get("text"))
        for e in world.agent.store.read_events(session_id, limit=1000)
        if e.kind is EventKind.TEXT
    )
    assert "mcp__abi__task_show" in said and "abi-effort" in said


@pytest.mark.parametrize("lost", ["replaced", "kept"])
def test_an_agent_answered_after_its_conversation_was_lost_leaves_its_run_ended(
    world: World, project, tmp_path, lost
):
    """Its run has no agent, as before the answer, and nothing starts one by itself or closes the old session: its
    person reads the loss there, and starts an agent on the task."""
    sandboxes = Sandboxes()
    world.agent.sandboxes = world.agent.runner.sandboxes = sandboxes
    task_id, session_id = _away(world, project)
    ended = world.run_of(task_id)
    record = world.agent.store.get_session(session_id)
    if lost == "replaced":
        sandboxes.lose(record, "2026-12-28T11:00:00+00:00")
    folder = tmp_path / "agents" / record.owner / session_id / "sessions"
    (folder / f"{record.acp_session_id}.jsonl").unlink()

    def losses() -> list[Any]:
        return [
            (e.data["code"], e.data["sandbox"])
            for e in world.agent.store.read_events(session_id, limit=1000)
            if e.kind is EventKind.ERROR
        ]

    def lost_times(times: int) -> Callable[[], bool]:
        return lambda: len(losses()) == times

    for answers in (1, 2):  # a second answer changes nothing more
        _answers(world, session_id)
        wait_for(lost_times(answers), what="the loss")
        wait_for(lambda: world.state(session_id) == "stopped", what="its end")
        world.work.host.run_settled()
        _sweep(world)
        wait_for(lambda: world.run_of(task_id).status == "exited", what="the run's end")
        world.work.host.run_settled()

        assert losses() == [("conversation_lost", lost)] * answers
        run = world.run_of(task_id)
        assert (run.id, run.session_id) == (ended.id, session_id)
        assert _linked(world, task_id) == ()
    assert world.agent.store.get_session(session_id).state is SessionState.STOPPED
    assert sandboxes.deleted == []

    with world.as_("mia"):
        world.work.start_run(task_id, "build")
    new = wait_for(
        lambda: next(
            (
                r
                for r in [world.run_of(task_id)]
                if r.session_id not in (None, session_id) and r.status == "running"
            ),
            None,
        ),
        what="the new agent",
    )
    world.work.host.run_settled()
    assert _linked(world, task_id) == (new.session_id,)


def test_a_request_after_the_return_reaches_the_run(
    world: World,
    project,
):
    task_id, session_id = _away(world, project)
    _sweep(world)

    _answers(world, session_id, "permission")

    wait_for(lambda: world.run_of(task_id).status == "needs_you", what="the request")
    assert _linked(world, task_id) == (session_id,)


def test_an_agent_that_stops_again_comes_back_again(world: World, project):
    task_id, session_id = _away(world, project)
    for _ in range(2):
        _answers(world, session_id)
        wait_for(lambda: world.run_of(task_id).status == "running", what="the return")
        _stops_idle(world, session_id)
        wait_for(lambda: world.run_of(task_id).status == "exited", what="the end")
        world.work.host.run_settled()
        assert _linked(world, task_id) == ()
    _answers(world, session_id)
    wait_for(lambda: world.run_of(task_id).status == "running", what="the return")


@pytest.mark.parametrize("swept", [False, True])
def test_the_first_tool_call_brings_the_task_back_when_every_report_was_lost(
    world: World,
    project,
    swept,
):
    task_id, session_id = _away(world, project)
    if not swept:
        # As after a restart of the host: no sweep read yet which sessions may come back.
        _runs_of(world).away.clear()
    world.bus.drop_from_now()
    _answers(world, session_id)
    wait_for(lambda: world.state(session_id) == "idle", what="the agent up again")
    world.work.host.run_settled()
    assert world.run_of(task_id).status == "exited"

    assert _tool(world, session_id, "show")["id"] == task_id

    world.work.host.run_settled()
    _goes_on(world, task_id, session_id)
    assert session_id in world.work.host._following


def _runs_of(world: World) -> Any:
    async def runs() -> Any:
        return (await world.work.host.workspace(WS)).runs

    return world.work.host.run(runs)


def _refused(world: World, session_id: str, who: str = "mia") -> str:
    with pytest.raises(WorkNotFound) as refused:
        _tool(world, session_id, "show", who)
    return str(refused.value)


def test_an_agent_whose_task_left_its_column_is_told_so_and_gets_nothing_back(
    world: World,
    project,
):
    task_id, session_id = _away(world, project)
    with world.as_("mia"):
        world.work.move_task(task_id, "ready")
    _answers(world, session_id)
    wait_for(lambda: world.state(session_id) == "idle", what="the agent up again")
    world.work.host.run_settled()

    said = _refused(world, session_id)

    assert said.startswith(f"#{task_id} left In progress while you were stopped")
    assert "it is in Ready now" in said and "start an agent on the task" in said
    assert world.run_of(task_id).status == "exited" and _linked(world, task_id) == ()
    # Its person lost the right to read the task: no word about it.
    world.h.grant(world.people["mia"].id, statement("Deny", ["work:GetTask"], ["*"]))
    assert _refused(world, session_id) == NO_LINKED_TASK


def test_an_agent_whose_place_was_taken_is_told_so(world: World, project):
    """Its person started another agent on the task instead: one agent works in its place, never two."""
    task_id, session_id = _away(world, project)
    with world.as_("mia"):
        world.work.start_run(task_id, "build")
    other = wait_for(
        lambda: next(
            (
                r
                for r in [world.run_of(task_id)]
                if r.session_id not in (None, session_id) and r.status == "running"
            ),
            None,
        ),
        what="the other agent",
    )
    _answers(world, session_id)
    wait_for(lambda: world.state(session_id) == "idle", what="the agent up again")
    world.work.host.run_settled()

    assert f"Another agent took your place on #{task_id}" in _refused(world, session_id)
    assert _linked(world, task_id) == (other.session_id,)
    # Also once that one stopped idle too: the last one goes on, not the first.
    _stops_idle(world, sid(other))
    wait_for(lambda: world.run_of(task_id).status == "exited", what="its end")
    world.work.host.run_settled()
    assert "Another agent took your place" in _refused(world, session_id)


def test_an_agent_that_was_stopped_is_told_so(world: World, project):
    """A stop on purpose is no idle stop: a prompt does not undo it."""
    task_id, run = _started_task(world, project)
    with world.as_("mia"):
        world.work.stop_run(task_id, run.id)
    wait_for(lambda: world.run_of(task_id).status == "stopped", what="the stop")
    wait_for(lambda: world.state(sid(run)) == "stopped", what="its agent's stop")
    _answers(world, sid(run))
    world.work.host.run_settled()

    assert _refused(world, sid(run)).startswith(f"Your run on #{task_id} was stopped")
    assert world.run_of(task_id).status == "stopped"


def test_a_task_that_left_its_column_and_came_back_is_a_new_stay(
    world: World,
    project,
):
    """A held task starts no agent as it comes back: the first agent worked in the stay before."""
    _, session_id = _away(world, project)
    runs = _runs_of(world)

    async def why() -> tuple[int, str] | None:
        found: tuple[int, str] | None = await runs.why_no_task(project.id, session_id)
        return found

    read = runs._tasks.task

    async def came_back(asked: int) -> Any:
        return dataclasses.replace(await read(asked), stage_since=world.clock.now())

    runs._tasks.task = came_back
    try:
        lost = world.work.host.run(why)
    finally:
        del runs._tasks.task
    assert lost is not None and "and came back while you were stopped" in lost[1]


def test_a_builder_whose_task_got_a_subtask_gets_nothing_back(world: World, project):
    """As a new start of it is refused: the subtask builds first, and the old agent moves nothing on."""
    task_id, session_id = _away(world, project)

    async def add() -> Any:
        board = (await world.work.host.workspace(WS)).board
        return await board.add_subtask(task_id, "A part")

    with world.as_("mia"):
        world.work.host.run(add)
        with pytest.raises(WorkError, match="is split into subtasks"):
            world.work.start_run(task_id, "build")
    _answers(world, session_id)
    wait_for(lambda: world.state(session_id) == "idle", what="the agent up again")
    world.work.host.run_settled()

    for op, args in (("note", {"body": "x"}), ("move", {"stage": "review"})):
        with pytest.raises(WorkNotFound, match="can't go on with .* split into"):
            _tool(world, session_id, op, **args)
    assert world.run_of(task_id).status == "exited" and _linked(world, task_id) == ()
    with world.as_("mia"):
        assert world.work.get_task(task_id).task.stage == "in_progress"


def test_a_link_that_fails_once_does_not_keep_the_task_from_its_agent(
    world: World, project
):
    task_id, session_id = _away(world, project)
    tasks = _runs_of(world)._tasks
    link = tasks.link_agent
    failed: list[int] = []

    async def once(*args: Any) -> Any:
        if not failed:
            failed.append(1)
            raise ConnectionError("the store did not answer")
        return await link(*args)

    tasks.link_agent = once
    try:
        # The bus loses every report, so only the agent's calls bring its task back.
        world.bus.drop_from_now()
        _answers(world, session_id)
        wait_for(lambda: world.state(session_id) == "idle", what="the agent up again")
        world.work.host.run_settled()
        with pytest.raises(Exception, match="did not answer"):
            _tool(world, session_id, "show")
        world.work.host.run_settled()
        assert world.run_of(task_id).status == "exited"

        assert _tool(world, session_id, "show")["id"] == task_id
    finally:
        del tasks.link_agent
    world.work.host.run_settled()
    _goes_on(world, task_id, session_id)


def test_a_session_state_that_can_t_be_read_decides_nothing(
    world: World,
    project,
    monkeypatch,
):
    task_id, session_id = _away(world, project)
    world.bus.drop_from_now()
    _answers(world, session_id)
    wait_for(lambda: world.state(session_id) == "idle", what="the agent up again")

    async def down(_session_id: str) -> Any:
        raise SessionUnavailable("The agent sessions do not answer.")

    with monkeypatch.context() as broken:
        broken.setattr(world.runs, "state", down)
        with pytest.raises(WorkUnavailable):
            _tool(world, session_id, "show")
    assert _tool(world, session_id, "show")["id"] == task_id


@pytest.fixture
def nats_url():
    with nats_server() as url:
        yield url


@pytest.mark.parametrize("reported", [True, False])
def test_over_nats_an_agent_answered_after_its_idle_stop_goes_on_with_its_task(
    world: World,
    project,
    nats_url,
    monkeypatch,
    reported,
):
    """The work service reads the agent sessions with the NATS client (the idle stop, the return), and the person
    answers over NATS."""
    served = ServedSessions(world.agent, nats_url)
    try:
        client = served.client("engine")
        task_id, session_id = _away(
            world, project, lambda: monkeypatch.setattr(world.runs, "_sessions", client)
        )
        _sweep(world)
        if not reported:
            world.bus.drop_from_now()

        with world.as_("mia"):
            served.client("api").prompt(session_id, "Yes, do it.")
        wait_for(lambda: world.state(session_id) == "idle", what="the agent up again")
        if reported:
            wait_for(
                lambda: world.run_of(task_id).status == "running", what="the return"
            )

        assert _tool(world, session_id, "show")["id"] == task_id
        _tool(world, session_id, "note", body="Going on.")
        world.work.host.run_settled()
        _goes_on(world, task_id, session_id)
    finally:
        served.stop()

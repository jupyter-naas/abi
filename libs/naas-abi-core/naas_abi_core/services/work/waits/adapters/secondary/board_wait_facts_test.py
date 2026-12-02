import dataclasses
from collections.abc import Iterable
from datetime import datetime

import pytest

from naas_abi_core.services.work.board.adapters.secondary.in_memory_archive_rules import (
    InMemoryArchiveRules,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_board_settings import (
    InMemoryBoardSettings,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_task_note_repository import (
    InMemoryTaskNoteRepository,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_task_repository import (
    InMemoryTaskRepository,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_workflow_source import (
    InMemoryWorkflowSource,
)
from naas_abi_core.services.work.board.adapters.secondary.workflow_view import seeded
from naas_abi_core.services.work.board.domain.board import TaskBoard
from naas_abi_core.services.work.board.domain.models import AgentLink
from naas_abi_core.services.work.projects.domain.models import Project
from naas_abi_core.services.work.runs.domain.models import (
    LandingStatus,
    Role,
    Run,
    RunStatus,
    SessionState,
    TaskLanding,
)
from naas_abi_core.services.work.runs.domain.providers import AgentPreset
from naas_abi_core.services.work.waits.adapters.contracts.wait_facts_contract import (
    MIN,
    T0,
    Placed,
    WaitFactsContract,
)
from naas_abi_core.services.work.waits.adapters.secondary.board_wait_facts import (
    BoardWaitFacts,
    agent_fact,
    board_workflow_fact,
)
from naas_abi_core.services.work.waits.domain.models import AgentFact
from naas_abi_core.services.work.workflows.domain.standard import (
    DEFAULT_RECIPES,
    standard,
    standard_subtasks,
)

pytestmark = pytest.mark.anyio

WEB = Project(1, "w7", "web")


class Projects:
    async def ids(self):
        return [WEB.id]

    async def exists(self, project_id):
        return project_id == WEB.id

    async def is_git(self, project_id):
        return True


def run(
    run_id: str,
    task_id: int,
    status: RunStatus,
    started: datetime,
    ended: datetime | None = None,
    session: str | None = None,
) -> Run:
    return Run(
        run_id,
        task_id,
        WEB.id,
        Role.BUILDS,
        AgentPreset("claude"),
        status,
        started,
        "in_progress",
        "build",
        session_id=session,
        ended_at=ended,
    )


LIVE = (
    agent_fact("session-1", SessionState.WAITING, T0 + 4 * MIN, WEB.id),
    agent_fact("session-9", SessionState.RUNNING, T0, master=True),
)


async def arrange(
    graphs: bool = True, agents: Iterable[AgentFact | None] = LIVE
) -> Placed:
    board = TaskBoard(
        InMemoryTaskRepository(),
        InMemoryTaskNoteRepository(),
        Projects(),
        InMemoryArchiveRules(),
        InMemoryBoardSettings(),
        InMemoryWorkflowSource(list(seeded())),
    )
    task = await board.create(
        WEB.id, "Fix login", stage="in_progress", agent=AgentLink("session-2")
    )
    old = await board.create(WEB.id, "Old", stage="done")
    await board.archive(old.id)
    sessions = {
        task.id: [
            run("b", task.id, RunStatus.RUNNING, T0 + 2 * MIN, session="session-1"),
            run("a", task.id, RunStatus.STOPPED, T0, T0 + MIN),
        ],
        old.id: [run("c", old.id, RunStatus.STOPPED, T0, T0 + MIN)],
    }
    landings = [
        TaskLanding(
            task.id,
            WEB.id,
            LandingStatus.FAILED,
            "work/1-fix-login",
            T0 + 2 * MIN,
            error="conflict",
            ended_at=T0 + 3 * MIN,
        ),
        TaskLanding(
            old.id, WEB.id, LandingStatus.LANDED, "work/2-old", T0, ended_at=T0
        ),
    ]
    live = [agent for agent in agents if agent is not None]

    async def all_sessions():
        return sessions

    async def all_landings():
        return landings

    async def workflows():
        return (
            [
                standard(1, 2, DEFAULT_RECIPES, 5),
                standard_subtasks(2, DEFAULT_RECIPES, 5),
            ]
            if graphs
            else []
        )

    async def projects():
        return [WEB]

    async def live_agents():
        return live

    facts = BoardWaitFacts(
        board, all_sessions, all_landings, workflows, projects, live_agents
    )
    return Placed(facts, WEB.workspace, WEB.id, task.id, old.id)


class TestBoardWaitFacts(WaitFactsContract):
    @pytest.fixture
    def arranged(self):
        return arrange


async def test_a_workflow_the_workflows_domain_no_longer_has_is_read_from_the_boards_view():
    placed = await arrange(graphs=False)
    [task] = (await placed.facts.facts()).tasks

    assert task.workflow == board_workflow_fact(seeded()[0])
    assert task.workflow.starts_on_entry(
        "in_progress"
    ) and not task.workflow.starts_on_entry("done")


def test_an_agent_session_is_read_as_the_rules_read_it_and_one_that_ended_is_no_live_agent():
    states = {state: agent_fact("session-1", state, T0) for state in SessionState}

    assert {
        state: fact.status for state, fact in states.items() if fact is not None
    } == {
        SessionState.STARTING: "unknown",
        SessionState.READY: "idle",
        SessionState.RUNNING: "working",
        SessionState.WAITING: "blocked",
        SessionState.IDLE: "idle",
        SessionState.RESUMING: "unknown",
    }
    assert states[SessionState.CLOSED] is None and states[SessionState.FAILED] is None


async def test_what_an_agent_runs_in_the_background_is_read_from_its_session():
    placed = await arrange(
        agents=[agent_fact("session-1", SessionState.IDLE, T0, background="1 shell")]
    )

    [fact] = (await placed.facts.facts()).agents
    assert (fact.status, fact.background) == ("idle", "1 shell")


async def test_a_live_coordinator_s_session_carries_its_place_and_is_marked():
    """Its own wait is its coordinator's place's, not the project it was started for."""
    placed = await arrange(
        agents=[
            agent_fact(
                "session-1",
                SessionState.WAITING,
                T0,
                WEB.id,
                coordinator_of=("organisation", "o1"),
            ),
            agent_fact("session-3", SessionState.IDLE, T0, coordinator=True),
            agent_fact("session-9", SessionState.RUNNING, T0),
        ]
    )

    agents = {agent.session_id: agent for agent in (await placed.facts.facts()).agents}
    assert {
        key: (agent.coordinator, agent.coordinator_of) for key, agent in agents.items()
    } == {
        "session-1": (True, ("organisation", "o1")),
        "session-3": (True, None),
        "session-9": (False, None),
    }


async def test_a_task_the_board_has_no_stage_time_for_is_placed_at_its_last_update():
    placed = await arrange()
    adapter = placed.facts
    assert isinstance(adapter, BoardWaitFacts)
    board = adapter._board

    class NoStageTime:
        """The board, with its tasks as rows from before stage times were kept."""

        def __getattr__(self, name):
            return getattr(board, name)

        async def tasks(self):
            return [
                dataclasses.replace(task, stage_since=None, updated_at=T0 - MIN)
                for task in await board.tasks()
            ]

    async def no_agents():
        return []

    facts = BoardWaitFacts(
        NoStageTime(),  # type: ignore[arg-type]
        adapter._sessions,
        adapter._landings,
        adapter._workflows,
        adapter._projects,
        no_agents,
    )
    [task] = (await facts.facts()).tasks
    assert task.stage_since == T0 - MIN


async def test_each_task_carries_what_its_links_to_other_tasks_hold_back():
    placed = await arrange()
    adapter = placed.facts
    assert isinstance(adapter, BoardWaitFacts)
    asked = []

    async def after_holds(tasks):
        asked.append([task.id for task in tasks])
        return {placed.task: "starts"}

    facts = BoardWaitFacts(
        adapter._board,
        adapter._sessions,
        adapter._landings,
        adapter._workflows,
        adapter._projects,
        adapter._agents,
        after_holds=after_holds,
    )

    [task] = (await facts.facts()).tasks
    assert (task.id, task.after_hold, asked) == (placed.task, "starts", [[placed.task]])
    assert [t.after_hold for t in (await adapter.facts()).tasks] == [
        None
    ]  # without links, nothing holds

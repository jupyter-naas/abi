"""The facts the wait rules read, from the work service's own domains: the board's tasks with their holds, ballots and
workflows, every run, the latest landings, the projects, and the live agent sessions with the Masters' and the
coordinators' marked."""

from collections.abc import Awaitable, Callable, Iterable, Mapping
from datetime import datetime

from naas_abi_core.services.work.board.domain.board import TaskBoard
from naas_abi_core.services.work.board.domain.models import Ballot, Task
from naas_abi_core.services.work.board.domain.models import Workflow as BoardWorkflow
from naas_abi_core.services.work.projects.domain.models import Project
from naas_abi_core.services.work.runs.domain.models import (
    Run,
    SessionState,
    TaskLanding,
)
from naas_abi_core.services.work.waits.domain.models import (
    AgentFact,
    BallotFact,
    ColumnFact,
    Facts,
    LandingFact,
    ProjectFact,
    RunFact,
    TaskFact,
    WorkflowFact,
)
from naas_abi_core.services.work.workflows.domain.models import Start
from naas_abi_core.services.work.workflows.domain.models import Workflow as Graph

# How the rules read an agent session's state; an ended session is no live agent.
STATUS = {
    SessionState.READY: "idle",
    SessionState.IDLE: "idle",
    SessionState.RUNNING: "working",
    SessionState.WAITING: "blocked",
    SessionState.STARTING: "unknown",
    SessionState.RESUMING: "unknown",
}


def workflow_fact(workflow: Graph) -> WorkflowFact:
    """A workflow as the rules read it: each column's agents, whether one starts on entry, final, lands, splits."""
    return WorkflowFact(
        tuple(
            ColumnFact(
                column.id,
                tuple(agent.id for agent in column.agents),
                any(agent.start is Start.ON_ENTRY for agent in column.agents),
                column.final,
                column.lands,
                column.split,
            )
            for column in workflow.columns
        )
    )


def board_workflow_fact(workflow: BoardWorkflow) -> WorkflowFact:
    """From the board's view of a workflow, when the workflows domain no longer has it: every agent but the one that
    lands starts on entry, as Standard's do."""
    return WorkflowFact(
        tuple(
            ColumnFact(
                column.id,
                tuple(agent.id for agent in column.agents),
                any(not agent.lands for agent in column.agents),
                column.final,
                column.lands,
                column.split,
            )
            for column in workflow.columns
        )
    )


def ballot_fact(ballot: Ballot | None) -> BallotFact | None:
    return (
        BallotFact(ballot.votes, ballot.waiting, ballot.blocked)
        if ballot is not None
        else None
    )


def run_fact(run: Run) -> RunFact:
    return RunFact(
        run.id,
        run.task_id,
        run.agent,
        run.column,
        run.role.value,
        run.shown.value,
        run.started_at,
        run.session_id,
        run.ended_at,
        run.error,
        run.origin.value,
    )


def landing_fact(landing: TaskLanding) -> LandingFact:
    return LandingFact(
        landing.status.value, landing.started_at, landing.ended_at, landing.error
    )


def works(state: SessionState) -> bool:
    """Whether an agent in this state works, as the waits read it."""
    return STATUS.get(state) == "working"


def agent_fact(
    session_id: str,
    state: SessionState,
    since: datetime,
    project_id: int | None = None,
    master: bool = False,
    coordinator_of: tuple[str, int | str] | None = None,
    coordinator: bool = False,
    background: str | None = None,
    owner: str | None = None,
    taken: bool = False,
) -> AgentFact | None:
    """A live agent session as the rules read it; None for one that ended. `coordinator_of`: a coordinator's session,
    with its coordinator's place, ("project", id), ("workspace", id) or ("organisation", id). `owner`: the person the
    session belongs to, whom its wait is on. `taken`: the work service took the wait of each of its open requests."""
    status = STATUS.get(state)
    if status is None:
        return None
    return AgentFact(
        session_id,
        status,
        since,
        project_id,
        master,
        coordinator or coordinator_of is not None,
        background,
        coordinator_of,
        owner,
        taken,
    )


class BoardWaitFacts:
    def __init__(
        self,
        board: TaskBoard,
        sessions: Callable[[], Awaitable[Mapping[int, list[Run]]]],
        landings: Callable[[], Awaitable[list[TaskLanding]]],
        workflows: Callable[[], Awaitable[list[Graph]]],
        projects: Callable[[], Awaitable[list[Project]]],
        agents: Callable[[], Awaitable[Iterable[AgentFact]]],
        after_holds: Callable[[list[Task]], Awaitable[Mapping[int, str | None]]]
        | None = None,
    ) -> None:
        """`sessions` gives every task's runs, newest first; `agents` the live agent sessions as the agent session
        service reports them (`agent_fact`), the Masters' and the coordinators' marked; `after_holds` what each task's
        links to other tasks hold back where it is, "starts" or "lands", by task: without it, nothing."""
        self._after_holds = after_holds
        self._board = board
        self._sessions = sessions
        self._landings = landings
        self._workflows = workflows
        self._projects = projects
        self._agents = agents

    async def facts(self) -> Facts:
        tasks = await self._board.tasks()
        held = await self._board.holds(tasks)
        followed = await self._board.workflows_of(tasks)
        ballots = await self._board.ballots(tasks, followed)
        graphs = {graph.id: graph for graph in await self._workflows()}
        on_board = {task.id for task in tasks}
        after = await self._after_holds(tasks) if self._after_holds is not None else {}

        def workflow_of(task_id: int) -> WorkflowFact:
            workflow = followed[task_id]
            graph = graphs.get(workflow.id)
            return (
                workflow_fact(graph)
                if graph is not None
                else board_workflow_fact(workflow)
            )

        return Facts(
            tuple(await self._agents()),
            tuple(
                TaskFact(
                    task.id,
                    task.project_id,
                    task.stage,
                    task.stage_since or task.updated_at,
                    workflow_of(task.id),
                    held[task.id],
                    tuple(link.session_id for link in task.agents),
                    ballot_fact(ballots[task.id]),
                    after.get(task.id),
                    task.owner_id,
                )
                for task in tasks
            ),
            {
                task_id: tuple(run_fact(run) for run in runs)
                for task_id, runs in (await self._sessions()).items()
                if task_id in on_board
            },
            {
                landing.task_id: landing_fact(landing)
                for landing in await self._landings()
                if landing.task_id in on_board
            },
            tuple(ProjectFact(p.id, p.workspace) for p in await self._projects()),
        )

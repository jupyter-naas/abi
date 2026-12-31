from datetime import UTC, datetime
from typing import Any

import pytest

from naas_abi_core.services.work.board.adapters.secondary.in_memory_archive_rules import (
    InMemoryArchiveRules,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_board_settings import (
    InMemoryBoardSettings,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_landing_status import (
    InMemoryLandingStatus,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_project_labels import (
    InMemoryProjectLabels,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_task_links import (
    InMemoryTaskLinks,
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
from naas_abi_core.services.work.board.domain.board import TaskBoard
from naas_abi_core.services.work.board.domain.task_order import TaskOrder
from naas_abi_core.services.work.coordinators.adapters.contracts.task_agents_contract import (
    TaskAgentsContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.board_task_agents import (
    BoardTaskAgents,
)
from naas_abi_core.services.work.coordinators.domain.models import ActionRefused
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_runs import (
    InMemoryRuns,
    Session,
)
from naas_abi_core.services.work.runs.domain.models import (
    LandingStatus,
    Phase,
    PlaceWait,
    PullState,
    PullStatus,
    Role,
    Run,
    RunRefused,
    RunStatus,
    SessionStart,
    SessionState,
    TaskLanding,
)
from naas_abi_core.services.work.runs.domain.providers import AgentPreset
from naas_abi_core.services.work.workflows.domain.standard import (
    standard,
    standard_subtasks,
)

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 11, 13, 9, 0, tzinfo=UTC)


class Projects:
    async def ids(self) -> list[int]:
        return [3]

    async def exists(self, project_id: int) -> bool:
        return project_id != 42

    async def is_git(self, project_id: int) -> bool:
        return True


class Requests:
    """The agent session service's open requests, by session."""

    def __init__(self) -> None:
        self.open = {"a7": "Edit file?\nAllow? (y/n)"}
        self.answers: list = []

    async def session(self, session_id: str, events: int) -> str:
        if session_id not in self.open:
            raise LookupError(session_id)
        return self.open[session_id]

    async def answer(self, session_id: str, request_id: str, answer: str) -> None:
        if session_id not in self.open:
            raise LookupError(session_id)
        if request_id != "r1":
            raise ValueError(f"Request {request_id} is not open any more.")
        if answer not in ("y", "n"):
            raise ValueError("That request takes y or n.")
        self.answers.append((session_id, request_id, answer))


class RunButtons:
    def __init__(self, sessions: dict[int, list[Run]]) -> None:
        self.calls: list = []
        self.sessions = sessions  # by task

    async def task_of(self, run_id: str) -> int | None:
        runs = (run for runs in self.sessions.values() for run in runs)
        return next((run.task_id for run in runs if run.id == run_id), None)

    async def remind(self, run_id: str):
        self.calls.append(("remind", run_id))

    async def resume(self, run_id: str, *, lift_hold: bool = True):
        self.calls.append(("resume", run_id, lift_hold))
        if run_id == "s7":
            raise RunRefused("This session failed to start.")

    async def start(self, task_id: int, agent: str, *, lift_hold: bool = True):
        self.calls.append(("start", task_id, agent, lift_hold))


class Landings:
    """The owner's Retry: lands a task in Done whose latest landing failed, a held one only for the owner."""

    def __init__(self, world: "World") -> None:
        self.world = world
        self.calls: list = []

    async def land(self, task_id: int, *, allow_held: bool = True) -> TaskLanding:
        self.calls.append((task_id, allow_held))
        task = await self.world.board.task(task_id)
        if not allow_held and (held := await self.world.board.held(task)):
            raise RunRefused(f"#{task_id} is held, a hold only the owner lifts: {held}")
        if task.stage != "done":
            raise RunRefused("Move the task to Done to land it.")
        landing = TaskLanding(task_id, 3, LandingStatus.LANDING, "b", T0)
        self.world.landings[task_id] = landing
        return landing


class Pulls:
    """The tasks' pull requests on the forge, by task: (number, state)."""

    def __init__(self) -> None:
        self.pulls: dict[int, tuple[int, PullState]] = {}

    async def reopen(self, task_id: int) -> PullStatus:
        if task_id not in self.pulls:
            raise RunRefused(
                f"#{task_id} has no pull request the work service opened: there is nothing to reopen."
            )
        number, state = self.pulls[task_id]
        if state is not PullState.CLOSED:
            raise RunRefused(
                f"PR #{number} is {state.value} on the forge: there is nothing to reopen."
            )
        self.pulls[task_id] = (number, PullState.OPEN)
        return PullStatus(
            number,
            f"https://forge.example.com/acme/web/pull/{number}",
            PullState.OPEN,
            "h",
            "main",
            "c0ffee",
            True,
        )


def run(run_id: str, task_id: int, **changes) -> Run:
    fields: dict[str, Any] = {
        "id": run_id,
        "task_id": task_id,
        "project_id": 3,
        "role": Role.BUILDS,
        "preset": AgentPreset("claude"),
        "status": RunStatus.RUNNING,
        "started_at": T0,
        "column": "in_progress",
        "agent": "build",
        "session_id": "a7",
    }
    return Run(**(fields | changes))


class World:
    def __init__(self) -> None:
        self.board = TaskBoard(
            InMemoryTaskRepository(),
            InMemoryTaskNoteRepository(),
            Projects(),
            InMemoryArchiveRules(),
            InMemoryBoardSettings(),
            InMemoryWorkflowSource(),
            clock=lambda: T0,
        )
        self.sessions: dict[int, list[Run]] = {}
        self.buttons, self.requests = RunButtons(self.sessions), Requests()
        self.runs = InMemoryRuns()
        self.runs.sessions["a7"] = Session(
            "a7",
            SessionStart(
                "r7",
                "w1",
                3,
                44,
                "build",
                Phase.BUILD,
                AgentPreset("claude"),
                "Builder",
                "brief",
            ),
            SessionState.RUNNING,
        )
        self.landings: dict[int, TaskLanding] = {}
        self.retries, self.pulls = Landings(self), Pulls()
        self.order = TaskOrder(
            self.board,
            InMemoryTaskLinks(),
            InMemoryLandingStatus(),
            InMemoryProjectLabels([(3, "acme", "web")]),
            clock=lambda: T0,
        )
        self.agents = self.made()

    def made(self, **changes) -> BoardTaskAgents:
        parts: dict[str, Any] = {
            "board": self.board,
            "graph": self._graph,
            "sessions": self._sessions,
            "landing": self._landing,
            "runs": self.buttons,
            "agent_sessions": self.runs,
            "requests": self.requests,
            "landings": self.retries,
            "pulls": self.pulls,
            "order": self.order,
        }
        return BoardTaskAgents(**(parts | changes))

    async def _graph(self, workflow_id):
        graphs = {1: standard(1, 2, {}, 5), 2: standard_subtasks(2, {}, 5)}
        if workflow_id not in graphs:
            raise LookupError(workflow_id)
        return graphs[workflow_id]

    async def _sessions(self, task_id):
        return self.sessions.get(task_id, [])

    async def _landing(self, task_id):
        return self.landings.get(task_id)

    async def task_44(self) -> int:
        """Task 44 of project 3, in progress, with its builder live in the agent session a7, after a run that ended."""
        for _ in range(44):
            task = await self.board.create(3, "Talking", stage="in_progress")
        ended = run("s6", task.id, status=RunStatus.STOPPED, session_id="a6")
        self.sessions[task.id] = [run("s7", task.id), ended]
        return task.id

    async def task_45(self) -> int:
        """Task 45 of project 3, in Done, whose landing failed: its pull request was closed on the forge."""
        task = await self.board.create(3, "Landing", stage="done")
        error = "PR #7 was closed on the forge: reopen it there, then Retry."
        self.landings[task.id] = TaskLanding(
            task.id, 3, LandingStatus.FAILED, "b", T0, error=error
        )
        self.pulls.pulls[task.id] = (7, PullState.CLOSED)
        return task.id


class TestBoardTaskAgents(TaskAgentsContract):
    async def link_notes(self, agents, task_id):
        return [
            note.body
            for note in await agents._board.notes(task_id)
            if "linked" in note.body
        ]

    async def run_acts(self, agents):
        return [(call[0], call[1]) for call in agents._runs.calls]

    @pytest.fixture
    async def agents(self):
        world = World()
        assert await world.task_44() == 44
        assert await world.task_45() == 45
        return world.agents


async def test_columns_carry_the_workflow_s_flags_and_sessions_their_agent_s_label():
    world = World()
    task_id = await world.task_44()
    world.sessions[task_id] = [
        run(
            "s8",
            task_id,
            status=RunStatus.FAILED,
            error="no session",
            session_id=None,
            role=Role.HELPS,
        ),
        run("s7", task_id),
    ]
    world.landings[task_id] = TaskLanding(
        task_id, 3, LandingStatus.FAILED, "b", T0, error="conflict in x.py"
    )

    task = await world.agents.task(task_id)

    assert task.column("qa").pull_request and task.column("scoping").split
    assert task.column("done").final
    assert [(s.id, s.label, s.status, s.live, s.role) for s in task.sessions] == [
        ("s8", "Build", "failed", False, "helps"),
        ("s7", "Build", "running", True, "builds"),
    ]
    assert task.landing_error == "conflict in x.py"


async def test_the_acts_reach_the_runs_and_the_agent_sessions():
    world = World()
    task_id = await world.task_44()

    await world.agents.answer("a7", "r1", "y")
    assert await world.agents.tell("a7", "From the web coordinator:\n\nGo on.")
    await world.agents.remind(task_id, "s7")
    await world.agents.restart(task_id, "build")
    await world.agents.resume(task_id, "s6")

    assert world.requests.answers == [("a7", "r1", "y")]
    assert world.runs.prompted == [("a7", "From the web coordinator:\n\nGo on.")]
    # A coordinator's start or resume never lifts a hold: only the owner does.
    assert world.buttons.calls == [
        ("remind", "s7"),
        ("start", task_id, "build", False),
        ("resume", "s6", False),
    ]


async def test_a_session_waiting_at_a_request_takes_no_message():
    world = World()
    world.runs.set_state("a7", SessionState.WAITING)

    assert await world.agents.tell("a7", "Go on.") is False
    assert world.runs.prompted == []


async def test_refusals_come_back_saying_why():
    world = World()
    task_id = await world.task_44()

    with pytest.raises(ActionRefused, match="failed to start"):
        await world.agents.resume(task_id, "s7")
    with pytest.raises(ActionRefused, match="takes y or n"):
        await world.agents.answer("a7", "r1", "maybe")
    with pytest.raises(ActionRefused, match="Request r2 is not open"):
        await world.agents.answer("a7", "r2", "y")
    with pytest.raises(ActionRefused, match="No agent session a9"):
        await world.agents.answer("a9", "r1", "y")
    with pytest.raises(ActionRefused, match="no agent session a9"):
        await world.agents.tell("a9", "Hello")
    world.runs.set_state("a7", SessionState.CLOSED)
    with pytest.raises(ActionRefused, match="has ended"):
        await world.agents.tell("a7", "Hello")


async def test_without_the_requests_reading_and_answering_are_refused():
    world = World()
    agents = world.made(requests=None)

    with pytest.raises(ActionRefused, match="requests"):
        await agents.session("a7", 20)
    with pytest.raises(ActionRefused, match="requests"):
        await agents.answer("a7", "r1", "y")


async def test_a_note_is_signed_and_a_move_counts_and_is_noted():
    world = World()
    task_id = await world.task_44()

    await world.agents.note(task_id, "coordinator", "Unstuck.")
    await world.agents.move(
        task_id, "review", "in_progress", "The acme/web coordinator"
    )

    task = await world.board.task(task_id)
    assert task.stage == "review" and task.edge_counts == {("in_progress", "review"): 1}
    assert [(n.author, n.body) for n in await world.board.notes(task_id)] == [
        ("coordinator", "Unstuck."),
        (
            "work",
            f"The acme/web coordinator moved #{task_id} from In progress to Review.",
        ),
    ]


async def test_a_move_into_a_column_that_lands_or_is_final_is_refused_even_along_an_agents_edge():
    world = World()
    parent = await world.board.create(3, "Parent", stage="in_progress")
    subtask = await world.board.add_subtask(parent.id, "Part")
    await world.board.move(subtask.id, "security")

    with pytest.raises(ActionRefused, match="Only you move a task into Done"):
        await world.agents.move(
            subtask.id, "done", "security", "The acme/web coordinator"
        )
    assert (await world.board.task(subtask.id)).stage == "security"


async def test_a_subtask_is_added_in_the_owner_s_place():
    world = World()
    parent = await world.board.create(3, "Parent", stage="in_progress")

    added = await world.agents.subtask(
        parent.id, "Part", "Do it.", (), "The project coordinator"
    )

    assert (await world.board.task(added)).parent_id == parent.id
    scoping = await world.board.create(3, "Plan", stage="scoping")
    with pytest.raises(ActionRefused, match="Scoping"):
        await world.agents.subtask(
            scoping.id, "Part", "", (), "The project coordinator"
        )


async def test_an_agent_linked_in_another_column_is_named_as_the_workflow_names_it():
    world = World()
    task_id = await world.task_44()
    world.sessions[task_id] = [run("s9", task_id, column="ready")]

    [session] = (await world.agents.task(task_id)).sessions

    assert session.label == "Build"


async def test_a_task_whose_workflow_is_gone_names_its_agents_by_id():
    world = World()
    task_id = await world.task_44()

    async def gone(workflow_id):
        raise LookupError(workflow_id)

    agents = world.made(graph=gone)

    session, _ended = (await agents.task(task_id)).sessions
    assert session.label == "build"
    assert (await agents.task(task_id)).column("qa").pull_request


async def test_a_retry_is_the_owner_s_retry_that_never_lands_a_held_task():
    world = World()
    await world.task_44()
    task_id = await world.task_45()
    for _ in range(3):
        await world.board.landing_refused(task_id)

    with pytest.raises(
        ActionRefused,
        match=f"^#{task_id} is held, a hold only the owner lifts: Landing failed 3 times",
    ):
        await world.agents.retry_landing(task_id)

    assert world.retries.calls == [(task_id, False)]
    assert world.landings[task_id].status is LandingStatus.FAILED


async def test_without_landings_or_pulls_a_retry_and_a_reopen_are_refused():
    world = World()
    agents = world.made(landings=None, pulls=None)

    with pytest.raises(ActionRefused, match="retried"):
        await agents.retry_landing(45)
    with pytest.raises(ActionRefused, match="pull requests"):
        await agents.reopen_pull(45)


async def test_a_task_reads_its_landing_switch_and_its_latest_landing():
    world = World()
    task_id = await world.task_44()
    await world.board.choose_landing(task_id, False)
    world.landings[task_id] = TaskLanding(task_id, 3, LandingStatus.LANDING, "b", T0)

    task = await world.agents.task(task_id)

    assert (task.lands, task.landing, task.landing_error, task.landing_at) == (
        False,
        "landing",
        None,
        T0,
    )


async def test_a_reopen_refused_comes_back_saying_why():
    world = World()
    await world.task_44()
    task_id = await world.task_45()
    world.pulls.pulls[task_id] = (7, PullState.MERGED)

    with pytest.raises(ActionRefused, match="^PR #7 is merged on the forge"):
        await world.agents.reopen_pull(task_id)


async def test_a_link_set_on_the_owner_s_behalf_is_noted_naming_who_and_a_subtask_is_refused():
    world = World()
    waiting = await world.board.create(3, "Client", stage="ready")
    other = await world.board.create(3, "API", stage="in_progress")
    part = await world.board.add_subtask(other.id, "Part")

    await world.agents.link(waiting.id, other.id, True, "The organisation coordinator")

    assert [
        (link.other_id, link.kind.value) for link in await world.order.links(waiting.id)
    ] == [(other.id, "lands")]
    assert (await world.board.notes(waiting.id))[-1].body == (
        f"The organisation coordinator linked #{waiting.id} to land after #{other.id}."
    )
    assert (await world.agents.task(part.id)).parent_id == other.id
    with pytest.raises(ActionRefused, match="subtask"):
        await world.agents.link(
            waiting.id, part.id, False, "The organisation coordinator"
        )
    assert await world.agents.unlink(
        waiting.id, other.id, "The organisation coordinator"
    )
    assert "removed the link" in (await world.board.notes(waiting.id))[-1].body


async def test_without_links_linking_is_refused():
    world = World()
    agents = world.made(order=None)

    with pytest.raises(ActionRefused, match="don't come after"):
        await agents.link(1, 2, False, "The organisation coordinator")


async def test_a_task_a_coordinator_creates_is_its_project_s_first_owner_s():
    """No one made it by hand, so it goes to the project's first owner, as an unclaimed issue's does."""
    world = World()
    asked = []

    async def first_owner(project_id):
        asked.append(project_id)
        return "p4"

    agents = world.made(first_owner=first_owner, order=None)

    created = await agents.new_task(
        3, "Export as CSV", "", None, "The organisation coordinator"
    )

    assert asked == [3] and (await world.board.task(created.task_id)).owner_id == "p4"
    unowned = await world.agents.new_task(
        3, "No one to ask", "", None, "The organisation coordinator"
    )
    assert (await world.board.task(unowned.task_id)).owner_id is None


async def test_a_repeated_create_keeps_one_note():
    world = World()
    who = "The organisation coordinator"

    first = await world.agents.new_task(
        3, "Export", "", None, who, idempotency_key="k1"
    )
    again = await world.agents.new_task(
        3, "Export", "", None, who, idempotency_key="k1"
    )

    assert again == first
    assert [n.body for n in await world.board.notes(first.task_id)] == [
        "Added by the organisation coordinator."
    ]


async def test_an_agent_that_waits_for_a_free_place_is_live_and_takes_no_message():
    world = World()
    task_id = await world.task_44()
    world.sessions[task_id] = [
        run(
            "s7",
            task_id,
            status=RunStatus.WAITING,
            wait=PlaceWait(T0, "in_progress", entry=True, ahead=1),
        )
    ]

    [session] = (await world.agents.task(task_id)).sessions

    assert (session.status, session.live) == ("waiting", True)

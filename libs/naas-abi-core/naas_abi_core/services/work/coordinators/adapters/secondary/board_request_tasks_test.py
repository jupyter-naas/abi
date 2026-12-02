import dataclasses
from datetime import UTC, datetime, timedelta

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
from naas_abi_core.services.work.board.domain.board import TaskBoard
from naas_abi_core.services.work.coordinators.adapters.contracts.request_tasks_contract import (
    RequestTasksContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.board_request_tasks import (
    BoardRequestTasks,
)
from naas_abi_core.services.work.coordinators.domain.models import ActionRefused
from naas_abi_core.services.work.runs.domain.models import RunRefused
from naas_abi_core.services.work.runs.domain.models import (
    TaskChanged as LandingTaskChanged,
)

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 11, 16, 9, 0, tzinfo=UTC)


class Projects:
    async def ids(self) -> list[int]:
        return [1, 2]

    async def exists(self, project_id: int) -> bool:
        return project_id in (1, 2)

    async def is_git(self, project_id: int) -> bool:
        return True


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        self.now += timedelta(seconds=1)
        return self.now


class Landings:
    """`LandingService.land` as the board's tasks meet it: LookupError for a task the board doesn't have."""

    def __init__(self, board: TaskBoard) -> None:
        self._board = board
        self.landed: list[int] = []
        self.refusal: str | None = None

    async def land(self, task_id: int, *, expect=None, unchanged_since=None):
        task = await self._board.task(task_id)
        if (expect is not None and task.stage != expect) or (
            unchanged_since is not None and task.updated_at != unchanged_since
        ):
            raise LandingTaskChanged(f"#{task_id} changed meanwhile.")
        if self.refusal is not None:
            refusal, self.refusal = self.refusal, None
            raise RunRefused(refusal)
        self.landed.append(task_id)


class Harness:
    def __init__(self, board: TaskBoard, landings: Landings) -> None:
        self._board = board
        self._landings = landings

    async def add(self, project_id=1, stage="review", archived=False, held=None):
        task = await self._board.create(
            project_id, f"Task in {project_id}", stage=stage
        )
        changes = {}
        if archived:
            changes |= {"stage": "done", "archived_at": T0, "archived_by": "you"}
        if held == "lifts":
            changes |= {"send_backs": 99}
        if held == "stays":
            # A workflow whose send-back limit is 0 holds its tasks whatever their counts: taking over can't lift it.
            source = self._board._workflows
            workflow = next(
                w for w in await source.workflows() if w.id == task.workflow_id
            )
            source.put(dataclasses.replace(workflow, send_back_limit=0))
        if changes:
            await self._board._tasks.save_many([dataclasses.replace(task, **changes)])
        return task.id

    async def notes(self, task_id):
        return [(n.author, n.body) for n in await self._board.notes(task_id)]

    @property
    def landed(self):
        return self._landings.landed

    def refuse_landing(self, why):
        self._landings.refusal = why


def task_board() -> TaskBoard:
    return TaskBoard(
        InMemoryTaskRepository(),
        InMemoryTaskNoteRepository(),
        Projects(),
        InMemoryArchiveRules(),
        InMemoryBoardSettings(),
        InMemoryWorkflowSource(),
        clock=Clock(),
    )


class TestBoardRequestTasks(RequestTasksContract):
    @pytest.fixture
    def real(self):
        return task_board()

    @pytest.fixture
    def landings(self, real):
        return Landings(real)

    @pytest.fixture
    def tasks(self, real, landings):
        return BoardRequestTasks(real, landings.land)

    @pytest.fixture
    def board(self, real, landings):
        return Harness(real, landings)


async def test_a_move_is_announced_as_the_owner_s_own():
    board = task_board()
    heard = []
    board.on_move(lambda moved, before: heard.append((before.stage, moved.stage)))
    task = await board.create(1, "Fix", stage="review")

    await BoardRequestTasks(board, Landings(board).land).move(
        task.id, "done", "review", task.updated_at
    )

    assert heard == [("review", "done")]


async def test_a_subtask_s_landing_stays_on_and_says_why():
    board = task_board()
    parent = await board.create(1, "Parent", stage="in_progress")
    child = await board.add_subtask(parent.id, "Child", "", ())

    with pytest.raises(ActionRefused, match="always lands"):
        await BoardRequestTasks(board, Landings(board).land).choose_landing(
            child.id, False, child.stage, None
        )


async def test_each_approved_step_is_the_approver_s_in_the_task_s_history():
    """Approving makes the steps as a move by hand, a Retry, a start and the landing switch would, so the
    history names who approved each."""
    from naas_abi_core.services.work.actor import Actor
    from naas_abi_core.services.work.board.adapters.secondary.in_memory_task_event_repository import (
        InMemoryTaskEventRepository,
    )
    from naas_abi_core.services.work.board.domain.models import EventKind

    board = TaskBoard(
        InMemoryTaskRepository(),
        InMemoryTaskNoteRepository(),
        Projects(),
        InMemoryArchiveRules(),
        InMemoryBoardSettings(),
        InMemoryWorkflowSource(),
        clock=Clock(),
        events=InMemoryTaskEventRepository(),
    )
    ada = Actor("user:5", "Ada")
    task = await board.create(1, "Fix", stage="review")
    tasks = BoardRequestTasks(board, Landings(board).land)

    held = await board.create(1, "Held", stage="review")
    await board._tasks.save_many([dataclasses.replace(held, send_backs=99)])

    await tasks.choose_landing(task.id, False, "review", None, by=ada)
    await tasks.choose_landing(task.id, True, "review", None, by=ada)
    await tasks.move(task.id, "done", "review", None, by=ada)
    await tasks.land(task.id, "done", None, by=ada)
    await tasks.lift_hold(held.id, "review", None, by=ada)

    history = await board.history(task.id)
    assert [(e.kind, e.by) for e in history] == [
        (EventKind.LANDING_OFF, ada),
        (EventKind.LANDING_ON, ada),
        (EventKind.MOVED, ada),
        (EventKind.LANDING, ada),
    ]
    assert [(e.kind, e.by) for e in await board.history(held.id)] == [
        (EventKind.HOLD_LIFTED, ada)
    ]

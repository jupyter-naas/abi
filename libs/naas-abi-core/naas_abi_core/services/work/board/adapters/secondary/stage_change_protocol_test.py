"""The stage-change protocol (`store.ops`), on the in-memory adapters and on the document adapters: a move writes its
event, then the task with its op in `stage_ops`, then marks the event real. A repeat of the same op after a stop never
moves the task twice, and keeps the column its first attempt chose; a move that loses a race leaves an orphan event
that no reader sees, and the sweep deletes it."""

import dataclasses
from datetime import UTC, datetime, timedelta

import pytest

from naas_abi_core.services.work.board.adapters.secondary.document_task_event_repository import (
    DocumentTaskEventRepository,
)
from naas_abi_core.services.work.board.adapters.secondary.document_task_note_repository import (
    DocumentTaskNoteRepository,
)
from naas_abi_core.services.work.board.adapters.secondary.document_task_repository import (
    DocumentTaskRepository,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_archive_rules import (
    InMemoryArchiveRules,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_board_settings import (
    InMemoryBoardSettings,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_task_event_repository import (
    InMemoryTaskEventRepository,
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
from naas_abi_core.services.work.board.domain.board import EVENT_LEASE, TaskBoard
from naas_abi_core.services.work.board.domain.models import EventKind, TaskChanged
from naas_abi_core.services.work.store.ops import new_op_id, stage_op

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


class Projects:
    async def ids(self):
        return [1]

    async def exists(self, project_id):
        return project_id == 1

    async def is_git(self, project_id):
        return True


class Stopped(Exception):
    """The process stopped, or its answer was lost."""


class Stops:
    """A task repository whose saves with an op stop: before they write (`before`), or after, with the answer lost."""

    def __init__(self, tasks) -> None:
        self._tasks = tasks
        self.before = 0
        self.after = 0
        self.meanwhile = None  # run before a save with an op, as another process would

    def __getattr__(self, name):
        return getattr(self._tasks, name)

    async def save_many(self, tasks, op=None):
        if op is not None and self.meanwhile is not None:
            meanwhile, self.meanwhile = self.meanwhile, None
            await meanwhile()
        if op is not None and self.before:
            self.before -= 1
            raise Stopped()
        saved = await self._tasks.save_many(tasks, op)
        if op is not None and self.after:
            self.after -= 1
            raise Stopped()
        return saved


class StageChangeProtocol:
    """Subclass with a `parts` fixture: a task repository and an event repository on the same store, and a notes one."""

    @pytest.fixture
    def clock(self):
        return [T0]

    @pytest.fixture
    def stops(self, parts):
        return Stops(parts[0])

    def board(self, parts, clock, tasks=None) -> TaskBoard:
        repository, notes, events = parts
        return TaskBoard(
            tasks or repository,
            notes,
            Projects(),
            InMemoryArchiveRules(),
            InMemoryBoardSettings(),
            InMemoryWorkflowSource(),
            clock=lambda: clock[0],
            events=events,
        )

    async def moves(self, board, task_id) -> list[tuple[str, str]]:
        return [
            (e.source, e.target)
            for e in await board.history(task_id)
            if e.kind is EventKind.MOVED
        ]

    async def test_a_move_writes_its_event_real_with_its_op_in_the_task(
        self, parts, clock
    ):
        board = self.board(parts, clock)
        task = await board.create(1, "t", stage="ready")
        op = new_op_id()

        moved = await board.move(task.id, "review", op=op)

        assert moved.stage == "review" and moved.stage_ops == (
            stage_op(op, task.version),
        )
        [event] = await parts[2].of_op(task.id, op)
        assert (event.target, event.real, event.task_version) == (
            "review",
            True,
            task.version,
        )
        assert await self.moves(board, task.id) == [("ready", "review")]

    async def test_a_repeat_after_a_stop_moves_the_task_once(self, parts, clock, stops):
        board = self.board(parts, clock, stops)
        task = await board.create(1, "t", stage="ready")
        op = new_op_id()
        stops.before = 1  # the event is written; the task is not

        with pytest.raises(Stopped):
            await board.move(task.id, "review", op=op)
        assert (await board.task(task.id)).stage == "ready"
        assert (
            await self.moves(board, task.id) == []
        )  # an event in flight is no one's history

        moved = await board.move(task.id, "review", op=op)

        assert moved.stage == "review"
        assert await self.moves(board, task.id) == [("ready", "review")]

    async def test_a_repeat_keeps_the_column_its_first_attempt_chose(
        self, parts, clock, stops
    ):
        board = self.board(parts, clock, stops)
        task = await board.create(1, "t", stage="ready")
        op = new_op_id()
        stops.before = 1

        with pytest.raises(Stopped):
            await board.move(task.id, "review", op=op)
        moved = await board.move(
            task.id, "security", op=op
        )  # the request sent again, read again meanwhile

        assert moved.stage == "review"
        assert await self.moves(board, task.id) == [("ready", "review")]

    async def test_a_repeat_after_the_task_was_saved_with_no_answer_stops(
        self, parts, clock, stops
    ):
        board = self.board(parts, clock, stops)
        task = await board.create(1, "t", stage="ready")
        op = new_op_id()
        stops.after = (
            1  # the task is saved; the answer is lost before its event is marked real
        )

        with pytest.raises(Stopped):
            await board.move(task.id, "review", op=op)
        saved = await board.task(task.id)
        again = await board.move(task.id, "security", op=op)

        assert (saved.stage, again.stage, again.version) == (
            "review",
            "review",
            saved.version,
        )
        assert await self.moves(board, task.id) == [
            ("ready", "review")
        ]  # real: its op is in the task's stage_ops

    async def test_a_move_that_loses_a_race_leaves_an_orphan_no_one_sees(
        self, parts, clock, stops
    ):
        board = self.board(parts, clock, stops)
        other = self.board(parts, clock)  # another process
        task = await board.create(1, "t", stage="ready")
        stops.meanwhile = lambda: other.move(task.id, "security")

        with pytest.raises(TaskChanged) as lost:
            await board.move(task.id, "review")

        assert lost.value.won is not None
        assert (await board.task(task.id)).stage == "security"
        assert await self.moves(board, task.id) == [("ready", "security")]
        events = await parts[2].of_task(task.id)
        assert sorted(e.target for e in events) == [
            "review",
            "security",
        ]  # the orphan is stored, not shown
        # The sweep deletes the orphan: its task moved past its version without it.
        assert await board.sweep_history(1, T0) == 1
        assert [e.target for e in await parts[2].of_task(task.id)] == ["security"]

    async def test_a_move_after_a_plain_save_in_between_tries_again_with_the_same_op(
        self, parts, clock, stops
    ):
        board = self.board(parts, clock, stops)
        task = await board.create(1, "t", stage="ready")
        tasks = parts[0]

        async def rank_changed():
            current = await tasks.get(task.id)
            await tasks.save_many([dataclasses.replace(current, rank=current.rank + 1)])

        stops.meanwhile = rank_changed
        op = new_op_id()

        moved = await board.move(task.id, "review", op=op)

        assert moved.stage == "review" and any(
            entry.startswith(op) for entry in moved.stage_ops
        )
        assert await self.moves(board, task.id) == [("ready", "review")]
        assert (
            len(await parts[2].of_op(task.id, op)) == 2
        )  # the first attempt's event is an orphan
        assert await board.sweep_history(1, T0) == 1
        assert [e.real for e in await parts[2].of_op(task.id, op)] == [True]

    async def test_the_sweep_marks_real_what_a_stopped_write_left_and_waits_for_writes_in_flight(
        self, parts, clock, stops
    ):
        board = self.board(parts, clock, stops)
        task = await board.create(1, "t", stage="ready")
        stops.after = 1
        with pytest.raises(Stopped):
            await board.move(task.id, "review")  # saved, never marked real
        stops.before = 1
        with pytest.raises(Stopped):
            await board.move(
                task.id, "security"
            )  # its event in flight: the task is at its version still

        assert (
            await board.sweep_history(1, T0) == 1
        )  # marked real; the one in flight waits
        assert (
            await board.sweep_history(1, T0 + EVENT_LEASE + timedelta(seconds=1)) == 1
        )  # its writer stopped
        events = await parts[2].of_task(task.id)
        assert [(e.target, e.real) for e in events] == [("review", True)]

    async def test_an_edit_and_its_history_go_together(self, parts, clock, stops):
        board = self.board(parts, clock, stops)
        task = await board.create(1, "t", description="Why")
        stops.before = 1

        with pytest.raises(Stopped):
            await board.edit(task.id, description="Because")

        assert (await board.task(task.id)).description == "Why"
        assert await board.history(task.id) == []


class TestStageChangeInMemory(StageChangeProtocol):
    @pytest.fixture
    def parts(self):
        return (
            InMemoryTaskRepository(),
            InMemoryTaskNoteRepository(),
            InMemoryTaskEventRepository(),
        )


class TestStageChangeOnDocuments(StageChangeProtocol):
    @pytest.fixture
    def parts(self, work_store):
        return (
            DocumentTaskRepository(work_store),
            DocumentTaskNoteRepository(work_store),
            DocumentTaskEventRepository(work_store),
        )

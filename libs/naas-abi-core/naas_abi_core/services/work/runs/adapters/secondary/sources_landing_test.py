"""The board's tasks as landing reads and moves them, through `BoardTasks`."""

from datetime import timedelta

import pytest

from naas_abi_core.services.work.actor import Actor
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
from naas_abi_core.services.work.board.domain.board import TaskBoard
from naas_abi_core.services.work.board.domain.models import WORK
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_run_workflows import (
    InMemoryRunWorkflows,
)
from naas_abi_core.services.work.runs.adapters.secondary.sources import BoardTasks

pytestmark = pytest.mark.anyio


class Projects:
    async def ids(self):
        return [3, 4]

    async def exists(self, project_id):
        return True

    async def is_git(self, project_id):
        return True


def new_board() -> TaskBoard:
    return TaskBoard(
        InMemoryTaskRepository(),
        InMemoryTaskNoteRepository(),
        Projects(),
        InMemoryArchiveRules(),
        InMemoryBoardSettings(),
        InMemoryWorkflowSource(),
        events=InMemoryTaskEventRepository(),
    )


ADA = Actor("user:ada", "Ada")
BOB = Actor("user:bob", "Bob")


async def test_a_task_lands_for_the_person_whose_move_put_it_into_its_column():
    board = new_board()
    tasks = BoardTasks(board, InMemoryRunWorkflows())
    task = await board.create(3, "Fix login", stage="qa")
    assert await tasks.moved_in(task.id) is None  # no move yet

    await board.move(task.id, "done", by=ADA)
    moved = await tasks.moved_in(task.id)
    assert moved is not None and moved.by == "user:ada"
    assert moved.at == (await board.task(task.id)).stage_since

    # Bob sends it back, and the work service moves it into Done again: no person did.
    await board.move(task.id, "qa", by=BOB)
    back = await board.task(task.id)
    await tasks.land_merged(
        task.id, "done", "qa", back.stage_since, "Merged on the forge."
    )
    moved = await tasks.moved_in(task.id)
    assert moved is not None and moved.by is None

    await board.move(task.id, "qa", by=BOB)
    await board.move(task.id, "done", by=BOB)
    moved = await tasks.moved_in(task.id)
    assert moved is not None and moved.by == "user:bob"
    with pytest.raises(LookupError):
        await tasks.moved_in(999)


async def test_a_move_into_the_column_that_lands_keeps_the_head_its_mover_approved():
    board = new_board()
    tasks = BoardTasks(board, InMemoryRunWorkflows())
    heads, asked = ["a" * 40], []

    async def read(task_id):
        asked.append((task_id, (await board.task(task_id)).stage))
        return heads[-1]

    board.read_landing_heads(read)
    task = await board.create(3, "Fix login", stage="qa")
    await board.move(task.id, "done", by=ADA)
    heads.append("b" * 40)  # a push after the move
    moved = await tasks.moved_in(task.id)
    assert moved is not None and moved.head == "a" * 40
    assert asked == [(task.id, "qa")]  # once, before the task moved

    await board.move(task.id, "qa", by=BOB)  # no landing: nothing to read
    moved = await tasks.moved_in(task.id)
    assert moved is not None and moved.head is None
    assert len(asked) == 1

    heads.append(
        None
    )  # the forge does not answer: it moves, and its landing says why it waits for a Retry
    await board.move(task.id, "done", by=BOB)
    moved = await tasks.moved_in(task.id)
    assert moved is not None and (moved.by, moved.head) == ("user:bob", None)


async def test_a_task_with_its_landing_off_has_no_head_to_keep():
    board = new_board()

    async def read(task_id):
        raise AssertionError("nothing lands")

    board.read_landing_heads(read)
    task = await board.create(3, "Fix login", stage="qa")
    await board.choose_landing(task.id, False)
    assert (await board.move(task.id, "done", by=ADA)).stage == "done"


async def test_the_work_service_sends_a_task_back_without_counting_it_against_the_task():
    board = new_board()
    task = await board.create(3, "Fix login", stage="done")

    await BoardTasks(board, InMemoryRunWorkflows()).send_back(task.id, "in_progress")

    moved = await board.task(task.id)
    assert (moved.stage, moved.send_backs) == ("in_progress", 0)


async def test_a_pull_request_merged_in_qa_moves_the_task_to_done_with_the_work_service_s_note_first():
    board = new_board()
    task = await board.create(3, "Fix login", stage="qa")
    tasks = BoardTasks(board, InMemoryRunWorkflows())

    await tasks.land_merged(
        task.id, "done", "qa", task.stage_since, "PR #7 was merged on the forge."
    )

    moved = await board.task(task.id)
    [note] = await board.notes(task.id)
    assert (moved.stage, moved.send_backs, note.author, note.body) == (
        "done",
        0,
        WORK,
        "PR #7 was merged on the forge.",
    )


async def test_a_conflicting_pull_request_sends_the_task_back_with_the_note_first_and_nothing_once_it_moved():
    board = new_board()
    task = await board.create(3, "Fix login", stage="qa")
    tasks = BoardTasks(board, InMemoryRunWorkflows())
    with pytest.raises(ValueError, match="left QA and came back"):
        await tasks.conflict_back(
            task.id,
            "in_progress",
            "qa",
            task.stage_since - timedelta(minutes=1),
            "Not written.",
        )

    await tasks.conflict_back(
        task.id,
        "in_progress",
        "qa",
        task.stage_since,
        "PR #7 conflicts with main on the forge.",
    )

    moved = await board.task(task.id)
    [note] = await board.notes(task.id)
    assert (moved.stage, moved.send_backs, note.author, note.body) == (
        "in_progress",
        0,
        WORK,
        "PR #7 conflicts with main on the forge.",
    )
    with pytest.raises(ValueError, match="no longer in QA"):
        await tasks.conflict_back(
            task.id, "in_progress", "qa", task.stage_since, "Not written."
        )
    assert len(await board.notes(task.id)) == 1


async def test_a_pull_request_merged_elsewhere_holds_the_task_and_neither_writes_once_it_moved():
    board = new_board()
    task = await board.create(3, "Fix login", stage="in_progress")
    tasks = BoardTasks(board, InMemoryRunWorkflows())

    await tasks.hold_merged(
        task.id, 7, "PR #7 was merged on the forge.", "in_progress", task.stage_since
    )

    info = await tasks.task(task.id)
    assert info.stage == "in_progress"
    assert info.held is not None and info.held.startswith(
        "PR #7 was merged on the forge while the task was in In progress."
    )
    with pytest.raises(ValueError, match="no longer in QA"):
        await tasks.land_merged(task.id, "done", "qa", task.stage_since, "Moved.")
    with pytest.raises(ValueError, match="no longer in Review"):
        await tasks.hold_merged(task.id, 8, "Held.", "review", task.stage_since)
    assert len(await board.notes(task.id)) == 1


async def test_a_merge_on_an_archived_task_is_a_lookup_error():
    board = new_board()
    task = await board.create(3, "Fix login", stage="done")
    await board.archive(task.id)
    tasks = BoardTasks(board, InMemoryRunWorkflows())

    with pytest.raises(LookupError):
        await tasks.hold_merged(task.id, 7, "Held.", "done", task.stage_since)
    with pytest.raises(LookupError):
        await tasks.send_back(task.id, "in_progress")


async def test_a_refused_landing_counts_until_the_task_lands():
    board = new_board()
    task = await board.create(3, "Fix login", stage="done")
    tasks = BoardTasks(board, InMemoryRunWorkflows())

    await tasks.landing_refused(task.id)
    await tasks.landing_refused(task.id)
    assert (await board.task(task.id)).landing_refusals == 2

    await tasks.task_landed(task.id)

    landed = await board.task(task.id)
    assert (landed.landing_refusals, landed.landed) == (0, True)


async def test_archived_tasks_are_read_by_project():
    board = new_board()
    kept = await board.create(3, "On the board", stage="done")
    gone = await board.create(3, "Archived", stage="done")
    other = await board.create(4, "Archived elsewhere", stage="done")
    await board.archive(gone.id)
    await board.archive(other.id)
    tasks = BoardTasks(board, InMemoryRunWorkflows())

    assert [info.id for info in await tasks.archived_in(3)] == [gone.id]
    assert [info.id for info in await tasks.tasks_in(3)] == [kept.id]

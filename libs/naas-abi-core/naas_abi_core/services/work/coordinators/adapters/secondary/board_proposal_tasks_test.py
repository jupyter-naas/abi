import dataclasses
from datetime import UTC, datetime

import pytest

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
from naas_abi_core.services.work.coordinators.adapters.contracts.proposal_tasks_contract import (
    ProposalTasksContract,
    proposal,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.board_proposal_tasks import (
    BoardProposalTasks,
    idempotency_key,
)
from naas_abi_core.services.work.coordinators.domain.proposal_models import (
    ProposalRefused,
)

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 11, 13, 9, 0, tzinfo=UTC)


class Projects:
    async def ids(self) -> list[int]:
        return [1, 2]

    async def exists(self, project_id: int) -> bool:
        return project_id in (1, 2)

    async def is_git(self, project_id: int) -> bool:
        return True


class Harness:
    def __init__(self, board: TaskBoard) -> None:
        self._board = board

    async def add(self, project_id, archived=False, stage="in_progress"):
        task = await self._board.create(
            project_id, f"Task in {project_id}", stage=stage
        )
        if archived:
            await self._board._tasks.save_many(
                [
                    dataclasses.replace(
                        task, stage="done", archived_at=T0, archived_by="you"
                    )
                ]
            )
        return task.id

    async def notes(self, task_id):
        return [(n.author, n.body) for n in await self._board.notes(task_id)]

    async def made(self, task_id):
        task = await self._board.task(task_id)
        return {
            "title": task.title,
            "description": task.description,
            "stage": task.stage,
            "from_task_id": task.from_task_id,
            "parent_id": task.parent_id,
        }


def task_board() -> TaskBoard:
    return TaskBoard(
        InMemoryTaskRepository(),
        InMemoryTaskNoteRepository(),
        Projects(),
        InMemoryArchiveRules(),
        InMemoryBoardSettings(),
        InMemoryWorkflowSource(),
        clock=lambda: T0,
    )


class TestBoardProposalTasks(ProposalTasksContract):
    @pytest.fixture
    def real(self):
        return task_board()

    @pytest.fixture
    def tasks(self, real):
        return BoardProposalTasks(real)

    @pytest.fixture
    def board(self, real):
        return Harness(real)


async def test_the_parent_s_note_names_the_project_coordinator():
    board = task_board()
    origin = await board.create(1, "Origin", stage="review")
    parent = await board.create(
        1, "Parent", stage="review"
    )  # right of its go column: it goes back, with a note

    added = await BoardProposalTasks(board).subtask(
        proposal(origin.id), parent.id, "Part of it."
    )

    [note] = await board.notes(parent.id)
    assert note.body.startswith(
        f'The project coordinator added #{added} "Flaky upload test"'
    )


async def test_a_parent_in_scoping_refuses_a_subtask_from_a_proposal():
    """its next split would replace it."""
    board = task_board()
    origin = await board.create(1, "Origin", stage="review")
    parent = await board.create(1, "Parent", stage="scoping")

    with pytest.raises(ProposalRefused, match="is in Scoping"):
        await BoardProposalTasks(board).subtask(
            proposal(origin.id), parent.id, "Part of it."
        )

    assert await board.subtasks(parent.id) == []


async def test_a_subtask_whose_note_fails_is_still_made_and_given(monkeypatch):
    """once the subtask exists, its proposal is settled; a retry would add a second one."""
    from naas_abi_core.services.work.board.domain.models import InvalidTask

    board = task_board()
    origin = await board.create(1, "Origin", stage="review")
    parent = await board.create(1, "Parent", stage="review")
    tasks = BoardProposalTasks(board)

    async def refused(*args, **kwargs):
        raise InvalidTask("A note is limited to 20,000 characters.")

    monkeypatch.setattr(tasks, "note", refused)

    added = await tasks.subtask(proposal(origin.id), parent.id, "Part of it.")

    assert (await board.task(added)).parent_id == parent.id


def test_a_fold_note_fits_the_board_s_own_limit():
    from naas_abi_core.services.work.board.domain.board import (
        MAX_NOTE as BOARD_MAX_NOTE,
    )
    from naas_abi_core.services.work.coordinators.domain.proposal_models import MAX_NOTE

    assert MAX_NOTE == BOARD_MAX_NOTE


async def test_filing_the_same_proposal_twice_makes_one_task_with_one_note():
    """A filing repeated after a stop before its settle was saved: its idempotency key finds the task."""
    board = task_board()
    origin = await board.create(1, "Origin", stage="review")
    tasks = BoardProposalTasks(board)

    first, column = await tasks.file(
        proposal(origin.id), "coordinator", "Worth its own task."
    )
    again, again_column = await tasks.file(
        proposal(origin.id), "coordinator", "Worth its own task."
    )

    assert (again, again_column) == (first, column)
    assert [t.id for t in await board.tasks() if t.title == "Flaky upload test"] == [
        first
    ]
    assert [(n.author, n.body) for n in await board.notes(first)] == [
        ("coordinator", "Worth its own task.")
    ]
    assert (await board.task(first)).idempotency_key == idempotency_key(7)


async def test_another_proposal_from_the_same_origin_is_a_task_of_its_own():
    board = task_board()
    origin = await board.create(1, "Origin", stage="review")
    tasks = BoardProposalTasks(board)

    first, _ = await tasks.file(
        proposal(origin.id), "coordinator", "Worth its own task."
    )
    other, _ = await tasks.file(
        dataclasses.replace(proposal(origin.id), id=8),
        "coordinator",
        "Worth its own task.",
    )

    assert other != first


async def test_two_processes_filing_the_same_proposal_on_documents_make_one_task(
    work_store,
):
    """The board on the document adapters (SQLite and PostgreSQL), in two processes: the key is unique in the store."""

    def process() -> TaskBoard:
        return TaskBoard(
            DocumentTaskRepository(work_store),
            DocumentTaskNoteRepository(work_store),
            Projects(),
            InMemoryArchiveRules(),
            InMemoryBoardSettings(),
            InMemoryWorkflowSource(),
            clock=lambda: T0,
        )

    one, two = process(), process()
    origin = await one.create(1, "Origin", stage="review")

    first, _ = await BoardProposalTasks(one).file(
        proposal(origin.id), "work", "Its coordinator was switched off."
    )
    again, _ = await BoardProposalTasks(two).file(
        proposal(origin.id), "work", "Its coordinator was switched off."
    )

    assert again == first
    assert [t.id for t in await two.tasks() if t.title == "Flaky upload test"] == [
        first
    ]
    assert [n.body for n in await two.notes(first)] == [
        "Its coordinator was switched off."
    ]

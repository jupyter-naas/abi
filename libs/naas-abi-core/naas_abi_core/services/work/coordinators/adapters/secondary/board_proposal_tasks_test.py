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

    async def add(self, project_id, archived=False, stage="in_progress", owner_id=None):
        task = await self._board.create(
            project_id, f"Task in {project_id}", stage=stage, owner_id=owner_id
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

    async def archive(self, task_id):
        family = [await self._board.task(task_id), *await self._board.subtasks(task_id)]
        await self._board._tasks.save_many(
            [
                dataclasses.replace(
                    task, stage="done", archived_at=T0, archived_by="you"
                )
                for task in family
            ]
        )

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
        return BoardProposalTasks(real, "o1")

    @pytest.fixture
    def board(self, real):
        return Harness(real)


async def test_the_parent_s_note_names_the_project_coordinator():
    board = task_board()
    origin = await board.create(1, "Origin", stage="review")
    parent = await board.create(
        1, "Parent", stage="review"
    )  # right of its go column: it goes back, with a note

    added = await BoardProposalTasks(board, "o1").subtask(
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
        await BoardProposalTasks(board, "o1").subtask(
            proposal(origin.id), parent.id, "Part of it."
        )

    assert await board.subtasks(parent.id) == []


async def test_a_subtask_whose_note_fails_is_still_made_and_given(monkeypatch):
    """once the subtask exists, its proposal is settled; a retry would add a second one."""
    from naas_abi_core.services.work.board.domain.models import InvalidTask

    board = task_board()
    origin = await board.create(1, "Origin", stage="review")
    parent = await board.create(1, "Parent", stage="review")
    tasks = BoardProposalTasks(board, "o1")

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
    tasks = BoardProposalTasks(board, "o1")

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
    assert (await board.task(first)).idempotency_key == idempotency_key("o1", 7)


async def test_another_proposal_from_the_same_origin_is_a_task_of_its_own():
    board = task_board()
    origin = await board.create(1, "Origin", stage="review")
    tasks = BoardProposalTasks(board, "o1")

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

    first, _ = await BoardProposalTasks(one, "o1").file(
        proposal(origin.id), "work", "Its coordinator was switched off."
    )
    again, _ = await BoardProposalTasks(two, "o1").file(
        proposal(origin.id), "work", "Its coordinator was switched off."
    )

    assert again == first
    assert [t.id for t in await two.tasks() if t.title == "Flaky upload test"] == [
        first
    ]
    assert [n.body for n in await two.notes(first)] == [
        "Its coordinator was switched off."
    ]


async def test_the_same_proposal_id_in_two_organisations_makes_two_tasks(work_store):
    """Proposal ids count per organisation: organisation o2's proposal 7 is not o1's, on a board that holds keys unique
    across every task."""
    board = TaskBoard(
        DocumentTaskRepository(work_store),
        DocumentTaskNoteRepository(work_store),
        Projects(),
        InMemoryArchiveRules(),
        InMemoryBoardSettings(),
        InMemoryWorkflowSource(),
        clock=lambda: T0,
    )
    origin = await board.create(1, "Origin", stage="review")
    parent = await board.create(1, "Parent", stage="review")

    ones, _ = await BoardProposalTasks(board, "o1").file(
        proposal(origin.id), "coordinator", "Filed in o1."
    )
    twos, _ = await BoardProposalTasks(board, "o2").file(
        proposal(origin.id), "coordinator", "Filed in o2."
    )
    subtask = await BoardProposalTasks(board, "o3").subtask(
        proposal(origin.id), parent.id, "Part of it."
    )

    assert len({ones, twos, subtask}) == 3
    assert [n.body for n in await board.notes(ones)] == ["Filed in o1."]
    assert [n.body for n in await board.notes(twos)] == ["Filed in o2."]
    assert (await board.task(twos)).idempotency_key == idempotency_key("o2", 7)


async def test_a_subtask_from_a_proposal_again_is_found_once_its_parent_moved_into_scoping():
    """The first add made the subtask, then its settle was cut and the parent moved into Scoping, which refuses adds:
    the repeat still gets the subtask, so the proposal settles."""
    board = task_board()
    origin = await board.create(1, "Origin", stage="review")
    parent = await board.create(1, "Parent", stage="ready")
    tasks = BoardProposalTasks(board, "o1")
    first = await tasks.subtask(proposal(origin.id), parent.id, "Part of it.")
    await board._tasks.save_many(
        [dataclasses.replace(await board.task(parent.id), stage="scoping")]
    )

    again = await tasks.subtask(proposal(origin.id), parent.id, "Part of it.")

    assert again == first
    assert [t.id for t in await board.subtasks(parent.id)] == [first]
    assert [(n.author, n.body) for n in await board.notes(first)] == [
        ("coordinator", "Part of it.")
    ]


async def test_a_proposal_s_key_on_another_parent_is_refused():
    board = task_board()
    origin = await board.create(1, "Origin", stage="review")
    one = await board.create(1, "Parent", stage="review")
    two = await board.create(1, "Other parent", stage="review")
    tasks = BoardProposalTasks(board, "o1")
    await tasks.subtask(proposal(origin.id), one.id, "Part of it.")

    with pytest.raises(ProposalRefused, match="another task"):
        await tasks.subtask(proposal(origin.id), two.id, "Part of it.")

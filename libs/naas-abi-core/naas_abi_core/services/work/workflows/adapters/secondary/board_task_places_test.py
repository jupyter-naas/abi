import dataclasses
from datetime import UTC, datetime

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
from naas_abi_core.services.work.board.domain.models import SubtaskDraft
from naas_abi_core.services.work.workflows.adapters.contracts.task_places_contract import (
    TaskPlacesContract,
)
from naas_abi_core.services.work.workflows.adapters.secondary.board_task_places import (
    BoardTaskPlaces,
)

pytestmark = pytest.mark.anyio


class Projects:
    async def ids(self):
        return [3, 4]

    async def exists(self, project_id):
        return True

    async def is_git(self, project_id):
        return True


def board_on(source, tasks=None) -> TaskBoard:
    return TaskBoard(
        tasks or InMemoryTaskRepository(),
        InMemoryTaskNoteRepository(),
        Projects(),
        InMemoryArchiveRules(),
        InMemoryBoardSettings(),
        source,
    )


class TestBoardTaskPlaces(TaskPlacesContract):
    @pytest.fixture
    def places(self):
        async def make():
            standard, subtasks = seeded()
            no_done = dataclasses.replace(
                standard,
                id=3,
                name="No Done",
                default=False,
                columns=tuple(c for c in standard.columns if c.id != "done"),
            )
            board = board_on(InMemoryWorkflowSource([standard, subtasks, no_done]))
            await board.create(3, "Fix login", stage="review")
            old = await board.create(3, "Old", stage="done")
            await board.archive(old.id)
            split = await board.create(4, "Split")
            await board.split(split.id, [SubtaskDraft("Part")])
            return BoardTaskPlaces(board)

        return make


async def test_a_task_whose_workflow_is_gone_is_placed_on_it_still():
    tasks = InMemoryTaskRepository()
    board = board_on(InMemoryWorkflowSource(), tasks)
    await tasks.add(
        3,
        "Orphan",
        "",
        (),
        "review",
        1.0,
        datetime(2026, 10, 14, tzinfo=UTC),
        workflow_id=9,
    )

    assert [
        (t.title, t.workflow_id, t.column) for t in await BoardTaskPlaces(board).tasks()
    ] == [("Orphan", 9, "review")]

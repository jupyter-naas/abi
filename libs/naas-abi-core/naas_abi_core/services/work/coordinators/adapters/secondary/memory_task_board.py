"""A task board in memory, for the tests of the adapters on `TaskBoard`: projects 1 and 2, on Standard and Standard
subtasks."""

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

SUBTASKS = 2  # Standard subtasks, as the in-memory workflows seed it


class Projects:
    async def ids(self) -> list[int]:
        return [1, 2]

    async def exists(self, project_id: int) -> bool:
        return project_id in (1, 2)

    async def is_git(self, project_id: int) -> bool:
        return True


def task_board() -> TaskBoard:
    return TaskBoard(
        InMemoryTaskRepository(),
        InMemoryTaskNoteRepository(),
        Projects(),
        InMemoryArchiveRules(),
        InMemoryBoardSettings(),
        InMemoryWorkflowSource(),
    )

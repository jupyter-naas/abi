import dataclasses
from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.task_progress_contract import (
    TaskProgressContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.board_task_progress import (
    BoardTaskProgress,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.memory_task_board import (
    SUBTASKS,
    task_board,
)

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)


class Harness:
    def __init__(self, board) -> None:
        self._board = board

    async def add(self, stage, archived=False, subtask=False):
        task = await self._board.create(
            1, f"In {stage}", stage=stage if not subtask else None
        )
        changes = {"stage": stage}
        if subtask:
            changes["workflow_id"] = SUBTASKS
        if archived:
            changes |= {"archived_at": T0, "archived_by": "you"}
        await self._board._tasks.save_many([dataclasses.replace(task, **changes)])
        return task.id

    async def move(self, task_id, stage):
        task = await self._board.task(task_id)
        await self._board._tasks.save_many([dataclasses.replace(task, stage=stage)])


class TestBoardTaskProgress(TaskProgressContract):
    @pytest.fixture
    def real(self):
        return task_board()

    @pytest.fixture
    def progress(self, real):
        return BoardTaskProgress(real)

    @pytest.fixture
    def board(self, real):
        return Harness(real)

import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.task_progress_contract import (
    TaskProgressContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_task_progress import (
    SUBTASKS,
    InMemoryTaskProgress,
)

pytestmark = pytest.mark.anyio


class Harness:
    def __init__(self, progress: InMemoryTaskProgress) -> None:
        self._progress = progress
        self._next = 1

    async def add(self, stage, archived=False, subtask=False):
        task_id, self._next = self._next, self._next + 1
        if not archived:
            self._progress.put(task_id, stage, *([SUBTASKS] if subtask else []))
        return task_id

    async def move(self, task_id, stage):
        self._progress.put(task_id, stage)


class TestInMemoryTaskProgress(TaskProgressContract):
    @pytest.fixture
    def progress(self):
        return InMemoryTaskProgress()

    @pytest.fixture
    def board(self, progress):
        return Harness(progress)


async def test_tasks_given_at_first_sit_on_standard_and_a_failure_can_be_set():
    progress = InMemoryTaskProgress({44: "review"})
    assert await progress.columns_left([44]) == {44: 3}

    progress.fails = OSError("disk")
    with pytest.raises(OSError):
        await progress.columns_left([44])

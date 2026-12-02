import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.quiet_tasks_contract import (
    QuietTasksContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_quiet_tasks import (
    STANDARD,
    SUBTASKS,
    InMemoryQuietTasks,
)
from naas_abi_core.services.work.coordinators.domain.quiet_models import QuietTask

pytestmark = pytest.mark.anyio


class Harness:
    def __init__(self, quiet: InMemoryQuietTasks) -> None:
        self._quiet = quiet
        self._next = 1

    async def add(
        self, project_id, stage, title="A task", archived=False, subtask_of=None
    ):
        task_id, self._next = self._next, self._next + 1
        if not archived:
            columns = SUBTASKS if subtask_of is not None else STANDARD
            self._quiet.put(
                QuietTask(task_id, project_id, title, stage, columns, subtask_of)
            )
        return task_id

    async def order(self, task_id, before_id):
        tasks = self._quiet._tasks
        moved = tasks.pop(task_id)
        ordered = {}
        for key, task in tasks.items():
            if key == before_id:
                ordered[task_id] = moved
            ordered[key] = task
        self._quiet._tasks = ordered


class TestInMemoryQuietTasks(QuietTasksContract):
    @pytest.fixture
    def quiet(self):
        return InMemoryQuietTasks()

    @pytest.fixture
    def board(self, quiet):
        return Harness(quiet)


async def test_reads_are_recorded_and_a_failure_can_be_set():
    quiet = InMemoryQuietTasks(QuietTask(1, 3, "Export", "ready", STANDARD))

    assert [t.id for t in (await quiet.tasks([3, 3]))[3]] == [1]
    quiet.fails = OSError("disk")
    with pytest.raises(OSError):
        await quiet.tasks([3])
    assert quiet.reads == [[3], [3]]

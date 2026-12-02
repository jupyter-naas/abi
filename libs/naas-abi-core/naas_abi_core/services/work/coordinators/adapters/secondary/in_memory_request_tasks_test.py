import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.request_tasks_contract import (
    RequestTasksContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_request_tasks import (
    InMemoryRequestTasks,
)

pytestmark = pytest.mark.anyio


class Harness:
    def __init__(self, tasks: InMemoryRequestTasks) -> None:
        self._tasks = tasks

    async def add(self, project_id=1, stage="review", archived=False, held=None):
        self._tasks.stays_held = held == "stays"
        return self._tasks.add(
            project_id, stage, archived, "Sent back 3 times." if held else None
        )

    async def notes(self, task_id):
        return self._tasks.notes.get(task_id, [])

    @property
    def landed(self):
        return self._tasks.landed

    def refuse_landing(self, why):
        self._tasks.refuse["land"] = why


class TestInMemoryRequestTasks(RequestTasksContract):
    @pytest.fixture
    def tasks(self):
        return InMemoryRequestTasks()

    @pytest.fixture
    def board(self, tasks):
        return Harness(tasks)

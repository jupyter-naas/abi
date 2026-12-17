import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.proposal_tasks_contract import (
    ProposalTasksContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_proposal_tasks import (
    InMemoryProposalTasks,
)

pytestmark = pytest.mark.anyio


class Harness:
    def __init__(self, tasks: InMemoryProposalTasks) -> None:
        self._tasks = tasks

    async def add(self, project_id, archived=False, stage="in_progress", owner_id=None):
        return self._tasks.add(project_id, archived, stage, owner_id)

    async def archive(self, task_id):
        self._tasks.archive(task_id)

    async def notes(self, task_id):
        return [(author, body) for author, body in self._tasks.tasks[task_id].notes]

    async def made(self, task_id):
        made = self._tasks.tasks[task_id]
        return {
            "title": made.title,
            "description": made.description,
            "stage": made.stage,
            "from_task_id": made.from_task_id,
            "parent_id": made.parent_id,
        }


class TestInMemoryProposalTasks(ProposalTasksContract):
    @pytest.fixture
    def tasks(self):
        return InMemoryProposalTasks()

    @pytest.fixture
    def board(self, tasks):
        return Harness(tasks)

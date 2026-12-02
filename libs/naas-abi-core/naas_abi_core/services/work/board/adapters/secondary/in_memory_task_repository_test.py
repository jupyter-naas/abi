import pytest

from naas_abi_core.services.work.board.adapters.contracts.task_repository_contract import (
    TaskRepositoryContract,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_task_repository import (
    InMemoryTaskRepository,
)

pytestmark = pytest.mark.anyio


class TestInMemoryTaskRepository(TaskRepositoryContract):
    @pytest.fixture
    def repository(self):
        return InMemoryTaskRepository()

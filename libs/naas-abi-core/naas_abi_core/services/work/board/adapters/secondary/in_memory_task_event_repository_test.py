import pytest

from naas_abi_core.services.work.board.adapters.contracts.task_event_repository_contract import (
    TaskEventRepositoryContract,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_task_event_repository import (
    InMemoryTaskEventRepository,
)

pytestmark = pytest.mark.anyio


class TestInMemoryTaskEventRepository(TaskEventRepositoryContract):
    @pytest.fixture
    def repository(self):
        return InMemoryTaskEventRepository()

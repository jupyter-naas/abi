import pytest

from naas_abi_core.services.work.board.adapters.contracts.task_file_repository_contract import (
    TaskFileRepositoryContract,
    UploadStagingContract,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_task_file_repository import (
    InMemoryTaskFileRepository,
)

pytestmark = pytest.mark.anyio


class TestInMemoryTaskFileRepository(TaskFileRepositoryContract, UploadStagingContract):
    @pytest.fixture
    def repository(self):
        return InMemoryTaskFileRepository()

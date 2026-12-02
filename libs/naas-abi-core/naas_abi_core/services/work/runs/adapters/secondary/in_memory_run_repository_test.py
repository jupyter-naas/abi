import pytest

from naas_abi_core.services.work.runs.adapters.contracts.run_repository_contract import (
    RunRepositoryContract,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_run_repository import (
    InMemoryRunRepository,
)

pytestmark = pytest.mark.anyio


class TestInMemoryRunRepository(RunRepositoryContract):
    @pytest.fixture
    def repository(self):
        return InMemoryRunRepository()

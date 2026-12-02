import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.coordinator_threads_contract import (
    CoordinatorThreadsContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_coordinator_threads import (
    InMemoryCoordinatorThreads,
)

pytestmark = pytest.mark.anyio


class TestInMemoryCoordinatorThreads(CoordinatorThreadsContract):
    @pytest.fixture
    def threads(self):
        return InMemoryCoordinatorThreads()

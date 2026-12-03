import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.coordinator_requests_contract import (
    CoordinatorRequestsContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_coordinator_requests import (
    InMemoryCoordinatorRequests,
)

pytestmark = pytest.mark.anyio


class TestInMemoryCoordinatorRequests(CoordinatorRequestsContract):
    @pytest.fixture
    def store(self):
        return InMemoryCoordinatorRequests()

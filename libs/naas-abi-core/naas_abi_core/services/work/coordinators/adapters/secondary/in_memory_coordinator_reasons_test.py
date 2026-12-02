import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.coordinator_reasons_contract import (
    CoordinatorReasonsContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_coordinator_reasons import (
    InMemoryCoordinatorReasons,
)

pytestmark = pytest.mark.anyio


class TestInMemoryCoordinatorReasons(CoordinatorReasonsContract):
    @pytest.fixture
    def reasons(self):
        return InMemoryCoordinatorReasons()

import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.coordinator_sessions_contract import (
    CoordinatorSessionsContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_coordinator_sessions import (
    InMemoryCoordinatorSessions,
)

pytestmark = pytest.mark.anyio


class TestInMemoryCoordinatorSessions(CoordinatorSessionsContract):
    @pytest.fixture
    def sessions(self):
        return InMemoryCoordinatorSessions()

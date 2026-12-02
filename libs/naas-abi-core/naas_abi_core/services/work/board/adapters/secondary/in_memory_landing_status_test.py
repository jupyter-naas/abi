import pytest

from naas_abi_core.services.work.board.adapters.contracts.landing_status_contract import (
    LandingStatusContract,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_landing_status import (
    InMemoryLandingStatus,
)

pytestmark = pytest.mark.anyio


class TestInMemoryLandingStatus(LandingStatusContract):
    @pytest.fixture
    def harness(self):
        status = InMemoryLandingStatus()
        status.status = status  # it is its own harness
        return status

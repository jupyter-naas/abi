import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.routed_waits_contract import (
    RoutedWaitsContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_routed_waits import (
    InMemoryRoutedWaits,
)

pytestmark = pytest.mark.anyio


class TestInMemoryRoutedWaits(RoutedWaitsContract):
    @pytest.fixture
    def routed(self):
        return InMemoryRoutedWaits()

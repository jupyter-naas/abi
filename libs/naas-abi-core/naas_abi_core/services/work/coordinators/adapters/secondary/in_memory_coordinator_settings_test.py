import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.coordinator_settings_contract import (
    CoordinatorSettingsContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_coordinator_settings import (
    InMemoryCoordinatorSettings,
)

pytestmark = pytest.mark.anyio


class TestInMemoryCoordinatorSettings(CoordinatorSettingsContract):
    @pytest.fixture
    def store(self):
        return InMemoryCoordinatorSettings()

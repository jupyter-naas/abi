import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.coordinator_models_contract import (
    CoordinatorModelsContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_coordinator_models import (
    InMemoryCoordinatorModels,
)

pytestmark = pytest.mark.anyio


class TestInMemoryCoordinatorModels(CoordinatorModelsContract):
    @pytest.fixture
    def make(self):
        return lambda offered=(): InMemoryCoordinatorModels(offered)

import pytest

from naas_abi_core.services.work.runs.adapters.contracts.offered_models_contract import (
    OfferedModelsContract,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_offered_models import (
    InMemoryOfferedModels,
)

pytestmark = pytest.mark.anyio


class TestInMemoryOfferedModels(OfferedModelsContract):
    @pytest.fixture
    def offered(self):
        return InMemoryOfferedModels

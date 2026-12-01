import pytest

from naas_abi_core.services.work.runs.adapters.contracts.landing_repository_contract import (
    LandingRepositoryContract,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_landing_repository import (
    InMemoryLandingRepository,
)

pytestmark = pytest.mark.anyio


class TestInMemoryLandingRepository(LandingRepositoryContract):
    @pytest.fixture
    def repository(self):
        return InMemoryLandingRepository()

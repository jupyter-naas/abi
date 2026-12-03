import pytest

from naas_abi_core.services.work.runs.adapters.contracts.brief_repository_contract import (
    BriefRepositoryContract,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_brief_repository import (
    InMemoryBriefRepository,
)

pytestmark = pytest.mark.anyio


class TestInMemoryBriefRepository(BriefRepositoryContract):
    @pytest.fixture
    def repository(self):
        return InMemoryBriefRepository()

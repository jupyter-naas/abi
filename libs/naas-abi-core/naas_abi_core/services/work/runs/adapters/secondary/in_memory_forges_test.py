import pytest

from naas_abi_core.services.work.runs.adapters.contracts.forges_contract import (
    ForgesContract,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_forges import (
    REPO,
    InMemoryForges,
)
from naas_abi_core.services.work.runs.domain.models import ForgeInfo

pytestmark = pytest.mark.anyio


class TestInMemoryForges(ForgesContract):
    @pytest.fixture
    def world(self):
        return InMemoryForges()

    @pytest.fixture
    def forges(self, world):
        return world

    @pytest.fixture
    def repo(self):
        return ForgeInfo(REPO)

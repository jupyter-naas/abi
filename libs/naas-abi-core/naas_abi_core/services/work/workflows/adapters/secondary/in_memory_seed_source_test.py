import pytest

from naas_abi_core.services.work.workflows.adapters.contracts.seed_source_contract import (
    SeedSourceContract,
)
from naas_abi_core.services.work.workflows.adapters.secondary.in_memory_seed_source import (
    InMemorySeedSource,
)
from naas_abi_core.services.work.workflows.domain.models import SeedData

pytestmark = pytest.mark.anyio


class TestInMemorySeedSource(SeedSourceContract):
    @pytest.fixture
    def source(self):
        async def make(recipes, limit, off):
            turned_off = {
                project_id: frozenset(columns) for project_id, columns in off.items()
            }
            return InMemorySeedSource(
                SeedData(recipes, 5 if limit is None else limit, turned_off)
            )

        return make

import pytest

from naas_abi_core.services.work.needs_you.adapters.contracts.needs_you_store_contract import (
    NeedsYouStoreContract,
)
from naas_abi_core.services.work.needs_you.adapters.secondary.in_memory_needs_you_store import (
    InMemoryNeedsYouStore,
)

pytestmark = pytest.mark.anyio


class TestInMemoryNeedsYouStore(NeedsYouStoreContract):
    @pytest.fixture
    def store(self):
        return InMemoryNeedsYouStore()

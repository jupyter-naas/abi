import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.proposal_store_contract import (
    ProposalStoreContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_proposal_store import (
    InMemoryProposalStore,
)

pytestmark = pytest.mark.anyio


class TestInMemoryProposalStore(ProposalStoreContract):
    @pytest.fixture
    def store(self):
        return InMemoryProposalStore()

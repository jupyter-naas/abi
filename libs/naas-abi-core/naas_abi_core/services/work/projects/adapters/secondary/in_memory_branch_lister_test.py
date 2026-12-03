import pytest

from naas_abi_core.services.work.projects.adapters.contracts.branch_lister_contract import (
    PROJECT,
    BranchListerContract,
)
from naas_abi_core.services.work.projects.adapters.secondary.in_memory_branch_lister import (
    InMemoryBranchLister,
)

pytestmark = pytest.mark.anyio


class TestInMemoryBranchLister(BranchListerContract):
    @pytest.fixture
    def lister(self):
        async def make(branches, answers=True, failing=None):
            return InMemoryBranchLister(
                {} if branches is None else {PROJECT.id: branches},
                unreachable=() if answers else (PROJECT.id,),
                failing={PROJECT.id: failing} if failing else None,
            )

        return make

import pytest

from naas_abi_core.services.work.projects.adapters.contracts.branch_lister_contract import (
    BRANCHES,
    PROJECT,
    BranchListerContract,
)
from naas_abi_core.services.work.projects.adapters.secondary.in_memory_branch_lister import (
    InMemoryBranchLister,
)
from naas_abi_core.services.work.projects.domain.models import BranchesUnavailable

pytestmark = pytest.mark.anyio


class TestInMemoryBranchLister(BranchListerContract):
    @pytest.fixture
    def lister(self):
        async def make(branches, answers=True):
            return InMemoryBranchLister(
                {} if branches is None else {PROJECT.id: branches},
                unreachable=() if answers else (PROJECT.id,),
            )

        return make


async def test_a_fetch_that_fails_says_why_and_the_branches_still_list():
    adapter = InMemoryBranchLister(
        {PROJECT.id: BRANCHES}, failing={PROJECT.id: "origin can't be reached."}
    )

    with pytest.raises(BranchesUnavailable, match="origin can't be reached"):
        await adapter.fetch(PROJECT)
    assert await adapter.branches(PROJECT) == BRANCHES

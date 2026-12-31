import pytest

from naas_abi_core.services.work.protection.adapters.contracts.landing_branches_contract import (
    LandingBranchesContract,
)
from naas_abi_core.services.work.protection.adapters.secondary.in_memory_landing_branches import (
    InMemoryLandingBranches,
)

pytestmark = pytest.mark.anyio


class TestInMemoryLandingBranches(LandingBranchesContract):
    @pytest.fixture
    def records(self):
        return InMemoryLandingBranches()

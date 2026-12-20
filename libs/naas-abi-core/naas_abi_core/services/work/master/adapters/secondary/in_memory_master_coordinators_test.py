import pytest

from naas_abi_core.services.work.master.adapters.contracts.master_coordinators_contract import (
    MasterCoordinatorsContract,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_master_coordinators import (
    InMemoryMasterCoordinators,
)

pytestmark = pytest.mark.anyio


class TestInMemoryMasterCoordinators(MasterCoordinatorsContract):
    @pytest.fixture
    def coordinators(self):
        return InMemoryMasterCoordinators(
            {
                "organisation": ("Organisation coordinator", True),
                "workspace:acme": ("Coordinator · acme", True),
                "acme/web": ("Coordinator · acme/web", True),
                "acme/api": ("Coordinator · acme/api", False),
            },
            person="ann",
        )

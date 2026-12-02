import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.coordinator_launcher_contract import (
    CoordinatorLauncherContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_coordinator_launcher import (
    InMemoryCoordinatorLauncher,
)

pytestmark = pytest.mark.anyio


class TestInMemoryCoordinatorLauncher(CoordinatorLauncherContract):
    @pytest.fixture
    def make(self):
        def make(answers: bool = True) -> InMemoryCoordinatorLauncher:
            launcher = InMemoryCoordinatorLauncher()
            launcher.answers = answers
            return launcher

        return make

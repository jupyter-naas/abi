import pytest

from naas_abi_core.services.work.master.adapters.contracts.master_settings_contract import (
    MasterSettingsContract,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_master_settings import (
    InMemoryMasterSettings,
)

pytestmark = pytest.mark.anyio


class TestInMemoryMasterSettings(MasterSettingsContract):
    @pytest.fixture
    def settings(self):
        return InMemoryMasterSettings()

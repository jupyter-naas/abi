import pytest

from naas_abi_core.services.work.master.adapters.contracts.master_sessions_contract import (
    MasterSessionsContract,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_master_sessions import (
    InMemoryMasterSessions,
)

pytestmark = pytest.mark.anyio


class TestInMemoryMasterSessions(MasterSessionsContract):
    @pytest.fixture
    def sessions(self):
        return InMemoryMasterSessions()

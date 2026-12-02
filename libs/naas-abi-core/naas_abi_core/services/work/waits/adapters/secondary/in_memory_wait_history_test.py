import pytest

from naas_abi_core.services.work.waits.adapters.contracts.wait_history_contract import (
    WaitHistoryContract,
)
from naas_abi_core.services.work.waits.adapters.secondary.in_memory_wait_history import (
    InMemoryWaitHistory,
)

pytestmark = pytest.mark.anyio


class TestInMemoryWaitHistory(WaitHistoryContract):
    @pytest.fixture
    def history(self):
        return InMemoryWaitHistory()

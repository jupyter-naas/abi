import pytest

from naas_abi_core.services.work.master.adapters.contracts.request_log_contract import (
    RequestLogContract,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_request_log import (
    InMemoryRequestLog,
)

pytestmark = pytest.mark.anyio


class TestInMemoryRequestLog(RequestLogContract):
    @pytest.fixture
    def requests(self):
        return InMemoryRequestLog()

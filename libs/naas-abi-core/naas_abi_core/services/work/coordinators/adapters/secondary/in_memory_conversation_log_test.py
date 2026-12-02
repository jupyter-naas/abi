import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.conversation_log_contract import (
    ConversationLogContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_conversation_log import (
    InMemoryConversationLog,
)

pytestmark = pytest.mark.anyio


class TestInMemoryConversationLog(ConversationLogContract):
    @pytest.fixture
    def log(self):
        return InMemoryConversationLog()

import pytest

from naas_abi_core.services.work.board.adapters.contracts.agent_task_link_contract import (
    AgentTaskLinkContract,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_agent_task_link import (
    InMemoryAgentTaskLink,
)

pytestmark = pytest.mark.anyio


class TestInMemoryAgentTaskLink(AgentTaskLinkContract):
    @pytest.fixture
    def link(self):
        return InMemoryAgentTaskLink()

    @pytest.fixture
    def server_link(self, link):
        return link

    @pytest.fixture
    def client_factory(self, link):
        async def factory(session_id):
            return link.client(session_id)

        return factory

import pytest

from naas_abi_core.services.work.board.adapters.contracts.task_links_contract import (
    TaskLinksContract,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_task_links import (
    InMemoryTaskLinks,
)

pytestmark = pytest.mark.anyio


class TestInMemoryTaskLinks(TaskLinksContract):
    @pytest.fixture
    def links(self):
        return InMemoryTaskLinks()

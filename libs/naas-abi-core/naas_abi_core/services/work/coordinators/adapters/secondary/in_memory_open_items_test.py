import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.open_items_contract import (
    OpenItemsContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_open_items import (
    InMemoryOpenItems,
)
from naas_abi_core.services.work.coordinators.domain.models import project_key

pytestmark = pytest.mark.anyio


class TestInMemoryOpenItems(OpenItemsContract):
    @pytest.fixture
    def items(self):
        return InMemoryOpenItems()


async def test_a_coordinator_has_the_items_it_was_given():
    key = project_key(3, "ann")

    assert await InMemoryOpenItems({key: 2}).count(key) == 2

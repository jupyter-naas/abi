import pytest

from naas_abi_core.services.work.master.adapters.contracts.master_events_contract import (
    ACME,
    MasterEventsContract,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_master_events import (
    InMemoryMasterEvents,
)
from naas_abi_core.services.work.master.domain.models import MasterEvent, MasterLife

pytestmark = pytest.mark.anyio


class TestInMemoryMasterEvents(MasterEventsContract):
    @pytest.fixture
    def events(self):
        return InMemoryMasterEvents()


async def test_it_keeps_what_it_is_told_in_order():
    events = InMemoryMasterEvents()
    told = [
        MasterEvent(ACME, "Coordinator · acme", 12, MasterLife.STARTING),
        MasterEvent(ACME, "Coordinator · acme", 12, MasterLife.STARTED),
    ]

    for event in told:
        await events.told(event)

    assert events.events == told

import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.coordinator_masters_contract import (
    WEB,
    CoordinatorMastersContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_coordinator_masters import (
    InMemoryCoordinatorMasters,
)

pytestmark = pytest.mark.anyio


class TestInMemoryCoordinatorMasters(CoordinatorMastersContract):
    @pytest.fixture
    def masters(self):
        return InMemoryCoordinatorMasters()

    @pytest.fixture
    def make_live(self, masters):
        async def make_live(key):
            masters.run(key)

        return make_live

    @pytest.fixture
    def typed(self, masters):
        return lambda key: [text for k, text in masters.told if k == key]

    @pytest.fixture
    def refusing(self):
        masters = InMemoryCoordinatorMasters()
        masters.refusal = "Choose the Master's project in Settings first."
        return masters


async def test_end_says_how_it_ended():
    masters = InMemoryCoordinatorMasters()
    await masters.start(WEB, 12, "Why.")
    masters.run(WEB.key)

    ended = masters.end(WEB.key, "finished", "Fixed.")

    assert (ended.live, ended.running, ended.ended, ended.outcome) == (
        False,
        False,
        "finished",
        "Fixed.",
    )
    assert masters.started == [(WEB.key, 12, "Why.")]

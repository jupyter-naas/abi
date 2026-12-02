import pytest

from naas_abi_core.services.work.board.adapters.contracts.landings_contract import (
    LANDABLE,
    LANDED,
    LANDER,
    LandingsContract,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_landings import (
    InMemoryLandings,
)

pytestmark = pytest.mark.anyio


class TestInMemoryLandings(LandingsContract):
    @pytest.fixture
    def harness(self):
        landings = InMemoryLandings(
            {LANDABLE, LANDED}, {LANDED: "It has landed already."}
        )
        landings.landings = landings  # it is its own harness
        return landings


async def test_it_remembers_which_agent_asked():
    landings = InMemoryLandings({LANDABLE})

    await landings.land(LANDABLE, LANDER)

    assert landings.asked == [(LANDABLE, LANDER)]

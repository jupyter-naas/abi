"""Generic tests every Landings adapter must pass. Subclass and provide a `harness` fixture implementing
`LandingsHarness`."""

from typing import Protocol

import pytest

from naas_abi_core.services.work.board.domain.models import (
    AgentLink,
    InvalidTask,
    TaskNotFound,
)
from naas_abi_core.services.work.board.ports import Landings

LANDABLE = 12  # in Done, its landing failed: it can land again
LANDED = 7  # in Done, landed already
UNKNOWN = 99
LANDER = AgentLink("box:w8:p1")  # the landing agent the work service started on task 12


class LandingsHarness(Protocol):
    landings: Landings

    async def landed(self) -> list[int]:
        """The tasks whose branch landed once their landing finished."""


class LandingsContract:
    async def test_the_landing_agent_lands_its_task_again(
        self, harness: LandingsHarness
    ):
        await harness.landings.land(LANDABLE, LANDER)

        assert await harness.landed() == [LANDABLE]

    async def test_a_landing_that_can_t_happen_says_why(self, harness: LandingsHarness):
        with pytest.raises(InvalidTask, match="It has landed already."):
            await harness.landings.land(LANDED, LANDER)

        assert await harness.landed() == []

    async def test_an_unknown_task_is_not_found(self, harness: LandingsHarness):
        with pytest.raises(TaskNotFound):
            await harness.landings.land(UNKNOWN, LANDER)

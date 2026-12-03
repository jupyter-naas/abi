import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.coordinator_board_contract import (
    CoordinatorBoardContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_coordinator_board import (
    InMemoryCoordinatorBoard,
)

pytestmark = pytest.mark.anyio


class TestInMemoryCoordinatorBoard(CoordinatorBoardContract):
    @pytest.fixture
    def board_with(self):
        async def make(tasks, sessions, waits, archived):
            return InMemoryCoordinatorBoard(tasks, sessions, waits, archived)

        return make

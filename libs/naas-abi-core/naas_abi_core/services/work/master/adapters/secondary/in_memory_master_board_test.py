import pytest

from naas_abi_core.services.work.master.adapters.contracts.master_board_contract import (
    MasterBoardContract,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_master_board import (
    InMemoryMasterBoard,
)

pytestmark = pytest.mark.anyio


class TestInMemoryMasterBoard(MasterBoardContract):
    @pytest.fixture
    def make(self):
        return InMemoryMasterBoard

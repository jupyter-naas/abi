import pytest

from naas_abi_core.services.work.board.adapters.contracts.board_settings_contract import (
    BoardSettingsContract,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_board_settings import (
    InMemoryBoardSettings,
)

pytestmark = pytest.mark.anyio


class TestInMemoryBoardSettings(BoardSettingsContract):
    @pytest.fixture
    def settings(self):
        return InMemoryBoardSettings()

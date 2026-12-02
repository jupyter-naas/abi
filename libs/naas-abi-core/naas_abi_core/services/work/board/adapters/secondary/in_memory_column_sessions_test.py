import pytest

from naas_abi_core.services.work.board.adapters.contracts.column_sessions_contract import (
    ColumnSessionsContract,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_column_sessions import (
    InMemoryColumnSessions,
)

pytestmark = pytest.mark.anyio


class TestInMemoryColumnSessions(ColumnSessionsContract):
    @pytest.fixture
    def sessions(self):
        return InMemoryColumnSessions()

    @pytest.fixture
    def given(self, sessions):
        async def given(task, agent, column, at, how):
            if how != "linked":
                sessions.record(task.id, agent, column, at, how == "live")

        return given

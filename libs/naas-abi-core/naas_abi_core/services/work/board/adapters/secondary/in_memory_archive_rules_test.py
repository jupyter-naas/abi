import pytest

from naas_abi_core.services.work.board.adapters.contracts.archive_rules_contract import (
    ArchiveRulesContract,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_archive_rules import (
    InMemoryArchiveRules,
)

pytestmark = pytest.mark.anyio


class TestInMemoryArchiveRules(ArchiveRulesContract):
    @pytest.fixture
    def rules(self):
        return InMemoryArchiveRules()

    @pytest.fixture
    def given(self, rules):
        async def given(task_id, landing):
            rules.set(task_id, landing)

        return given

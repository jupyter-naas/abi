import pytest

from naas_abi_core.services.work.board.adapters.contracts.target_rules_contract import (
    TargetRulesContract,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_target_rules import (
    InMemoryTargetRules,
)

pytestmark = pytest.mark.anyio


class TestInMemoryTargetRules(TargetRulesContract):
    @pytest.fixture
    def rules(self):
        return InMemoryTargetRules()

    @pytest.fixture
    def given(self, rules):
        async def given(task_id, build):
            rules.set(task_id, build)

        return given

    @pytest.fixture
    def given_landing(self, rules):
        async def given_landing(task_id, landing):
            rules.set_landing(task_id, landing)

        return given_landing

    @pytest.fixture
    def given_built(self, rules):
        async def given_built(task_id, how):
            rules.set_built(
                task_id,
                f"work/{task_id}-t" if how == "own" else None,
                shared=how == "shared",
            )

        return given_built

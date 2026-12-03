import pytest

from naas_abi_core.services.work.master.adapters.contracts.master_models_contract import (
    MasterModelsContract,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_master_models import (
    InMemoryMasterModels,
)
from naas_abi_core.services.work.master.domain.models import InvalidRequest

pytestmark = pytest.mark.anyio


class TestInMemoryMasterModels(MasterModelsContract):
    @pytest.fixture
    def make(self):
        return lambda offered=(): InMemoryMasterModels(
            by_workspace={"w1": set(offered)}
        )


async def test_each_workspace_offers_its_own_models_and_none_means_any():
    models = InMemoryMasterModels(
        by_workspace={"w1": {("claude", "opus")}, "w2": {("codex", "gpt-5.5")}}
    )

    with pytest.raises(InvalidRequest):
        await models.check_recipe("codex", "gpt-5.5", None, "w1")
    assert await models.check_recipe("codex", "gpt-5.5", None, None) == (
        "codex",
        "gpt-5.5",
        None,
    )

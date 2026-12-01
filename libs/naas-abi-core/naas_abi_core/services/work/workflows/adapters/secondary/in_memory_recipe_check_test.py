import pytest

from naas_abi_core.services.work.workflows.adapters.contracts.recipe_check_contract import (
    LISTED,
    RecipeCheckContract,
)
from naas_abi_core.services.work.workflows.adapters.secondary.in_memory_recipe_check import (
    InMemoryRecipeCheck,
)

pytestmark = pytest.mark.anyio


class TestInMemoryRecipeCheck(RecipeCheckContract):
    @pytest.fixture
    def check(self):
        return InMemoryRecipeCheck({LISTED})

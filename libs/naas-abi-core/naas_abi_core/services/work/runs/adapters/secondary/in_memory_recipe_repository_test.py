import pytest

from naas_abi_core.services.work.runs.adapters.contracts.recipe_repository_contract import (
    RecipeRepositoryContract,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_recipe_repository import (
    InMemoryRecipeRepository,
)

pytestmark = pytest.mark.anyio


class TestInMemoryRecipeRepository(RecipeRepositoryContract):
    @pytest.fixture
    def repository(self):
        shared = InMemoryRecipeRepository()

        async def make():
            return shared

        return make

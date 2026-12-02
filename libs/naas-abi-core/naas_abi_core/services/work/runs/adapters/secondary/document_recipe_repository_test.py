import pytest

from naas_abi_core.services.work.runs.adapters.contracts.recipe_repository_contract import (
    REVIEW,
    RecipeRepositoryContract,
)
from naas_abi_core.services.work.runs.adapters.secondary.document_recipe_repository import (
    RECIPES,
    DocumentRecipeRepository,
)
from naas_abi_core.services.work.runs.domain.models import OverrideMode, StageOverride

pytestmark = pytest.mark.anyio


class TestDocumentRecipeRepository(RecipeRepositoryContract):
    @pytest.fixture
    def repository(self, work_store):
        async def make():
            return DocumentRecipeRepository(work_store)

        return make


async def test_a_project_s_recipes_are_one_document_in_its_partition(work_store):
    repository = DocumentRecipeRepository(work_store)

    await repository.save_override(
        10, "review", StageOverride(OverrideMode.CUSTOM, REVIEW)
    )

    [stored] = await work_store.all(RECIPES)
    raw = work_store.documents.get(RECIPES.name, stored.id).data
    assert (stored.id, raw["project"], raw["_partition"], raw["_schema"]) == (
        "10",
        10,
        "project:10",
        1,
    )

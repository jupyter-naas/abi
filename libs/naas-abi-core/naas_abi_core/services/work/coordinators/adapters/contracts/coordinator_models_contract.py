"""Generic tests every CoordinatorModels adapter must pass.

Provide a `make` fixture: `make(offered=())` builds the adapter on a workspace whose offer lists the models in `offered`,
each `(provider, model)`."""

import pytest

from naas_abi_core.services.work.coordinators.domain.models import (
    InvalidRequest,
    Recipe,
)


class CoordinatorModelsContract:
    async def test_a_recipe_comes_back_as_the_work_service_keeps_it(self, make):
        models = make(offered=[("claude", "opus")])

        assert await models.check_recipe(
            Recipe(" claude ", " opus ", "high")
        ) == Recipe("claude", "opus", "high")
        assert await models.check_recipe(Recipe("codex", "", "")) == Recipe(
            "codex", None, None
        )

    @pytest.mark.parametrize(
        "recipe",
        [
            Recipe("gemini"),
            Recipe("claude", None, "extreme"),
            Recipe("claude", "sonnet"),
            Recipe("cursor", None, "high"),
            Recipe("claude", "-rf"),
        ],
    )
    async def test_a_recipe_the_offer_or_the_work_service_can_t_run_is_refused(
        self, make, recipe
    ):
        models = make(offered=[("claude", "opus")])

        with pytest.raises(InvalidRequest):
            await models.check_recipe(recipe)

    async def test_providers_have_their_label(self, make):
        assert make().label("claude") == "Claude"

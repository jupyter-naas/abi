"""Generic tests every MasterModels adapter must pass.

Provide a `make` fixture: `make(offered=())` builds the adapter on workspace w1, whose offer lists the models in
`offered`, each `(provider, model)`."""

import pytest

from naas_abi_core.services.work.master.domain.models import InvalidRequest


class MasterModelsContract:
    async def test_a_recipe_comes_back_as_the_work_service_keeps_it(self, make):
        models = make(offered=[("claude", "opus")])

        assert await models.check_recipe(" claude ", " opus ", "high", "w1") == (
            "claude",
            "opus",
            "high",
        )
        assert await models.check_recipe("codex", "", "", "w1") == ("codex", None, None)

    @pytest.mark.parametrize(
        "recipe",
        [
            ("gemini", None, None),
            ("claude", None, "extreme"),
            ("claude", "sonnet", None),
            ("cursor", None, "high"),
            ("claude", "-rf", None),
        ],
    )
    async def test_a_recipe_the_offer_or_the_work_service_can_t_run_is_refused(
        self, make, recipe
    ):
        models = make(offered=[("claude", "opus")])

        with pytest.raises(InvalidRequest):
            await models.check_recipe(*recipe, "w1")

    async def test_providers_have_their_label(self, make):
        assert make().label("claude") == "Claude"

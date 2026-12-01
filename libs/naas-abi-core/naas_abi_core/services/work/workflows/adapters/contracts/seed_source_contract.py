"""Generic tests every SeedSource adapter must pass. Subclass and provide a `source` fixture: an async function taking
the saved global recipes by column, the saved send-back limit (None: never saved) and the columns each project turned
the agent off in, and returning the adapter."""

from naas_abi_core.services.work.workflows.domain.models import Recipe

REVIEW = Recipe("codex", "gpt-6.1-sol", "high", "Be terse.")


class SeedSourceContract:
    async def test_the_saved_recipes_send_back_limit_and_columns_turned_off(
        self, source
    ):
        data = await (
            await source(
                {"review": REVIEW, "done": Recipe("cursor")},
                3,
                {10: {"security"}, 11: {"review", "qa"}},
            )
        ).seed_data()

        assert (data.recipes["review"], data.recipes["done"]) == (
            REVIEW,
            Recipe("cursor"),
        )
        assert data.send_back_limit == 3
        assert data.turned_off == {
            10: frozenset({"security"}),
            11: frozenset({"review", "qa"}),
        }

    async def test_with_nothing_saved_the_limit_is_five_and_nothing_is_off(
        self, source
    ):
        data = await (await source({}, None, {})).seed_data()

        assert (data.send_back_limit, data.turned_off) == (5, {})
        assert all(recipe.provider for recipe in data.recipes.values())

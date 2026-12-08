"""Generic tests every RecipeCheck adapter must pass. Subclass and provide a `check` fixture whose harnesses listed
`LISTED` and nothing else."""

import pytest

from naas_abi_core.services.work.workflows.domain.models import InvalidWorkflow, Recipe

LISTED = ("claude", "claude-opus-5-5")


class RecipeCheckContract:
    async def test_a_recipe_comes_back_trimmed(self, check):
        assert await check.check(
            Recipe(" claude ", " claude-opus-5-5 ", "high", "  Be terse.\n")
        ) == Recipe("claude", "claude-opus-5-5", "high", "Be terse.")
        assert await check.check(Recipe("codex", " ", "", "")) == Recipe("codex")

    async def test_an_unknown_provider_is_refused(self, check):
        with pytest.raises(InvalidWorkflow, match="Unknown provider 'gemini'"):
            await check.check(Recipe("gemini"))

    async def test_prompts_are_limited_to_ten_thousand_characters(self, check):
        assert (
            await check.check(Recipe("claude", prompt="x" * 10_000))
        ).prompt == "x" * 10_000
        with pytest.raises(InvalidWorkflow, match="10000 characters"):
            await check.check(Recipe("claude", prompt="x" * 10_001))

    async def test_a_newly_chosen_model_must_be_one_a_harness_listed(self, check):
        with pytest.raises(InvalidWorkflow, match="'claude-gone'"):
            await check.check(Recipe("claude", "claude-gone"))
        with pytest.raises(InvalidWorkflow, match="'claude-gone'"):
            await check.check(
                Recipe("claude", "claude-gone"),
                saved=Recipe("claude", "claude-opus-5-5"),
            )

    async def test_the_model_already_saved_is_not_checked_again(self, check):
        saved = Recipe("claude", "claude-gone", None, "Old prompt.")

        assert await check.check(
            Recipe("claude", "claude-gone", None, "New prompt."), saved
        ) == Recipe("claude", "claude-gone", None, "New prompt.")
        with pytest.raises(InvalidWorkflow):
            await check.check(Recipe("codex", "claude-gone"), saved)

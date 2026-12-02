"""Generic tests every RecipeRepository adapter must pass. Subclass and provide a `repository` fixture: an async
function that returns an adapter; two calls in one test give two adapters on the same storage, as two processes would
have."""

import asyncio

from naas_abi_core.services.work.runs.domain.models import (
    OverrideMode,
    StageOverride,
    StageRecipe,
)

REVIEW = StageRecipe(
    "codex", "gpt-6.1-sol", "high", "Use the code-review skill.\nBe terse."
)
SECURITY = StageRecipe("claude", None, None, "")


class RecipeRepositoryContract:
    async def test_a_project_has_no_override_until_it_saves_one(self, repository):
        assert await (await repository()).overrides(10) == {}

    async def test_projects_use_their_own_recipe_for_an_agent_and_saving_again_replaces_it(
        self, repository
    ):
        adapter = await repository()
        await adapter.save_override(
            10, "review", StageOverride(OverrideMode.CUSTOM, SECURITY)
        )
        await adapter.save_override(
            10, "review", StageOverride(OverrideMode.CUSTOM, REVIEW)
        )
        await adapter.save_override(
            10, "build", StageOverride(OverrideMode.CUSTOM, SECURITY)
        )
        await adapter.save_override(
            20, "perf", StageOverride(OverrideMode.CUSTOM, SECURITY)
        )

        assert await adapter.overrides(10) == {
            "review": StageOverride(OverrideMode.CUSTOM, REVIEW),
            "build": StageOverride(OverrideMode.CUSTOM, SECURITY),
        }
        assert await adapter.overrides(20) == {
            "perf": StageOverride(OverrideMode.CUSTOM, SECURITY)
        }

    async def test_inheriting_forgets_the_project_s_override(self, repository):
        adapter = await repository()
        await adapter.save_override(
            10, "review", StageOverride(OverrideMode.CUSTOM, REVIEW)
        )

        await adapter.save_override(10, "review", StageOverride(OverrideMode.INHERIT))
        await adapter.save_override(30, "review", StageOverride(OverrideMode.INHERIT))

        assert (await adapter.overrides(10), await adapter.overrides(30)) == ({}, {})

    async def test_two_saves_at_once_both_keep_their_change(self, repository):
        first, second = await repository(), await repository()

        await asyncio.gather(
            first.save_override(
                10, "review", StageOverride(OverrideMode.CUSTOM, REVIEW)
            ),
            second.save_override(
                10, "build", StageOverride(OverrideMode.CUSTOM, SECURITY)
            ),
        )

        assert await first.overrides(10) == {
            "review": StageOverride(OverrideMode.CUSTOM, REVIEW),
            "build": StageOverride(OverrideMode.CUSTOM, SECURITY),
        }

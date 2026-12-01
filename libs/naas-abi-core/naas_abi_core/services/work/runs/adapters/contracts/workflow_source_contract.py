"""Generic tests every runs WorkflowSource adapter must pass. Subclass and provide a `source` fixture: an async function
that arranges Standard and Standard subtasks as seeded, with today's recipes, and returns the adapter with their ids."""

import pytest

from naas_abi_core.services.work.runs.domain.models import (
    By,
    Edge,
    Role,
    StageAgent,
    StageRecipe,
    Start,
)

REVIEW = StageRecipe("claude", None, "high", "Use the code-review skill.")


class WorkflowSourceContract:
    async def test_a_workflow_with_its_agents_roles_starts_and_recipes(self, source):
        adapter, standard_id, subtasks_id = await source()

        standard = await adapter.workflow(standard_id)

        assert standard.name == "Standard" and standard.subtasks == subtasks_id
        assert [c.id for c in standard.columns] == [
            "incoming",
            "scoping",
            "ready",
            "in_progress",
            "review",
            "security",
            "qa",
            "done",
        ]
        assert standard.agent("review") == StageAgent(
            "review", "Review", Role.REVIEWS, Start.ON_ENTRY, REVIEW
        )
        assert standard.agent("qa") == StageAgent(
            "qa", "QA helper", Role.HELPS, Start.ON_ENTRY, StageRecipe("claude")
        )
        landing = standard.agent("landing")
        assert landing is not None and landing.start is Start.ON_LANDING_REFUSAL
        landing_column = standard.column_of("landing")
        assert landing_column is not None and landing_column.lands
        build_column, build = standard.column_of("build"), standard.agent("build")
        assert build_column is not None and build_column.id == "in_progress"
        assert build is not None and build.role is Role.BUILDS
        scoping, done = standard.column("scoping"), standard.column("done")
        assert scoping is not None and scoping.split
        assert done is not None and done.final
        assert standard.edge("security", "qa") == Edge("security", "qa", approves=True)
        assert standard.edge("review", "in_progress") == Edge(
            "review", "in_progress", note=True
        )
        assert standard.edge("qa", "done") == Edge("qa", "done", By.YOU)
        assert [c.id for c in (await adapter.workflow(subtasks_id)).columns] == [
            "ready",
            "in_progress",
            "review",
            "security",
            "done",
        ]

    async def test_an_unknown_workflow_is_not_found(self, source):
        adapter, _, _ = await source()

        with pytest.raises(LookupError):
            await adapter.workflow(999)

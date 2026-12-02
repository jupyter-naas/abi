"""The runs domain's view of a workflow, from the workflows domain's: each agent's role, start and recipe, and the moves
its brief lists."""

from collections.abc import Mapping

from naas_abi_core.services.work.runs.domain.models import (
    By,
    Column,
    Edge,
    Role,
    StageAgent,
    StageRecipe,
    Start,
    Workflow,
)
from naas_abi_core.services.work.workflows.domain import models as workflows
from naas_abi_core.services.work.workflows.domain.models import (
    DEFAULT_SEND_BACK_LIMIT,
)
from naas_abi_core.services.work.workflows.domain.standard import (
    standard,
    standard_subtasks,
)


def run_workflow(workflow: workflows.Workflow) -> Workflow:
    return Workflow(
        workflow.id,
        workflow.name,
        tuple(
            Column(
                column.id,
                column.label,
                tuple(
                    StageAgent(
                        agent.id,
                        agent.label,
                        Role(agent.role.value),
                        Start(agent.start.value),
                        run_recipe(agent.recipe),
                    )
                    for agent in column.agents
                ),
                lands=column.lands,
                final=column.final,
                split=column.split,
                pull_request=column.pull_request,
            )
            for column in workflow.columns
        ),
        tuple(
            Edge(edge.source, edge.target, By(edge.by.value), edge.note, edge.approves)
            for edge in workflow.edges
        ),
        subtasks=workflow.subtasks,
        go=workflow.go,
        final_review=workflow.final_review,
    )


def run_recipe(recipe: workflows.Recipe) -> StageRecipe:
    return StageRecipe(recipe.provider, recipe.model, recipe.effort, recipe.prompt)


def saved_recipe(recipe: StageRecipe) -> workflows.Recipe:
    return workflows.Recipe(recipe.provider, recipe.model, recipe.effort, recipe.prompt)


def seeded(
    recipes: Mapping[str, StageRecipe] | None = None,
) -> tuple[Workflow, Workflow]:
    """Standard (1) and Standard subtasks (2), as the work service seeds them: with today's recipes, or `recipes` by
    column."""
    by_column = {
        column: saved_recipe(recipe) for column, recipe in (recipes or {}).items()
    }
    return (
        run_workflow(standard(1, 2, by_column, DEFAULT_SEND_BACK_LIMIT)),
        run_workflow(standard_subtasks(2, by_column, DEFAULT_SEND_BACK_LIMIT)),
    )

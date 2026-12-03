"""What each project runs instead of its workflow agents' recipes, in the work service's documents:
`project_recipes/<project>`, one document per project in its partition, with the overrides by agent id. A save reads
it, changes one agent and writes it by CAS, reading again on a conflict: two saves at once both keep their change."""

from __future__ import annotations

from typing import Any

from naas_abi_core.services.document.DocumentPort import Value, VersionConflict
from naas_abi_core.services.work.runs.domain.models import (
    OverrideMode,
    StageOverride,
    StageRecipe,
)
from naas_abi_core.services.work.store.documents import (
    Collection,
    Partition,
    WorkStore,
)

RECIPES = Collection("project_recipes", "project")
SAVE_ATTEMPTS = 20


class RecipesBusy(RuntimeError):
    """A project's recipes changed too many times in a row while one override was saved."""


def _override_data(override: StageOverride) -> dict[str, Value]:
    recipe = override.recipe
    return {
        "mode": override.mode.value,
        "recipe": None
        if recipe is None
        else {
            "provider": recipe.provider,
            "model": recipe.model,
            "effort": recipe.effort,
            "prompt": recipe.prompt,
        },
    }


def _override(data: dict[str, Any]) -> StageOverride:
    recipe = data["recipe"]
    return StageOverride(
        OverrideMode(data["mode"]),
        None
        if recipe is None
        else StageRecipe(
            recipe["provider"], recipe["model"], recipe["effort"], recipe["prompt"]
        ),
    )


class DocumentRecipeRepository:
    def __init__(self, store: WorkStore) -> None:
        self._store = store

    async def overrides(self, project_id: int) -> dict[str, StageOverride]:
        stored = await self._store.get(RECIPES, str(project_id))
        if stored is None:
            return {}
        return {agent: _override(data) for agent, data in stored.data["agents"].items()}

    async def save_override(
        self, project_id: int, agent: str, override: StageOverride
    ) -> None:
        for _ in range(SAVE_ATTEMPTS):
            stored = await self._store.get(RECIPES, str(project_id))
            agents: dict[str, Value] = dict(stored.data["agents"]) if stored else {}
            if override.mode is OverrideMode.INHERIT:
                if agent not in agents:
                    return
                del agents[agent]
            else:
                agents[agent] = _override_data(override)
            try:
                await self._store.put(
                    RECIPES,
                    str(project_id),
                    Partition.project(project_id),
                    {"agents": agents},
                    if_version=stored.version if stored else 0,
                )
                return
            except VersionConflict:
                continue
        raise RecipesBusy(
            f"The recipes of project {project_id} changed {SAVE_ATTEMPTS} times while one was saved: try again."
        )

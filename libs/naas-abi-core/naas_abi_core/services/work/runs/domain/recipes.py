"""What each agent of a workflow runs: its own recipe, or its project's for it, with a task's own choice of provider,
model and effort. Projects and tasks key theirs by agent id. A project turns an agent off by following a workflow
without it."""

import dataclasses
from collections.abc import Callable, Mapping

from naas_abi_core.services.work.runs.domain.model_catalog import ModelCatalog
from naas_abi_core.services.work.runs.domain.models import (
    InvalidRecipe,
    OverrideMode,
    StageAgent,
    StageOverride,
    StageRecipe,
    Workflow,
)
from naas_abi_core.services.work.runs.domain.providers import (
    NO_PROFILES,
    AgentPreset,
    InvalidPreset,
    profile_of,
    same_agent,
    validate_preset,
)
from naas_abi_core.services.work.runs.ports import (
    ProjectSource,
    RecipeRepository,
    WorkflowSource,
)

MAX_PROMPT = 10_000
TURN_OFF = "Turn an agent off by giving the project a workflow without it."


def check_recipe(
    recipe: StageRecipe, profiles: Mapping[str, str] = NO_PROFILES
) -> StageRecipe:
    """The recipe as it is saved: a provider (or the profile that `profiles` maps one to), model and effort its agent
    takes, and a prompt of at most MAX_PROMPT characters, trimmed. Raises InvalidRecipe. Whether the workspace's offer
    lists the model is checked on its own."""
    try:
        preset = validate_preset(
            recipe.provider.strip(), recipe.model, recipe.effort, profiles
        )
    except InvalidPreset as invalid:
        raise InvalidRecipe(str(invalid)) from invalid
    return StageRecipe(
        preset.provider, preset.model, preset.effort, checked_prompt(recipe.prompt)
    )


def checked_prompt(prompt: str) -> str:
    """A recipe's prompt, trimmed: at most MAX_PROMPT characters. Raises InvalidRecipe."""
    prompt = prompt.strip()
    if len(prompt) > MAX_PROMPT:
        raise InvalidRecipe(f"A recipe's prompt is limited to {MAX_PROMPT} characters.")
    return prompt


def with_choice(recipe: StageRecipe, choice: AgentPreset | None) -> StageRecipe:
    """A task replaces the whole preset, keeping the prompt."""
    if choice is None:
        return recipe
    return dataclasses.replace(
        recipe, provider=choice.provider, model=choice.model, effort=choice.effort
    )


def agent_named(workflow: Workflow, name: str) -> StageAgent:
    """The agent `name` means in the workflow: the agent with that id, or the first agent of the column with that id.
    Raises InvalidRecipe."""
    if (agent := workflow.named(name)) is not None:
        return agent
    raise InvalidRecipe(f"Only agent columns have a recipe, not {name!r}.")


def _same_model(
    preset: AgentPreset, others: list[AgentPreset], profiles: Mapping[str, str]
) -> bool:
    return any(
        (profile_of(preset.provider, profiles), preset.model)
        == (profile_of(other.provider, profiles), other.model)
        for other in others
    )


class StageRecipes:
    """`models` checks newly chosen models against the workspace's offer: a project's or a task's against the offer of
    the project's workspace. A model already saved, or already in effect where it is chosen, is never checked again:
    an offer that changed never undoes what was chosen before.

    The agents' own recipes are part of their workflow: the workflow editor sets them, and the workflows domain checks
    them. `profiles`: the engine's map from agent providers to `agent_session` profiles; a recipe or a choice may name
    either. A preset that is what the agent runs already (the agent's own recipe, a task's current choice) is accepted
    as it is: the workflows domain checked it."""

    def __init__(
        self,
        repository: RecipeRepository,
        projects: ProjectSource,
        workflows: WorkflowSource,
        models: ModelCatalog | None = None,
        profiles: Mapping[str, str] | None = None,
    ) -> None:
        self._repository = repository
        self._projects = projects
        self._workflows = workflows
        self._models = models
        self._profiles: Mapping[str, str] = dict(profiles or {})
        self._listeners: list[Callable[[], None]] = []

    def on_change(self, listener: Callable[[], None]) -> None:
        self._listeners.append(listener)

    async def overrides(self, project_id: int) -> dict[str, StageOverride]:
        """What the project runs instead of its agents' recipes, by agent id."""
        return await self._repository.overrides(project_id)

    async def save_override(
        self, project_id: int, name: str, override: StageOverride
    ) -> tuple[str, StageOverride]:
        """The project's own recipe for one agent of its workflow, named by its id or its column; inherit goes back to
        the agent's. The agent's id, and the override as it is saved. Raises InvalidRecipe, or LookupError for an
        unknown project."""
        project = await self._projects.project(project_id)
        workflow = await self._project_workflow(project_id)
        if workflow is None:
            raise InvalidRecipe(
                "This project follows no workflow yet: give it one first."
            )
        agent = agent_named(workflow, name)
        if override.mode is OverrideMode.CUSTOM:
            if override.recipe is None:
                raise InvalidRecipe(
                    f"A project's own recipe for {agent.label} needs a recipe."
                )
            saved = (await self._repository.overrides(project_id)).get(agent.id)
            kept = [agent.recipe.preset] + (
                [saved.recipe.preset] if saved and saved.recipe else []
            )
            recipe = self._checked(override.recipe, kept)
            if self._models is not None and self._new_model(recipe.preset, kept):
                assert recipe.model is not None
                await self._models.check(
                    recipe.provider, recipe.model, project.workspace_id
                )
            override = StageOverride(OverrideMode.CUSTOM, recipe)
        else:
            override = dataclasses.replace(override, recipe=None)
        await self._repository.save_override(project_id, agent.id, override)
        self._changed()
        return agent.id, override

    async def recipe_for(
        self, project_id: int, agent: StageAgent, choice: AgentPreset | None = None
    ) -> StageRecipe:
        """The project's own recipe for the agent wins over the agent's; a task's choice replaces the preset, keeping
        the prompt."""
        override = (await self._repository.overrides(project_id)).get(agent.id)
        recipe = (
            override.recipe
            if override and override.mode is OverrideMode.CUSTOM and override.recipe
            else agent.recipe
        )
        return with_choice(recipe, choice)

    async def check_choice(
        self,
        project_id: int,
        workflow_id: int,
        agent_id: str,
        current: AgentPreset | None,
        choice: AgentPreset,
    ) -> AgentPreset:
        """A task's own choice for one agent of its workflow, checked like a recipe: a new model must be one the
        workspace's offer lists. The task's current choice, and what the agent runs for the project without one, stay
        allowed."""
        try:
            agent = (await self._workflows.workflow(workflow_id)).agent(agent_id)
        except LookupError:
            agent = None
        in_effect = await self.recipe_for(project_id, agent) if agent else None
        kept = [
            kept
            for kept in (current, in_effect.preset if in_effect else None)
            if kept is not None
        ]
        preset = self._checked_preset(choice, kept)
        if preset.model is not None and self._models is not None:
            if self._new_model(preset, kept):
                workspace_id = (await self._projects.project(project_id)).workspace_id
                await self._models.check(preset.provider, preset.model, workspace_id)
        return preset

    async def _project_workflow(self, project_id: int) -> Workflow | None:
        try:
            workflow_id = (await self._projects.project(project_id)).workflow_id
        except LookupError:
            return None
        if workflow_id is None:
            return None
        try:
            return await self._workflows.workflow(workflow_id)
        except LookupError:
            return None

    def _new_model(self, preset: AgentPreset, kept: list[AgentPreset]) -> bool:
        """Whether the preset chooses a model that has to be checked: one, and not one of `kept`."""
        return (
            preset.model is not None
            and self._models is not None
            and not _same_model(preset, kept, self._profiles)
        )

    def _checked_preset(
        self, preset: AgentPreset, kept: list[AgentPreset]
    ) -> AgentPreset:
        """`preset` trimmed. One that starts the same agent as one of `kept` is accepted as it is; another one is
        checked (`validate_preset`, on the engine's map). Raises InvalidRecipe."""
        trimmed = AgentPreset(
            preset.provider.strip(),
            (preset.model or "").strip() or None,
            (preset.effort or "").strip() or None,
        )
        if any(same_agent(trimmed, other, self._profiles) for other in kept):
            return trimmed
        try:
            return validate_preset(
                trimmed.provider, trimmed.model, trimmed.effort, self._profiles
            )
        except InvalidPreset as invalid:
            raise InvalidRecipe(str(invalid)) from invalid

    def _checked(self, recipe: StageRecipe, kept: list[AgentPreset]) -> StageRecipe:
        """A project's own recipe: its preset as `_checked_preset` takes it, its prompt as `check_recipe` does."""
        preset = self._checked_preset(recipe.preset, kept)
        return StageRecipe(
            preset.provider, preset.model, preset.effort, checked_prompt(recipe.prompt)
        )

    def _changed(self) -> None:
        for listener in self._listeners:
            listener()

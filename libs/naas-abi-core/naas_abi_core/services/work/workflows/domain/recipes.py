"""Recipes on agent profiles: a workflow agent's recipe names the `agent_session` profile its runs start, and a model of
that profile that the workspace offers.

Which profile a recipe names is the engine's one map from agent providers to profiles (`ProfileNames`, the work
service's `profiles` setting: `claude` -> `claude-code`); a name the map does not hold is a profile id. The runs use
the same map when they start a session.

`ProfileRecipeCheck` binds `RecipeCheck` over `AgentProfiles` (the profiles as the caller reads them in the
workspace, with the workspace's offer of their models):

- the profile exists, always: a recipe whose profile went is refused at the next save, which names its agent;
- the caller may use it (`agent_session:UseProfile`) when the recipe chooses it newly: who may start a profile kept
  from before is checked at each run's start;
- a newly chosen model is the profile's model (a profile runs one model), and the workspace offers it;
- a newly chosen effort is one that the profile's program takes; the prompt is 10,000 characters at most.
"""

import dataclasses
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from naas_abi_core.services.work.workflows.domain.models import (
    InvalidWorkflow,
    ProfileChoice,
    Recipe,
)
from naas_abi_core.services.work.workflows.ports import AgentProfiles

MAX_PROMPT = 10_000
ASK_ADMINS = "ask the workspace's administrators"


@dataclass(frozen=True)
class ProfileNames:
    """`profiles`: the profile of each agent provider (the engine's configuration); a provider it does not name is
    the profile with its id. `efforts`: the efforts each agent provider takes (none: no effort setting)."""

    profiles: Mapping[str, str] = field(default_factory=dict)
    efforts: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    def profile_of(self, provider: str) -> str:
        """The profile id a recipe's `provider` names."""
        name = provider.strip()
        return self.profiles.get(name, name)

    def efforts_of(self, choice: ProfileChoice) -> tuple[str, ...]:
        """The efforts the profile's program takes: those of the agent provider whose id is the profile's or its
        program's, or whose mapped profile is one of them. Empty: the program has no effort setting."""
        names = {choice.id, choice.program} - {""}
        for provider, efforts in self.efforts.items():
            if provider in names or self.profile_of(provider) in names:
                return tuple(efforts)
        return ()


@dataclass(frozen=True)
class RecipeOption:
    """A profile the caller may choose for a recipe: its id and name, the models of it the workspace offers (its
    model, or none when the workspace does not offer it), and the efforts its program takes."""

    id: str
    name: str
    models: tuple[str, ...]
    efforts: tuple[str, ...]


def recipe_options(
    choices: Iterable[ProfileChoice], names: ProfileNames
) -> list[RecipeOption]:
    """The profiles the caller may use, in the order given, as an editor lists them."""
    return [
        RecipeOption(
            choice.id,
            choice.name or choice.id,
            (choice.model,) if choice.model_offered else (),
            names.efforts_of(choice),
        )
        for choice in choices
        if choice.usable
    ]


class ProfileRecipeCheck:
    """`RecipeCheck` on the agent profiles of one workspace, as the caller reads them."""

    def __init__(self, profiles: AgentProfiles, names: ProfileNames) -> None:
        self._profiles = profiles
        self._names = names

    async def check(self, recipe: Recipe, saved: Recipe | None = None) -> Recipe:
        model = (recipe.model or "").strip() or None
        effort = (recipe.effort or "").strip() or None
        prompt = recipe.prompt.strip()
        if not recipe.provider.strip():
            raise InvalidWorkflow("Choose the agent profile that the agent starts.")
        if len(prompt) > MAX_PROMPT:
            raise InvalidWorkflow(
                f"A recipe's prompt is limited to {MAX_PROMPT} characters."
            )
        profile_id = self._names.profile_of(recipe.provider)
        kept = saved if saved is not None else None
        if kept is not None and self._names.profile_of(kept.provider) != profile_id:
            kept = None  # another profile: everything it names is chosen newly
        choice = await self._profiles.profile(profile_id)
        if choice is None:
            raise InvalidWorkflow(
                f"There is no agent profile {profile_id!r} in this workspace: choose one of its profiles."
            )
        if kept is None and not choice.usable:
            raise InvalidWorkflow(
                f"You may not use the agent profile {choice.name}: choose another one, or {ASK_ADMINS}."
            )
        if model is not None and (kept is None or _trimmed(kept.model) != model):
            if model != choice.model:
                raise InvalidWorkflow(
                    f"{choice.name} runs {choice.model} only, not {model}: choose its model, or another profile."
                )
            if not choice.model_offered:
                raise InvalidWorkflow(
                    f"This workspace does not offer {model}: {ASK_ADMINS} to offer it, or choose another profile."
                )
        if effort is not None and (kept is None or _trimmed(kept.effort) != effort):
            efforts = self._names.efforts_of(choice)
            if not efforts:
                raise InvalidWorkflow(
                    f"{choice.name} has no effort setting: leave the effort empty."
                )
            if effort not in efforts:
                raise InvalidWorkflow(
                    f"{choice.name}'s effort is one of {', '.join(efforts)}, not {effort}."
                )
        return dataclasses.replace(
            recipe, provider=profile_id, model=model, effort=effort, prompt=prompt
        )


def _trimmed(value: str | None) -> str | None:
    return (value or "").strip() or None

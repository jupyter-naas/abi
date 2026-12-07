from collections.abc import Iterable

from naas_abi_core.services.work.workflows.domain.models import InvalidWorkflow, Recipe

PROVIDERS = ("claude", "codex", "cursor", "opencode")
MAX_PROMPT = 10_000


class InMemoryRecipeCheck:
    """Known providers, and the models `listed` names as (provider, model): what a harness listed somewhere.
    `providers`: the names a recipe may give (the agent providers by default). The work service checks recipes with
    it where it has no `agent_session` service to read profiles from."""

    def __init__(
        self,
        listed: set[tuple[str, str]] | None = None,
        providers: Iterable[str] = PROVIDERS,
    ) -> None:
        self._listed = listed or set()
        self._providers = tuple(dict.fromkeys(providers))

    async def check(self, recipe: Recipe, saved: Recipe | None = None) -> Recipe:
        provider, model, effort = (
            recipe.provider.strip(),
            (recipe.model or "").strip() or None,
            (recipe.effort or "").strip() or None,
        )
        if provider not in self._providers:
            raise InvalidWorkflow(
                f"Unknown provider {provider!r}; choose one of {', '.join(self._providers)}."
            )
        prompt = recipe.prompt.strip()
        if len(prompt) > MAX_PROMPT:
            raise InvalidWorkflow(
                f"A recipe's prompt is limited to {MAX_PROMPT} characters."
            )
        if (
            model is not None
            and (saved is None or (saved.provider, saved.model) != (provider, model))
            and (provider, model) not in self._listed
        ):
            raise InvalidWorkflow(
                f"{model!r} isn't a model offered for {provider}. Choose one of its models, or the harness default."
            )
        return Recipe(provider, model, effort, prompt)

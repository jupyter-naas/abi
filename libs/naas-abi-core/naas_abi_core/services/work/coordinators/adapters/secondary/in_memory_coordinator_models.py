from collections.abc import Iterable

from naas_abi_core.services.work.coordinators.domain.models import (
    InvalidRequest,
    Recipe,
)
from naas_abi_core.services.work.runs.domain.providers import (
    InvalidPreset,
    provider_label,
    validate_preset,
)


class InMemoryCoordinatorModels:
    """Recipes checked against an offer held in memory: each `(provider, model)` the workspace offers. A recipe that
    names no model takes the agent's default, which every offer has."""

    def __init__(self, offered: Iterable[tuple[str, str]] = ()) -> None:
        self.offered = set(offered)

    async def check_recipe(self, recipe: Recipe) -> Recipe:
        try:
            preset = validate_preset(
                recipe.provider.strip(), recipe.model, recipe.effort
            )
        except InvalidPreset as invalid:
            raise InvalidRequest(str(invalid)) from invalid
        if (
            preset.model is not None
            and (preset.provider, preset.model) not in self.offered
        ):
            raise InvalidRequest(
                f"The workspace offers no {preset.model!r} for {self.label(preset.provider)}."
            )
        return Recipe(preset.provider, preset.model, preset.effort)

    def label(self, provider: str) -> str:
        return provider_label(provider)

"""The models an agent may be given: the ones the workspace's offer lists for its provider. A recipe or a task's
choice that names a new model is checked here; a provider's own default needs no check."""

from naas_abi_core.services.work.runs.domain.models import InvalidRecipe, OfferedModel
from naas_abi_core.services.work.runs.domain.providers import provider_label
from naas_abi_core.services.work.runs.ports import OfferedModels


class ModelCatalog:
    def __init__(self, offer: OfferedModels) -> None:
        self._offer = offer

    async def models(
        self, workspace_id: str | None, provider: str
    ) -> tuple[OfferedModel, ...] | None:
        """The provider's models offered in the workspace, in the offer's order; None when the offer doesn't list
        them."""
        return await self._offer.models(workspace_id, provider)

    async def check(self, provider: str, model: str, workspace_id: str | None) -> None:
        """A model may be chosen once the workspace's offer lists it for the provider. An offer that lists no models
        for it leaves the choice open. Raises InvalidRecipe."""
        label = provider_label(provider)
        offered = await self._offer.models(workspace_id, provider)
        if offered is None or any(entry.model == model for entry in offered):
            return
        if not offered:
            raise InvalidRecipe(
                f"The workspace's offer gives no {label} model, so {model!r} can't be chosen. Choose the agent's "
                "default."
            )
        names = ", ".join(entry.model for entry in offered)
        raise InvalidRecipe(
            f"The workspace's offer doesn't list {model!r} for {label}. Choose one of its models ({names}), or the "
            "agent's default."
        )

from collections.abc import Iterable, Mapping

from naas_abi_core.services.work.runs.domain.models import OfferedModel


class InMemoryOfferedModels:
    """An offer held in memory: by workspace id, then provider, the models in order. A provider it doesn't name lists
    no models: any model goes."""

    def __init__(
        self,
        offer: Mapping[str | None, Mapping[str, Iterable[OfferedModel]]] | None = None,
    ) -> None:
        self.offer = {
            workspace: {provider: tuple(models) for provider, models in by.items()}
            for workspace, by in (offer or {}).items()
        }

    async def models(
        self, workspace_id: str | None, provider: str
    ) -> tuple[OfferedModel, ...] | None:
        return self.offer.get(workspace_id, {}).get(provider)

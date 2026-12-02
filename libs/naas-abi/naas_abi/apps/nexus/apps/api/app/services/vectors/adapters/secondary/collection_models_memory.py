"""The collections' embedding models in memory (tests, a deployment without a database)."""

from __future__ import annotations

from collections.abc import Iterable

from naas_abi.apps.nexus.apps.api.app.services.vectors.collection_models import (
    CollectionModelStorePort,
)
from naas_abi.apps.nexus.apps.api.app.services.vectors.vectors__schema import (
    CollectionModelSetting,
)


class InMemoryCollectionModelStore(CollectionModelStorePort):
    def __init__(self) -> None:
        self.settings: dict[str, CollectionModelSetting] = {}

    async def get(self, collection: str) -> CollectionModelSetting | None:
        return self.settings.get(collection)

    async def get_many(self, collections: Iterable[str]) -> dict[str, CollectionModelSetting]:
        return {name: self.settings[name] for name in collections if name in self.settings}

    async def put(self, setting: CollectionModelSetting) -> None:
        self.settings[setting.collection] = setting

    async def delete(self, collection: str) -> None:
        self.settings.pop(collection, None)


__all__ = ["InMemoryCollectionModelStore"]

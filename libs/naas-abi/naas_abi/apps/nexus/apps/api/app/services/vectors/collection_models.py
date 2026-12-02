"""Where Nexus keeps the embedding model of each vector collection (a port).

A collection's vectors only compare with vectors of the same model, and a text query
must be embedded with it. The vector store records no such thing, so Nexus does: one
setting per collection (``CollectionModelSetting``), set by an owner or admin of the
workspace the collection is placed in, or by the platform admin. ``VectorsService``
reads it first, then what the first vector records (ADR
``20261202_vector_collection_embedding_model``).

Adapters: ``adapters/secondary/collection_models_sql.py`` (table
``vector_collection_models``, migration 0078) and ``collection_models_memory.py``,
chosen by ``collection_models_factory.py``; one contract suite
(``collection_models_contract_test.py``) runs on both.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable

from naas_abi.apps.nexus.apps.api.app.services.vectors.vectors__schema import (
    CollectionModelSetting,
)


class CollectionModelStorePort(ABC):
    @abstractmethod
    async def get(self, collection: str) -> CollectionModelSetting | None:
        """The collection's setting; None when there is none."""

    @abstractmethod
    async def get_many(self, collections: Iterable[str]) -> dict[str, CollectionModelSetting]:
        """The settings of the collections that have one, by collection."""

    @abstractmethod
    async def put(self, setting: CollectionModelSetting) -> None:
        """Record (or replace) the collection's setting."""

    @abstractmethod
    async def delete(self, collection: str) -> None:
        """Forget the collection's setting; nothing when there is none."""


__all__ = ["CollectionModelStorePort"]

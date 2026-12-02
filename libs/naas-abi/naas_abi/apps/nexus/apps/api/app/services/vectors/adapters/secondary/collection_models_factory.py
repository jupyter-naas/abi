"""Which store keeps the collections' embedding models: Nexus's database, else memory."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.vectors.collection_models import (
    CollectionModelStorePort,
)

_store: CollectionModelStorePort | None = None


def create_collection_model_store(
    engine: Callable[[], Any] | None = None,
) -> CollectionModelStorePort:
    """The SQL store over ``engine`` (a callable answering the AsyncEngine), or the
    in-memory one without it."""
    if engine is None:
        from naas_abi.apps.nexus.apps.api.app.services.vectors.adapters.secondary.collection_models_memory import (  # noqa: E501
            InMemoryCollectionModelStore,
        )

        return InMemoryCollectionModelStore()
    from naas_abi.apps.nexus.apps.api.app.services.vectors.adapters.secondary.collection_models_sql import (  # noqa: E501
        SqlCollectionModelStore,
    )

    return SqlCollectionModelStore(engine)


def collection_model_store() -> CollectionModelStorePort:
    """The process's store: Nexus's database (its engine read when called)."""
    global _store
    if _store is None:
        from naas_abi.apps.nexus.apps.api.app.core import database

        _store = create_collection_model_store(lambda: database.async_engine)
    return _store


@contextmanager
def use_collection_model_store(
    store: CollectionModelStorePort,
) -> Iterator[CollectionModelStorePort]:
    """Keep the settings in ``store`` for the duration (tests)."""
    global _store
    previous, _store = _store, store
    try:
        yield store
    finally:
        _store = previous


__all__ = [
    "collection_model_store",
    "create_collection_model_store",
    "use_collection_model_store",
]

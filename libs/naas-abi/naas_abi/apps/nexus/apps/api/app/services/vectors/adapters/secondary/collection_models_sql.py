"""The collections' embedding models in Nexus's ``vector_collection_models`` table
(migration 0078)."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import datetime
from typing import Any

from naas_abi.apps.nexus.apps.api.app.models import VectorCollectionModelModel
from naas_abi.apps.nexus.apps.api.app.services.vectors.collection_models import (
    CollectionModelStorePort,
)
from naas_abi.apps.nexus.apps.api.app.services.vectors.vectors__schema import (
    CollectionModelSetting,
)
from sqlalchemy import delete, insert, select

_T = VectorCollectionModelModel.__table__


def _naive(value: Any) -> datetime | None:
    """Rows are written as naive UTC; SQLite may hand them back as strings."""
    if value is None:
        return None
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value.replace(tzinfo=None) if value.tzinfo else value


def _setting(row: Any) -> CollectionModelSetting:
    return CollectionModelSetting(
        collection=row.collection,
        embedding_model=row.embedding_model,
        dimension=row.dimension,
        updated_by=row.updated_by,
        updated_at=_naive(row.updated_at),
    )


class SqlCollectionModelStore(CollectionModelStorePort):
    def __init__(self, engine: Callable[[], Any]) -> None:
        # A callable: the app's AsyncEngine is created lazily at startup.
        self._engine = engine

    async def get(self, collection: str) -> CollectionModelSetting | None:
        async with self._engine().connect() as conn:
            row = (await conn.execute(select(_T).where(_T.c.collection == collection))).first()
        return _setting(row) if row is not None else None

    async def get_many(self, collections: Iterable[str]) -> dict[str, CollectionModelSetting]:
        wanted = sorted(set(collections))
        if not wanted:
            return {}
        async with self._engine().connect() as conn:
            rows = (await conn.execute(select(_T).where(_T.c.collection.in_(wanted)))).all()
        return {row.collection: _setting(row) for row in rows}

    async def put(self, setting: CollectionModelSetting) -> None:
        # Replace in one transaction: portable across SQLite and Postgres.
        async with self._engine().begin() as conn:
            await conn.execute(delete(_T).where(_T.c.collection == setting.collection))
            await conn.execute(
                insert(_T).values(
                    collection=setting.collection,
                    embedding_model=setting.embedding_model,
                    dimension=setting.dimension,
                    updated_by=setting.updated_by,
                    updated_at=setting.updated_at,
                )
            )

    async def delete(self, collection: str) -> None:
        async with self._engine().begin() as conn:
            await conn.execute(delete(_T).where(_T.c.collection == collection))


__all__ = ["SqlCollectionModelStore"]

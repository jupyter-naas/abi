"""One contract for every ``CollectionModelStorePort`` adapter: in memory, and SQL over
the table migration 0078 makes (run twice: it is idempotent)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest
import pytest_asyncio
from naas_abi.apps.nexus.apps.api.app.core.database import (
    run_migration_statements,
    split_statements,
)
from naas_abi.apps.nexus.apps.api.app.services.vectors.adapters.secondary.collection_models_factory import (  # noqa: E501
    create_collection_model_store,
)
from naas_abi.apps.nexus.apps.api.app.services.vectors.adapters.secondary.collection_models_memory import (  # noqa: E501
    InMemoryCollectionModelStore,
)
from naas_abi.apps.nexus.apps.api.app.services.vectors.adapters.secondary.collection_models_sql import (  # noqa: E501
    SqlCollectionModelStore,
)
from naas_abi.apps.nexus.apps.api.app.services.vectors.collection_models import (
    CollectionModelStorePort,
)
from naas_abi.apps.nexus.apps.api.app.services.vectors.vectors__schema import (
    CollectionModelSetting,
)
from sqlalchemy.ext.asyncio import create_async_engine

MIGRATION = Path(__file__).parents[5] / "migrations" / "0078_vector_collection_models.sql"
AT = datetime(2026, 12, 2, 9, 30, 0)


def setting(collection: str, model: str = "acme-embed-small", **fields) -> CollectionModelSetting:
    values = {
        "collection": collection,
        "embedding_model": model,
        "dimension": 1024,
        "updated_by": "admin",
        "updated_at": AT,
    }
    return CollectionModelSetting(**{**values, **fields})


class CollectionModelStoreContract:
    """A subclass gives ``store``: an empty ``CollectionModelStorePort``."""

    async def test_a_collection_without_a_setting_has_none(self, store) -> None:
        assert await store.get("people") is None
        assert await store.get_many(["people", "docs"]) == {}
        await store.delete("people")  # nothing to forget: no error

    async def test_put_then_get_keeps_every_field(self, store) -> None:
        await store.put(setting("people"))
        assert await store.get("people") == setting("people")

    async def test_put_replaces_the_collection_s_setting(self, store) -> None:
        await store.put(setting("people"))
        await store.put(setting("people", "hash-v1", dimension=None, updated_by="root"))
        assert await store.get("people") == setting(
            "people", "hash-v1", dimension=None, updated_by="root"
        )

    async def test_get_many_answers_the_collections_that_have_one(self, store) -> None:
        await store.put(setting("people"))
        await store.put(setting("docs", "hash-v1", dimension=3))
        found = await store.get_many(["people", "docs", "nothing", "people"])
        assert found == {
            "people": setting("people"),
            "docs": setting("docs", "hash-v1", dimension=3),
        }
        assert await store.get_many([]) == {}

    async def test_delete_forgets_one_collection(self, store) -> None:
        await store.put(setting("people"))
        await store.put(setting("docs"))
        await store.delete("people")
        assert await store.get("people") is None
        assert await store.get("docs") == setting("docs")


class TestInMemoryCollectionModelStore(CollectionModelStoreContract):
    @pytest.fixture
    def store(self) -> CollectionModelStorePort:
        return InMemoryCollectionModelStore()


class TestSqlCollectionModelStore(CollectionModelStoreContract):
    @pytest_asyncio.fixture
    async def store(self, tmp_path):
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'nexus.sqlite'}")
        for _ in range(2):
            await run_migration_statements(
                split_statements(MIGRATION.read_text()), "sqlite", engine
            )
        yield SqlCollectionModelStore(lambda: engine)
        await engine.dispose()


async def test_the_sql_store_reads_the_table_of_the_models(nexus_db) -> None:
    """The ORM model (what ``abi dev`` creates) and the migration make the same table."""
    store = SqlCollectionModelStore(lambda: nexus_db.kw["bind"])
    await store.put(setting("people"))
    assert await store.get("people") == setting("people")


def test_the_factory_picks_sql_with_an_engine_and_memory_without() -> None:
    assert isinstance(create_collection_model_store(), InMemoryCollectionModelStore)
    assert isinstance(create_collection_model_store(lambda: None), SqlCollectionModelStore)

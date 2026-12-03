"""Nexus's own setting of a collection's embedding model is gone (#1771): the model is
the collection's, in the core vector store. ``0079_drop_vector_collection_models.sql``
drops the table an earlier start created, and is a no-op at every start after, or on a
database that never had it."""

from __future__ import annotations

from pathlib import Path

import pytest
from naas_abi.apps.nexus.apps.api.app.core.database import (
    _adapt_statement_for_dialect,
    run_migration_statements,
    split_statements,
)
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

MIGRATIONS = Path(__file__).parents[2] / "migrations"
MIGRATION = MIGRATIONS / "0079_drop_vector_collection_models.sql"
TABLE = "vector_collection_models"


def _statements() -> list[str]:
    return split_statements(MIGRATION.read_text())


def test_the_migration_drops_the_table_if_it_exists_on_both_dialects() -> None:
    assert _statements() == [f"DROP TABLE IF EXISTS {TABLE};"]
    for dialect in ("postgresql", "sqlite"):
        assert _adapt_statement_for_dialect(_statements()[0], dialect) == [_statements()[0]]


def test_no_migration_creates_the_table_any_more() -> None:
    creating = [
        path.name
        for path in sorted(MIGRATIONS.glob("*.sql"))
        if f"CREATE TABLE IF NOT EXISTS {TABLE}" in path.read_text()
    ]
    assert creating == []


async def _has_table(engine: AsyncEngine) -> bool:
    async with engine.connect() as conn:
        return await conn.run_sync(lambda sync: inspect(sync).has_table(TABLE))


@pytest.mark.asyncio
async def test_sqlite_drops_the_table_then_every_start_is_a_noop(tmp_path) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'nexus.sqlite'}")
    try:
        async with engine.begin() as conn:
            # As 0078 created it (#1748), with a setting in it.
            await conn.execute(
                text(
                    f"CREATE TABLE {TABLE} (collection VARCHAR(255) PRIMARY KEY,"
                    " embedding_model VARCHAR(255) NOT NULL, dimension INTEGER,"
                    " updated_by VARCHAR(255), updated_at TIMESTAMP NOT NULL"
                    " DEFAULT CURRENT_TIMESTAMP)"
                )
            )
            await conn.execute(
                text(f"INSERT INTO {TABLE} (collection, embedding_model) VALUES ('a', 'm')")
            )
        assert await _has_table(engine)

        assert await run_migration_statements(_statements(), "sqlite", engine) == (1, 0)
        assert not await _has_table(engine)
        # The next start: nothing to drop, no error.
        assert await run_migration_statements(_statements(), "sqlite", engine) == (1, 0)
        assert not await _has_table(engine)
    finally:
        await engine.dispose()

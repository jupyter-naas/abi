"""``0082_container_defaults_offer_policy.sql`` (#1912): the organizations' rows of
``container_defaults`` get ``offer_policy_id`` ("<O> offer", ADR
``20261208_organization_offer_layer``), null for every row there was, idempotently, on
SQLite and on PostgreSQL."""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest
import pytest_asyncio
from naas_abi.apps.nexus.apps.api.app.core.database import (
    run_migration_statements,
    split_statements,
)
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

MIGRATIONS = Path(__file__).parents[2] / "migrations"
POSTGRES_DSN = os.environ.get("NEXUS_TEST_POSTGRES_DSN")


def _statements(name: str) -> list[str]:
    return split_statements((MIGRATIONS / name).read_text())


async def _check(engine: AsyncEngine, dialect: str) -> None:
    async with engine.begin() as conn:
        await conn.execute(text("DROP TABLE IF EXISTS container_defaults"))
    await run_migration_statements(_statements("0066_container_defaults.sql"), dialect, engine)
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO container_defaults (container, access_policy_id, created_at)"
                " VALUES ('abi:org/acme', 'pol_a', CURRENT_TIMESTAMP)"
            )
        )
    offer = _statements("0082_container_defaults_offer_policy.sql")
    await run_migration_statements(offer, dialect, engine)
    # Every start runs it again: the column is there, nothing changes.
    await run_migration_statements(offer, dialect, engine)
    async with engine.connect() as conn:
        columns = await conn.run_sync(
            lambda sync: {c["name"] for c in inspect(sync).get_columns("container_defaults")}
        )
        rows = await conn.execute(
            text("SELECT container, access_policy_id, offer_policy_id FROM container_defaults")
        )
        assert "offer_policy_id" in columns
        assert [tuple(row) for row in rows.all()] == [("abi:org/acme", "pol_a", None)]
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE container_defaults SET offer_policy_id = 'pol_o'"),
        )
        assert (
            await conn.execute(text("SELECT offer_policy_id FROM container_defaults"))
        ).scalar_one() == "pol_o"


@pytest.mark.asyncio
async def test_sqlite_adds_the_offer_once(tmp_path) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'nexus.sqlite'}")
    try:
        await _check(engine, "sqlite")
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def postgres():
    """An engine whose ``search_path`` is a schema of its own, dropped after."""
    if not POSTGRES_DSN:
        pytest.skip("Set NEXUS_TEST_POSTGRES_DSN to run 0082 on PostgreSQL")
    schema = f"nexus_0082_{uuid.uuid4().hex[:8]}"
    admin = create_async_engine(POSTGRES_DSN)
    async with admin.begin() as conn:
        await conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_async_engine(
        POSTGRES_DSN, connect_args={"server_settings": {"search_path": schema}}
    )
    try:
        yield engine
    finally:
        await engine.dispose()
        async with admin.begin() as conn:
            await conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        await admin.dispose()


@pytest.mark.asyncio
async def test_postgresql_adds_the_offer_once(postgres) -> None:
    await _check(postgres, "postgresql")

"""``JobClaimsPort``: a job runs in one process per period. The memory adapter and the
SQL one (``0081_nexus_job_claims.sql``, on SQLite and, with
``NEXUS_TEST_POSTGRES_DSN``, PostgreSQL) held to one contract; two claimers on one
store stand in for two API processes."""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import pytest_asyncio
from naas_abi.apps.nexus.apps.api.app.core.database import (
    run_migration_statements,
    split_statements,
)
from naas_abi.apps.nexus.apps.api.app.services.coordination.adapters.secondary.memory_job_claims import (  # noqa: E501
    MemoryJobClaims,
)
from naas_abi.apps.nexus.apps.api.app.services.coordination.adapters.secondary.sql_job_claims import (  # noqa: E501
    SqlJobClaims,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

MIGRATION = Path(__file__).parents[5] / "migrations" / "0081_nexus_job_claims.sql"
POSTGRES_DSN = os.environ.get("NEXUS_TEST_POSTGRES_DSN")
T0 = datetime(2026, 12, 4, 9, 0, 0)


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now

    def epoch(self) -> float:
        return self.now.timestamp()


async def _migrated(engine: AsyncEngine, dialect: str) -> None:
    async def migrate() -> None:
        await run_migration_statements(
            split_statements(MIGRATION.read_text()), dialect, engine=engine
        )

    await migrate()
    await migrate()  # runs at every start


@pytest_asyncio.fixture(params=["memory", "sqlite", "postgresql"])
async def claimers(request, tmp_path) -> AsyncIterator[tuple]:  # noqa: ANN001
    clock = Clock()
    if request.param == "memory":
        store = MemoryJobClaims(clock=clock.epoch)
        yield store, store, clock
        return
    if request.param == "sqlite":
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'claims.db'}")
    else:
        if not POSTGRES_DSN:
            pytest.skip("NEXUS_TEST_POSTGRES_DSN is not set")
        engine = create_async_engine(POSTGRES_DSN)
    await _migrated(engine, request.param)
    async with engine.begin() as connection:
        await connection.execute(text("DELETE FROM nexus_job_claims"))
    try:
        yield (
            SqlJobClaims(lambda: engine, clock=clock, holder="host:1"),
            SqlJobClaims(lambda: engine, clock=clock, holder="host:2"),
            clock,
        )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_one_process_runs_a_job_per_period(claimers) -> None:  # noqa: ANN001
    first, second, clock = claimers
    name = f"archives.purge.{uuid.uuid4().hex[:6]}"

    assert await first.claim(name, 3600) is True
    assert await second.claim(name, 3600) is False
    assert await first.claim(name, 3600) is False

    clock.now += timedelta(minutes=59)
    assert await second.claim(name, 3600) is False
    clock.now += timedelta(minutes=1)
    assert await second.claim(name, 3600) is True
    assert await first.claim(name, 3600) is False


@pytest.mark.asyncio
async def test_jobs_are_claimed_apart(claimers) -> None:  # noqa: ANN001
    first, second, _ = claimers

    assert await first.claim("drives.backfill", 300) is True
    assert await second.claim("model_catalog.sync", 300) is True


@pytest.mark.asyncio
async def test_claims_made_at_once_land_once(claimers) -> None:  # noqa: ANN001
    first, second, _ = claimers
    name = f"identity_graph.boot.{uuid.uuid4().hex[:6]}"

    results = await asyncio.gather(
        *(claimer.claim(name, 60) for claimer in (first, second, first, second))
    )

    assert sorted(results) == [False, False, False, True]


@pytest.mark.asyncio
async def test_the_holder_is_recorded(tmp_path) -> None:  # noqa: ANN001
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'claims.db'}")
    await _migrated(engine, "sqlite")
    try:
        await SqlJobClaims(lambda: engine, holder="api-7:42").claim("rate_limit.cleanup", 60)
        async with engine.connect() as connection:
            row = (
                await connection.execute(text("SELECT name, holder FROM nexus_job_claims"))
            ).one()
    finally:
        await engine.dispose()

    assert tuple(row) == ("rate_limit.cleanup", "api-7:42")

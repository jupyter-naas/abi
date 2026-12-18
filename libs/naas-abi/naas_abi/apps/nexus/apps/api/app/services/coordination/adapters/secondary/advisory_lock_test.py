"""``held``: the block runs in one process at a time on PostgreSQL (``NEXUS_TEST_POSTGRES_DSN``),
unguarded on SQLite, and unguarded when the database cannot be reached."""

from __future__ import annotations

import asyncio
import os

import pytest
from naas_abi.apps.nexus.apps.api.app.services.coordination.adapters.secondary import (
    advisory_lock,
)
from sqlalchemy.ext.asyncio import create_async_engine

KEY = 0x4E58_5445_5354_0001


@pytest.mark.asyncio
async def test_sqlite_runs_the_block_unguarded(tmp_path) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'db.sqlite'}")
    try:
        async with advisory_lock.held(engine, KEY, what="Test") as locked:
            assert locked is False
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_an_unreachable_database_runs_the_block_unguarded() -> None:
    engine = create_async_engine("postgresql+asyncpg://nobody:x@127.0.0.1:1/none")
    ran = []
    try:
        async with advisory_lock.held(
            engine, KEY, what="Test", attempts=2, retry_seconds=0.01
        ) as locked:
            ran.append(locked)
    finally:
        await engine.dispose()
    assert ran == [False]


@pytest.mark.asyncio
@pytest.mark.skipif(
    not os.environ.get("NEXUS_TEST_POSTGRES_DSN"), reason="NEXUS_TEST_POSTGRES_DSN not set"
)
async def test_two_processes_run_the_block_one_after_the_other() -> None:
    dsn = os.environ["NEXUS_TEST_POSTGRES_DSN"]
    engines = [create_async_engine(dsn), create_async_engine(dsn)]
    inside = 0
    most = 0

    async def boot(engine) -> None:  # noqa: ANN001
        nonlocal inside, most
        async with advisory_lock.held(engine, KEY, what="Test") as locked:
            assert locked is True
            inside += 1
            most = max(most, inside)
            await asyncio.sleep(0.1)
            inside -= 1

    try:
        await asyncio.gather(*(boot(engine) for engine in engines))
    finally:
        for engine in engines:
            await engine.dispose()
    assert most == 1

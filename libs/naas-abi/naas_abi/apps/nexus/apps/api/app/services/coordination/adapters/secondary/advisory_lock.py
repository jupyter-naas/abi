"""PostgreSQL session advisory locks: work that must not run in two API processes at
once, waited for (``held``). On a connection of its own, in autocommit, so the lock
is never tied to a transaction of the work it guards. SQLite has no lock between
processes: an install on it runs one API process, and the block runs unguarded.

The keys are Nexus's own numbers (``BOOT_LOCK``, ``IDENTITY_GRAPH_LOCK``), next to
``container_names.MOVES_LOCK`` and ``REPORT_LOCK``.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from naas_abi_core import logger
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

# The boot section of the lifespan: migrations, seeds, IAM's preparation.
BOOT_LOCK = 0x4E58_424F_4F54_0001
# A rebuild of graph/nexus-identity.
IDENTITY_GRAPH_LOCK = 0x4E58_4944_4752_0001
# How long a start waits for the database before running unguarded (as init_db).
CONNECT_ATTEMPTS = 5
CONNECT_RETRY_SECONDS = 2.0


@asynccontextmanager
async def held(
    engine: AsyncEngine,
    key: int,
    *,
    what: str,
    attempts: int = CONNECT_ATTEMPTS,
    retry_seconds: float = CONNECT_RETRY_SECONDS,
) -> AsyncIterator[bool]:
    """Hold the lock ``key`` for the block, waiting for it. Yields whether it is held:
    False on SQLite, or when the database cannot be reached to take it within
    ``attempts`` (the block runs anyway, and fails on the database itself if it is
    down)."""
    if engine.dialect.name != "postgresql":
        yield False
        return
    connection = await _connect(engine, what, attempts, retry_seconds)
    if connection is None:
        yield False
        return
    try:
        connection = await connection.execution_options(isolation_level="AUTOCOMMIT")
        await connection.execute(text("SELECT pg_advisory_lock(:k)"), {"k": key})
        try:
            yield True
        finally:
            try:
                await connection.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": key})
            except Exception as exc:  # noqa: BLE001 - closing the session frees it too
                logger.warning(f"{what}: the database lock could not be given back ({exc!r})")
    finally:
        try:
            await connection.close()
        except Exception:  # noqa: BLE001 - the connection is gone: so is its lock
            pass


async def _connect(
    engine: AsyncEngine, what: str, attempts: int, retry_seconds: float
) -> AsyncConnection | None:
    """A connection of its own, waiting as ``init_db`` does for a database starting."""
    for attempt in range(1, attempts + 1):
        try:
            return await engine.connect()
        except Exception as exc:  # noqa: BLE001 - the guarded work reports the outage
            if attempt == attempts:
                logger.warning(f"{what}: the database lock could not be taken ({exc!r})")
                return None
            await asyncio.sleep(retry_seconds)
    return None

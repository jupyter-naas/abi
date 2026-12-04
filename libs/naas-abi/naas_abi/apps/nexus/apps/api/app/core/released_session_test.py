"""A request's session gives its connection back between reads (#1785).

Under load the API's pool was exhausted by requests that had read one row (the
signed-in user) and then waited on IAM, the engine or NATS with the connection
checked out and its transaction open ("idle in transaction"). These tests hold
a session the way a request does: a read, a slow wait on something else, a
read again, on a pool far smaller than the number of requests.

They run on SQLite with a queue pool by default, and on PostgreSQL when
``NEXUS_TEST_POSTGRES_DSN`` names a database (``postgresql+asyncpg://...``),
where ``pg_stat_activity`` is asked too.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import uuid4

import pytest
from naas_abi.apps.nexus.apps.api.app.core.released_session import (
    ReleasingAsyncSession,
)
from sqlalchemy import Column, Integer, String, select, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import AsyncAdaptedQueuePool

POSTGRES_DSN = os.environ.get("NEXUS_TEST_POSTGRES_DSN", "")


class _Base(DeclarativeBase):
    pass


class Note(_Base):
    __tablename__ = "released_session_notes"
    id = Column(Integer, primary_key=True)
    body = Column(String(200), nullable=False)


async def _engine(tmp_path, *, pool_size: int = 2, timeout: float = 1.0) -> AsyncEngine:
    url = POSTGRES_DSN or f"sqlite+aiosqlite:///{tmp_path / 'nexus.sqlite'}"
    engine = create_async_engine(
        url,
        poolclass=AsyncAdaptedQueuePool,
        pool_size=pool_size,
        max_overflow=0,
        pool_timeout=timeout,
    )
    async with engine.begin() as conn:
        await conn.run_sync(_Base.metadata.drop_all)
        await conn.run_sync(_Base.metadata.create_all)
        await conn.execute(Note.__table__.insert(), [{"id": 1, "body": "first"}])
    return engine


def _sessions(engine: AsyncEngine, cls: type[AsyncSession]) -> async_sessionmaker:
    return async_sessionmaker(engine, class_=cls, expire_on_commit=False)


def _run(scenario: Callable[[], Awaitable[Any]]) -> Any:
    return asyncio.run(scenario())


async def _request(
    sessions: async_sessionmaker,
    wait: Callable[[], Awaitable[None]],
    in_transaction: list[bool] | None = None,
) -> str:
    """What a read route does: read the user, ask IAM (slow, not the database),
    read its data, answer; the session closes after the answer."""
    async with sessions() as db:
        try:
            await db.execute(select(Note.id).where(Note.id == 1))
            if in_transaction is not None:
                in_transaction.append(db.in_transaction())
            await wait()
            body = (await db.execute(select(Note.body).where(Note.id == 1))).scalar_one()
            await db.commit()
        except Exception:
            await db.rollback()
            raise
    return body


@pytest.mark.parametrize("cls", [AsyncSession, ReleasingAsyncSession])
def test_requests_waiting_on_another_service_hold_no_connection(tmp_path, cls) -> None:
    """Eight requests, a pool of two: each waits half a second on "IAM" between
    two reads. A plain session keeps its connection through the wait and the
    others time out on the pool; a releasing session gives it back."""

    async def scenario() -> tuple[list[Any], list[bool], int]:
        engine = await _engine(tmp_path, pool_size=2, timeout=1.0)
        sessions = _sessions(engine, cls)
        in_transaction: list[bool] = []

        async def slow_iam() -> None:
            await asyncio.sleep(0.5)

        async def pool_midway() -> int:
            await asyncio.sleep(0.25)  # every admitted request is waiting on "IAM"
            return engine.pool.checkedout()

        *results, midway = await asyncio.gather(
            *(_request(sessions, slow_iam, in_transaction) for _ in range(8)),
            pool_midway(),
            return_exceptions=True,
        )
        await engine.dispose()
        return results, in_transaction, midway

    results, in_transaction, midway = _run(scenario)
    failures = [r for r in results if isinstance(r, BaseException)]
    if cls is AsyncSession:
        # The reproduction: the pool runs dry while nobody uses the database.
        assert midway == 2
        assert failures, "a plain request session should exhaust the pool"
        assert any("QueuePool limit" in str(f) for f in failures)
    else:
        assert failures == []
        assert results == ["first"] * 8
        # While every request waits on IAM, none holds a connection.
        assert in_transaction == [False] * 8
        assert midway == 0


def test_a_read_returns_the_connection_and_ends_the_transaction(tmp_path) -> None:
    async def scenario() -> tuple[int, bool, str]:
        engine = await _engine(tmp_path)
        async with _sessions(engine, ReleasingAsyncSession)() as db:
            note = (await db.execute(select(Note).where(Note.id == 1))).scalar_one()
            checked_out, in_transaction = engine.pool.checkedout(), db.in_transaction()
            body = note.body  # still loaded: expire_on_commit is off
        await engine.dispose()
        return checked_out, in_transaction, body

    checked_out, in_transaction, body = _run(scenario)
    assert (checked_out, in_transaction, body) == (0, False, "first")


def test_every_read_entry_point_releases(tmp_path) -> None:
    async def scenario() -> list[int]:
        engine = await _engine(tmp_path)
        seen = []
        async with _sessions(engine, ReleasingAsyncSession)() as db:
            await db.scalar(select(Note.body))
            seen.append(engine.pool.checkedout())
            list(await db.scalars(select(Note.body)))
            seen.append(engine.pool.checkedout())
            await db.get(Note, 1)
            seen.append(engine.pool.checkedout())
            await db.execute(text("SELECT body FROM released_session_notes"))
            seen.append(engine.pool.checkedout())
        await engine.dispose()
        return seen

    assert _run(scenario) == [0, 0, 0, 0]


def test_a_write_keeps_its_transaction_until_the_request_ends(tmp_path) -> None:
    """Released reads never commit a write early: once the session wrote, the
    transaction (and its connection) stays, and a rollback still undoes it."""

    async def scenario() -> tuple[list[int], list[str]]:
        engine = await _engine(tmp_path)
        sessions = _sessions(engine, ReleasingAsyncSession)
        held = []
        async with sessions() as db:
            db.add(Note(id=2, body="pending"))
            await db.execute(select(Note.id))  # autoflush: the insert is sent
            held.append(engine.pool.checkedout())
            await db.execute(select(Note.id))
            held.append(engine.pool.checkedout())
            await db.rollback()
        async with sessions() as db:
            await db.execute(text("UPDATE released_session_notes SET body = 'x' WHERE id = 1"))
            await db.execute(select(Note.id))
            held.append(engine.pool.checkedout())
            await db.rollback()
        async with sessions() as db:
            bodies = list(await db.scalars(select(Note.body).order_by(Note.id)))
        await engine.dispose()
        return held, bodies

    held, bodies = _run(scenario)
    assert held == [1, 1, 1]
    assert bodies == ["first"]


def test_after_a_commit_reads_are_released_again(tmp_path) -> None:
    async def scenario() -> list[int]:
        engine = await _engine(tmp_path)
        seen = []
        async with _sessions(engine, ReleasingAsyncSession)() as db:
            db.add(Note(id=3, body="kept"))
            await db.commit()
            await db.execute(select(Note.id))
            seen.append(engine.pool.checkedout())
        await engine.dispose()
        return seen

    assert _run(scenario) == [0]


def test_explicit_and_locking_transactions_are_kept(tmp_path) -> None:
    """``begin()``, a savepoint, ``FOR UPDATE``, a locking or setting function,
    a raw connection and a dirty object all keep the transaction."""

    async def scenario() -> list[int]:
        engine = await _engine(tmp_path)
        sessions = _sessions(engine, ReleasingAsyncSession)
        seen = []
        async with sessions() as db:
            async with db.begin():
                await db.execute(select(Note.id))
                seen.append(engine.pool.checkedout())
        async with sessions() as db:
            await db.execute(select(Note.id))
            async with db.begin_nested():
                await db.execute(select(Note.id))
                seen.append(engine.pool.checkedout())
            await db.rollback()
        async with sessions() as db:
            await db.execute(select(Note.id).with_for_update())
            seen.append(engine.pool.checkedout())
            await db.rollback()
        async with sessions() as db:
            await db.execute(text("SELECT 1 /* pg_advisory_xact_lock */"))
            seen.append(engine.pool.checkedout())
            await db.rollback()
        async with sessions() as db:
            await db.connection()
            await db.execute(select(Note.id))
            seen.append(engine.pool.checkedout())
            await db.rollback()
        async with sessions() as db:
            note = await db.get(Note, 1)
            assert note is not None
            note.body = "edited"
            with db.no_autoflush:
                await db.execute(select(Note.id))
            seen.append(engine.pool.checkedout())
            await db.rollback()
        await engine.dispose()
        return seen

    assert _run(scenario) == [1, 1, 1, 1, 1, 1]


@pytest.mark.skipif(not POSTGRES_DSN, reason="NEXUS_TEST_POSTGRES_DSN is not set")
def test_no_connection_stays_idle_in_transaction_on_postgres(tmp_path) -> None:
    """PostgreSQL's own view, while every request waits on IAM."""
    marker = f"nexus-1785-{uuid4().hex[:8]}"

    async def scenario() -> list[int]:
        engine = await _engine(tmp_path, pool_size=4, timeout=2.0)
        app_engine = create_async_engine(
            POSTGRES_DSN,
            pool_size=4,
            max_overflow=0,
            connect_args={"server_settings": {"application_name": marker}},
        )
        sessions = _sessions(app_engine, ReleasingAsyncSession)
        counts: list[int] = []

        async def slow_iam() -> None:
            await asyncio.sleep(0.3)
            async with engine.connect() as probe:
                counts.append(
                    (
                        await probe.execute(
                            text(
                                "SELECT count(*) FROM pg_stat_activity WHERE "
                                "application_name = :name AND state = 'idle in transaction'"
                            ),
                            {"name": marker},
                        )
                    ).scalar_one()
                )

        await asyncio.gather(*(_request(sessions, slow_iam) for _ in range(4)))
        await app_engine.dispose()
        await engine.dispose()
        return counts

    assert _run(scenario) == [0, 0, 0, 0]

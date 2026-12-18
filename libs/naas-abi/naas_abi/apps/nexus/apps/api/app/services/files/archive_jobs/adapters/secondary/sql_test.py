"""The ``file_archive_jobs`` table (``0080_file_archive_jobs.sql``): made by its
migration, twice over, on SQLite and on PostgreSQL (``NEXUS_TEST_POSTGRES_DSN``), and
the job store written on it, held to the memory store's behaviour."""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import pytest_asyncio
from naas_abi.apps.nexus.apps.api.app.core.database import (
    run_migration_statements,
    split_statements,
)
from naas_abi.apps.nexus.apps.api.app.models import FileArchiveJobModel, UserModel
from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.adapters.secondary.memory import (  # noqa: E501
    InMemoryArchiveJobStore,
)
from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.adapters.secondary.sql import (
    SqlArchiveJobStore,
)
from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.port import (
    CANCELLED,
    EXPIRED,
    FAILED,
    PENDING,
    READY,
    RUNNING,
    ArchiveJob,
)
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

MIGRATION = Path(__file__).parents[6] / "migrations" / "0080_file_archive_jobs.sql"
POSTGRES_DSN = os.environ.get("NEXUS_TEST_POSTGRES_DSN")
T0 = datetime(2026, 12, 4, 9, 0, 0, 250)


def job(i: int, **fields) -> ArchiveJob:
    values = {
        "id": f"job-{i}",
        "user_id": "alice",
        "workspace_id": "ws-1",
        "scope": "workspace",
        "path": "naas_abi/workspace-drive/ws-1/reports",
        "filename": "reports.zip",
        "status": PENDING,
        "file_count": 4,
        "total_bytes": 25 * 1024**3,  # past 32 bits
        "done_files": 0,
        "done_bytes": 0,
        "created_at": T0 + timedelta(seconds=i),
        "updated_at": T0 + timedelta(seconds=i),
        "storage_key": f"naas_abi/.exports/alice/job-{i}.zip",
    }
    return ArchiveJob(**{**values, **fields})


async def _migrate(engine: AsyncEngine, dialect: str) -> None:
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync: UserModel.__table__.create(sync, checkfirst=True))
        for user_id in ("alice", "bob"):
            await conn.execute(
                UserModel.__table__.insert().values(
                    id=user_id, email=f"{user_id}@example.org", name=user_id
                )
            )
    for _ in range(2):  # at every start
        await run_migration_statements(split_statements(MIGRATION.read_text()), dialect, engine)


@asynccontextmanager
async def _engine(kind: str, tmp_path: Path) -> AsyncIterator[AsyncEngine]:
    """The migrated database: SQLite in a file, or PostgreSQL in a schema of its own,
    dropped after."""
    if kind == "sqlite":
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'nexus.sqlite'}")
        try:
            await _migrate(engine, "sqlite")
            yield engine
        finally:
            await engine.dispose()
        return
    if not POSTGRES_DSN:
        pytest.skip("Set NEXUS_TEST_POSTGRES_DSN to run 0080 on PostgreSQL")
    schema = f"nexus_0080_{uuid.uuid4().hex[:8]}"
    admin = create_async_engine(POSTGRES_DSN)
    async with admin.begin() as conn:
        await conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_async_engine(
        POSTGRES_DSN, connect_args={"server_settings": {"search_path": schema}}
    )
    try:
        await _migrate(engine, "postgresql")
        yield engine
    finally:
        await engine.dispose()
        async with admin.begin() as conn:
            await conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        await admin.dispose()


@pytest_asyncio.fixture(params=["sqlite", "postgresql"])
async def database(request, tmp_path):
    async with _engine(request.param, tmp_path) as engine:
        yield request.param, engine


@pytest_asyncio.fixture(params=["memory", "sqlite", "postgresql"])
async def store(request, tmp_path):
    if request.param == "memory":
        yield InMemoryArchiveJobStore()
        return
    async with _engine(request.param, tmp_path) as engine:
        yield SqlArchiveJobStore(lambda: engine)


async def _columns(engine: AsyncEngine) -> set[str]:
    async with engine.connect() as conn:
        return await conn.run_sync(
            lambda sync: {c["name"] for c in inspect(sync).get_columns("file_archive_jobs")}
        )


async def _indexes(engine: AsyncEngine) -> set[str]:
    async with engine.connect() as conn:
        return await conn.run_sync(
            lambda sync: {i["name"] for i in inspect(sync).get_indexes("file_archive_jobs")}
        )


async def test_the_migration_makes_the_table_of_the_model(database) -> None:
    _, engine = database
    assert await _columns(engine) == {c.name for c in FileArchiveJobModel.__table__.columns}
    assert await _indexes(engine) == {i.name for i in FileArchiveJobModel.__table__.indexes}


async def test_a_persons_jobs_go_with_them(database) -> None:
    dialect, engine = database
    store = SqlArchiveJobStore(lambda: engine)
    await store.create(job(1))
    async with engine.begin() as conn:
        if dialect == "sqlite":
            await conn.execute(text("PRAGMA foreign_keys=ON"))
        await conn.execute(text("DELETE FROM users WHERE id = 'alice'"))
    assert await store.get("job-1") is None


async def test_a_job_is_stored_as_it_was_given(store) -> None:
    given = job(1, workspace_id=None, scope="my")
    await store.create(given)
    assert await store.get("job-1") == given
    assert await store.get("job-2") is None


async def test_a_persons_list_is_theirs_newest_first_without_the_expired(store) -> None:
    await store.create(job(1))
    await store.create(job(2, status=READY, expires_at=T0 + timedelta(hours=24)))
    await store.create(job(3, status=READY, expires_at=T0 + timedelta(minutes=1)))
    await store.create(job(4, status=EXPIRED, expires_at=T0 - timedelta(hours=1)))
    await store.create(job(5, user_id="bob", storage_key="naas_abi/.exports/bob/job-5.zip"))
    now = T0 + timedelta(minutes=5)
    assert [j.id for j in await store.list_for_user("alice", now=now)] == ["job-2", "job-1"]
    assert [j.id for j in await store.list_for_user("bob", now=now)] == ["job-5"]


async def test_the_jobs_in_flight_are_counted_per_person(store) -> None:
    await store.create(job(1))
    await store.create(job(2, status=RUNNING))
    await store.create(job(3, status=READY))
    await store.create(job(4, user_id="bob"))
    assert await store.count_in_flight("alice") == 2
    assert await store.count_in_flight("carol") == 0


async def test_the_oldest_waiting_job_is_next_and_a_claim_is_won_once(store) -> None:
    await store.create(job(2))
    await store.create(job(1))
    await store.create(job(0, status=RUNNING))
    nxt = await store.next_pending()
    assert nxt is not None and nxt.id == "job-1"
    now = T0 + timedelta(minutes=1)
    claimed = await store.transition("job-1", (PENDING,), RUNNING, now=now, started_at=now)
    assert claimed is not None and (claimed.status, claimed.started_at) == (RUNNING, now)
    assert claimed.updated_at == now
    assert await store.transition("job-1", (PENDING,), RUNNING, now=now) is None
    assert (await store.next_pending()).id == "job-2"


async def test_progress_is_recorded_while_the_job_runs_only(store) -> None:
    await store.create(job(1, status=RUNNING))
    now = T0 + timedelta(seconds=30)
    assert await store.report_progress(
        "job-1", done_files=2, done_bytes=3 * 1024**3, now=now, file_count=5
    )
    found = await store.get("job-1")
    assert (found.done_files, found.done_bytes, found.file_count) == (2, 3 * 1024**3, 5)
    assert found.total_bytes == 25 * 1024**3 and found.updated_at == now
    await store.transition("job-1", (RUNNING,), CANCELLED, now=now)
    assert not await store.report_progress("job-1", done_files=3, done_bytes=1, now=now)
    assert not await store.report_progress("job-9", done_files=3, done_bytes=1, now=now)


async def test_a_job_ends_with_its_fields(store) -> None:
    await store.create(job(1, status=RUNNING))
    now = T0 + timedelta(minutes=2)
    ended = await store.transition(
        "job-1",
        (RUNNING,),
        FAILED,
        now=now,
        error_code="read_failed",
        finished_at=now,
        expires_at=now + timedelta(hours=24),
    )
    assert ended == replace(
        job(1),
        status=FAILED,
        error_code="read_failed",
        updated_at=now,
        finished_at=now,
        expires_at=now + timedelta(hours=24),
    )


async def test_what_the_purge_reads_and_forgets(store) -> None:
    await store.create(job(1, status=READY, expires_at=T0 + timedelta(hours=1)))
    await store.create(job(2, status=FAILED, expires_at=T0 + timedelta(hours=3)))
    await store.create(job(3, status=RUNNING, updated_at=T0 - timedelta(minutes=20)))
    await store.create(job(4, status=RUNNING, updated_at=T0))
    await store.create(job(5, status=EXPIRED, expires_at=T0 - timedelta(days=8)))
    await store.create(job(6, status=EXPIRED, expires_at=T0 - timedelta(days=1)))
    later = T0 + timedelta(hours=2)
    assert [j.id for j in await store.finished_until(later)] == ["job-1"]
    stale = await store.running_idle_since(T0 - timedelta(minutes=15))
    assert [j.id for j in stale] == ["job-3"]
    assert await store.delete_expired_before(T0 - timedelta(days=7)) == 1
    assert await store.get("job-5") is None and await store.get("job-6") is not None
    await store.delete("job-6")
    assert await store.get("job-6") is None

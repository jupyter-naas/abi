"""Workspace Tasks' tables are archived to object storage and dropped at start
(``workspace_tasks_archive``), on SQLite and on PostgreSQL (``NEXUS_TEST_POSTGRES_DSN``,
e.g. ``postgresql+asyncpg://user:pass@127.0.0.1:5432/db``; each test works in a schema of
its own, dropped after; ``NEXUS_TEST_REQUIRE_POSTGRES=1``, as in CI, fails instead of
skipping without it). ``make test-nexus-tasks-retirement`` runs it.

The tables are made as the removed migrations (0059 to 0062) left them."""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
import pytest_asyncio
from naas_abi.apps.nexus.apps.api.app.core import workspace_tasks_archive as archive
from naas_abi.apps.nexus.apps.api.app.core.workspace_tasks_archive import (
    ARCHIVE_ROOT,
    MANIFEST,
    TABLES,
    retire_workspace_tasks,
)
from naas_abi_core import logger
from naas_abi_core.services.object_storage.adapters.secondary.ObjectStorageSecondaryAdapterFS import (  # noqa: E501
    ObjectStorageSecondaryAdapterFS,
)
from naas_abi_core.services.object_storage.ObjectStoragePort import Exceptions
from naas_abi_core.services.object_storage.ObjectStorageService import ObjectStorageService
from sqlalchemy import event, inspect, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

POSTGRES_DSN = os.environ.get("NEXUS_TEST_POSTGRES_DSN")
NOW = datetime(2026, 12, 3, 10, 15, 0, tzinfo=UTC)
PREFIX = f"{ARCHIVE_ROOT}/20261203T101500Z"

# The tables as 0059 to 0062 left them, and what they reference.
SCHEMA = [
    "CREATE TABLE users (id VARCHAR PRIMARY KEY)",
    "CREATE TABLE workspaces (id VARCHAR PRIMARY KEY)",
    """CREATE TABLE task_iterations (
        id VARCHAR(48) PRIMARY KEY,
        workspace_id VARCHAR NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
        start_date DATE NOT NULL,
        goal VARCHAR(200) NOT NULL DEFAULT '',
        created_by VARCHAR REFERENCES users(id) ON DELETE SET NULL,
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_by VARCHAR REFERENCES users(id) ON DELETE SET NULL,
        updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        end_date DATE,
        UNIQUE (workspace_id, start_date))""",
    """CREATE TABLE tasks (
        id VARCHAR(48) PRIMARY KEY,
        workspace_id VARCHAR NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
        iteration_id VARCHAR(48) REFERENCES task_iterations(id) ON DELETE SET NULL,
        title VARCHAR(300) NOT NULL,
        content TEXT NOT NULL DEFAULT '',
        stage VARCHAR(32) NOT NULL DEFAULT 'inbox',
        priority VARCHAR(16),
        due_date DATE,
        labels TEXT NOT NULL DEFAULT '[]',
        assignee_ids TEXT NOT NULL DEFAULT '[]',
        archived_at TIMESTAMP,
        created_by VARCHAR REFERENCES users(id) ON DELETE SET NULL,
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_by VARCHAR REFERENCES users(id) ON DELETE SET NULL,
        updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        github_issue_url VARCHAR(500) NOT NULL DEFAULT '')""",
    """CREATE TABLE task_comments (
        id VARCHAR(48) PRIMARY KEY,
        workspace_id VARCHAR NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
        task_id VARCHAR(48) NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        author_id VARCHAR REFERENCES users(id) ON DELETE SET NULL,
        body TEXT NOT NULL,
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        parent_id VARCHAR(48) REFERENCES task_comments(id) ON DELETE CASCADE)""",
    """CREATE TABLE task_activity (
        id VARCHAR(48) PRIMARY KEY,
        workspace_id VARCHAR NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
        task_id VARCHAR(48) NOT NULL,
        actor_id VARCHAR REFERENCES users(id) ON DELETE SET NULL,
        field VARCHAR(32) NOT NULL,
        old_value TEXT,
        new_value TEXT,
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        task_title VARCHAR(300) NOT NULL DEFAULT '')""",
    """CREATE TABLE task_settings (
        workspace_id VARCHAR PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
        data TEXT NOT NULL DEFAULT '{}',
        updated_by VARCHAR REFERENCES users(id) ON DELETE SET NULL,
        updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP)""",
]

ROWS = [
    "INSERT INTO users (id) VALUES ('ada')",
    "INSERT INTO workspaces (id) VALUES ('ws-1'), ('ws-2')",
    "INSERT INTO task_iterations (id, workspace_id, start_date, goal, created_by, created_at,"
    " updated_at, end_date) VALUES ('it-1', 'ws-1', '2026-11-30', 'Ship', 'ada',"
    " '2026-11-30 09:00:00', '2026-11-30 09:00:00', '2026-12-06')",
    "INSERT INTO tasks (id, workspace_id, iteration_id, title, content, stage, priority,"
    " due_date, labels, assignee_ids, created_by, created_at, updated_at) VALUES"
    " ('t-1', 'ws-1', 'it-1', 'Write the spec', 'Line one\nline two   é', 'doing',"
    " 'high', '2026-12-04', '[\"docs\"]', '[\"ada\"]', 'ada', '2026-12-01 10:00:00',"
    " '2026-12-02 11:30:00'),"
    " ('t-2', 'ws-1', NULL, 'Backlog item', '', 'inbox', NULL, NULL, '[]', '[]', NULL,"
    " '2026-12-01 10:05:00', '2026-12-01 10:05:00'),"
    " ('t-3', 'ws-2', NULL, 'Other workspace', '', 'done', NULL, NULL, '[]', '[]', NULL,"
    " '2026-12-01 10:06:00', '2026-12-01 10:06:00')",
    "INSERT INTO task_comments (id, workspace_id, task_id, author_id, body, created_at,"
    " parent_id) VALUES ('c-1', 'ws-1', 't-1', 'ada', 'First', '2026-12-01 11:00:00', NULL),"
    " ('c-2', 'ws-1', 't-1', NULL, 'A reply', '2026-12-01 11:01:00', 'c-1')",
    "INSERT INTO task_activity (id, workspace_id, task_id, actor_id, field, old_value,"
    " new_value, created_at, task_title) VALUES ('a-1', 'ws-1', 't-1', 'ada', 'stage',"
    " '\"inbox\"', '\"doing\"', '2026-12-01 12:00:00', 'Write the spec'),"
    " ('a-2', 'ws-1', 't-gone', 'ada', 'deleted', NULL, NULL, '2026-12-01 12:01:00',"
    " 'A deleted task')",
    "INSERT INTO task_settings (workspace_id, data, updated_at) VALUES"
    ' (\'ws-1\', \'{"stages": ["inbox", "doing", "done"]}\', \'2026-12-01 09:00:00\')',
]
COUNTS = {
    "task_comments": 2,
    "task_activity": 2,
    "tasks": 3,
    "task_iterations": 1,
    "task_settings": 1,
}


class Storage:
    """Object storage in memory, as the step uses it."""

    def __init__(self, *, refuse: bool = False, slow: float = 0.0) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}
        self.refuse = refuse
        self.slow = slow
        self.puts = 0
        self.writing = threading.Event()

    def put_object(self, prefix: str, key: str, content: bytes) -> None:
        self.writing.set()
        if self.slow:
            time.sleep(self.slow)
        if self.refuse:
            raise PermissionError("object storage refused the write")
        self.puts += 1
        self.objects[(prefix, key)] = content

    def get_object(self, prefix: str, key: str) -> bytes:
        try:
            return self.objects[(prefix, key)]
        except KeyError:
            raise Exceptions.ObjectNotFound(f"{prefix}/{key}") from None

    def delete_object(self, prefix: str, key: str) -> None:
        self.objects.pop((prefix, key), None)

    def prefixes(self) -> set[str]:
        return {prefix for prefix, _ in self.objects}

    def lines(self, key: str, prefix: str = PREFIX) -> list[dict]:
        return [json.loads(line) for line in self.objects[(prefix, key)].splitlines()]


class Truncating(Storage):
    """Reads back one line less than it was given for ``tasks``."""

    def get_object(self, prefix: str, key: str) -> bytes:
        data = super().get_object(prefix, key)
        if key == "tasks.jsonl":
            return b"".join(data.splitlines(keepends=True)[:-1])
        return data


def _given(storage: Storage | None) -> Callable[[], Storage | None]:
    def get() -> Storage | None:
        return storage

    return get


def _never() -> None:
    raise AssertionError("object storage asked for with no row to archive")


async def _run(engine: AsyncEngine, statements: list[str]) -> None:
    async with engine.begin() as conn:
        for statement in statements:
            await conn.execute(text(statement))


async def _tables(engine: AsyncEngine) -> set[str]:
    async with engine.connect() as conn:
        return await conn.run_sync(lambda sync: set(inspect(sync).get_table_names()))


async def _count(engine: AsyncEngine, table: str) -> int:
    async with engine.connect() as conn:
        return (await conn.execute(text(f"SELECT COUNT(*) FROM {table}"))).scalar_one()


def _task_tables(names: set[str]) -> set[str]:
    return {name for name in names if name.startswith("task")}


@pytest_asyncio.fixture(params=["sqlite", "postgresql"])
async def database(request, tmp_path) -> AsyncIterator[Callable[[], AsyncEngine]]:
    """A factory of engines on one empty database (several engines: several starts)."""
    engines: list[AsyncEngine] = []
    if request.param == "sqlite":
        url = f"sqlite+aiosqlite:///{tmp_path / 'nexus.sqlite'}"

        def make() -> AsyncEngine:
            engines.append(create_async_engine(url))
            return engines[-1]

        try:
            yield make
        finally:
            for engine in engines:
                await engine.dispose()
        return
    if not POSTGRES_DSN:
        if os.environ.get("NEXUS_TEST_REQUIRE_POSTGRES") == "1":
            pytest.fail("NEXUS_TEST_REQUIRE_POSTGRES is set and NEXUS_TEST_POSTGRES_DSN is not")
        pytest.skip("Set NEXUS_TEST_POSTGRES_DSN to run the archive step on PostgreSQL")
    schema = f"nexus_tasks_{uuid.uuid4().hex[:8]}"
    admin = create_async_engine(POSTGRES_DSN)
    async with admin.begin() as conn:
        await conn.execute(text(f"CREATE SCHEMA {schema}"))

    def make_pg() -> AsyncEngine:
        engines.append(
            create_async_engine(
                POSTGRES_DSN, connect_args={"server_settings": {"search_path": schema}}
            )
        )
        return engines[-1]

    try:
        yield make_pg
    finally:
        for engine in engines:
            await engine.dispose()
        async with admin.begin() as conn:
            await conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        await admin.dispose()


@pytest.fixture
def logged() -> Iterator[list[tuple[str, str, str]]]:
    """What the step logs through the core logger (as the API's other start steps: the
    API's standard logging keeps WARNING and above only): (level, module, message)."""
    lines: list[tuple[str, str, str]] = []
    sink = logger.add(
        lambda message: lines.append(
            (message.record["level"].name, message.record["name"], message.record["message"])
        ),
        level="DEBUG",
    )
    try:
        yield lines
    finally:
        logger.remove(sink)


def _warned(logged: list[tuple[str, str, str]]) -> list[str]:
    return [message for level, _name, message in logged if level == "WARNING"]


@pytest_asyncio.fixture
async def filled(database) -> AsyncEngine:
    engine = database()
    await _run(engine, SCHEMA + ROWS)
    return engine


async def test_rows_are_archived_then_every_table_is_dropped(filled, logged) -> None:
    storage = Storage()

    outcome = await retire_workspace_tasks(filled, _given(storage), now=lambda: NOW)

    assert outcome.error is None
    assert outcome.archive == PREFIX
    assert outcome.rows == COUNTS
    assert outcome.dropped == list(TABLES)
    assert _task_tables(await _tables(filled)) == set()
    assert await _tables(filled) == {"users", "workspaces"}

    assert storage.prefixes() == {PREFIX}
    assert {key for _, key in storage.objects} == {f"{t}.jsonl" for t in TABLES} | {MANIFEST}
    for table, count in COUNTS.items():
        assert len(storage.lines(f"{table}.jsonl")) == count
    manifest = json.loads(storage.objects[(PREFIX, MANIFEST)])
    assert manifest["archived_at"] == "2026-12-03T10:15:00+00:00"
    assert manifest["format"] == "jsonl"
    assert manifest["abi_version"]
    assert {t: m["rows"] for t, m in manifest["tables"].items()} == COUNTS
    columns = [c["name"] for c in manifest["tables"]["tasks"]["columns"]]
    assert columns[:4] == ["id", "workspace_id", "iteration_id", "title"]
    assert "github_issue_url" in columns

    # Column names as keys, dates and times in ISO 8601, text kept as it was.
    task = next(row for row in storage.lines("tasks.jsonl") if row["id"] == "t-1")
    assert task["title"] == "Write the spec"
    assert task["content"] == "Line one\nline two   é"
    assert task["due_date"] == "2026-12-04"
    assert task["created_at"] == "2026-12-01T10:00:00"
    assert task["archived_at"] is None
    iteration = storage.lines("task_iterations.jsonl")[0]
    assert (iteration["start_date"], iteration["end_date"]) == ("2026-11-30", "2026-12-06")
    reply = next(row for row in storage.lines("task_comments.jsonl") if row["id"] == "c-2")
    assert reply["parent_id"] == "c-1"
    gone = next(row for row in storage.lines("task_activity.jsonl") if row["id"] == "a-2")
    assert gone["task_title"] == "A deleted task"

    # One line at the end, at INFO, through the core logger.
    assert [level for level, name, _ in logged if name == archive.__name__] == ["INFO"]
    finished = [message for _, name, message in logged if name == archive.__name__]
    assert PREFIX in finished[0] and "9 rows" in finished[0] and "tasks 3" in finished[0]


async def test_a_second_start_does_nothing(filled) -> None:
    storage = Storage()
    await retire_workspace_tasks(filled, _given(storage), now=lambda: NOW)
    objects = dict(storage.objects)

    again = await retire_workspace_tasks(filled, _never, now=lambda: NOW)

    assert (again.dropped, again.archive, again.error) == ([], None, None)
    assert storage.objects == objects


async def test_empty_tables_are_dropped_with_no_archive(database, logged) -> None:
    engine = database()
    await _run(engine, SCHEMA)

    outcome = await retire_workspace_tasks(engine, _never)

    assert outcome.dropped == list(TABLES)
    assert outcome.archive is None and outcome.error is None
    assert await _tables(engine) == {"users", "workspaces"}
    assert [(level, "no archive" in message) for level, _name, message in logged] == [
        ("INFO", True)
    ]


async def test_no_table_no_work(database) -> None:
    engine = database()
    await _run(engine, SCHEMA[:2])
    outcome = await retire_workspace_tasks(engine, _never)
    assert (outcome.dropped, outcome.archive, outcome.error) == ([], None, None)


async def test_only_the_tables_that_exist_are_archived(database) -> None:
    engine = database()
    # A database from before 0060: no task_settings.
    await _run(engine, SCHEMA[:-1] + ROWS[:-1])
    storage = Storage()

    outcome = await retire_workspace_tasks(engine, _given(storage), now=lambda: NOW)

    assert outcome.dropped == [t for t in TABLES if t != "task_settings"]
    manifest = json.loads(storage.objects[(PREFIX, MANIFEST)])
    assert "task_settings" not in manifest["tables"]
    assert _task_tables(await _tables(engine)) == set()


async def test_an_empty_table_among_full_ones_is_archived_empty(database) -> None:
    engine = database()
    await _run(engine, SCHEMA + [r for r in ROWS if "task_settings" not in r])
    storage = Storage()

    await retire_workspace_tasks(engine, _given(storage), now=lambda: NOW)

    assert storage.objects[(PREFIX, "task_settings.jsonl")] == b""
    manifest = json.loads(storage.objects[(PREFIX, MANIFEST)])
    assert manifest["tables"]["task_settings"]["rows"] == 0


@pytest.mark.parametrize(
    ("storage", "error"),
    [
        (Storage(refuse=True), "refused the write"),
        (Truncating(), "reads back 2 lines, not 3"),
        (None, "no object storage"),
    ],
    ids=["refused", "check-fails", "no-storage"],
)
async def test_a_failed_archive_keeps_every_table_and_row(filled, logged, storage, error) -> None:

    outcome = await retire_workspace_tasks(filled, _given(storage), now=lambda: NOW)

    assert outcome.error is not None and error in outcome.error
    assert outcome.dropped == []
    assert _task_tables(await _tables(filled)) == set(TABLES)
    for table, count in COUNTS.items():
        assert await _count(filled, table) == count
    assert any(error in m and "next start" in m for m in _warned(logged))
    # What was written of the archive is deleted: no folder without its manifest.
    if storage is not None:
        assert storage.objects == {}

    # The next start, with storage that works, archives and drops them.
    working = Storage()
    retried = await retire_workspace_tasks(filled, _given(working), now=lambda: NOW)
    assert retried.rows == COUNTS
    assert _task_tables(await _tables(filled)) == set()


async def test_two_starts_at_once_write_one_archive_and_lose_no_row(database) -> None:
    first, second = database(), database()
    await _run(first, SCHEMA + ROWS)
    storage = Storage(slow=0.2)

    async def later_start():
        # Starts while the first one writes its archive.
        await asyncio.to_thread(storage.writing.wait, 10)
        return await retire_workspace_tasks(second, _given(storage), now=lambda: NOW)

    one, two = await asyncio.gather(
        retire_workspace_tasks(first, _given(storage), now=lambda: NOW), later_start()
    )

    assert one.error is None and two.error is None
    assert one.rows == COUNTS and one.dropped == list(TABLES)
    assert (two.dropped, two.archive) == ([], None)
    assert storage.prefixes() == {PREFIX}
    assert storage.puts == len(TABLES) + 1
    assert _task_tables(await _tables(first)) == set()


async def test_a_write_during_the_archive_waits_and_lands_nowhere(database) -> None:
    """A process still on the old version writes a task while the archive is written:
    it waits for the step's transaction, then finds no table. No row is archived
    without it, or dropped after it."""
    starting, writer = database(), database()
    await _run(starting, SCHEMA + ROWS)
    storage = Storage(slow=0.3)

    async def write_a_task() -> Exception | None:
        await asyncio.to_thread(storage.writing.wait, 10)
        try:
            async with writer.begin() as conn:
                await conn.execute(
                    text("INSERT INTO tasks (id, workspace_id, title) VALUES ('late', 'ws-1', 'x')")
                )
        except Exception as exc:  # noqa: BLE001 - the table went
            return exc
        return None

    outcome, failed = await asyncio.gather(
        retire_workspace_tasks(starting, _given(storage), now=lambda: NOW), write_a_task()
    )

    assert outcome.rows == COUNTS
    assert failed is not None
    assert "tasks" in str(failed)
    assert "late" not in {row["id"] for row in storage.lines("tasks.jsonl")}


async def test_the_engines_object_storage_takes_the_archive(filled, tmp_path: Path) -> None:
    """The archive under ``.nexus/`` in the object storage service, on its filesystem
    adapter: a "." segment is a plain path for it."""
    store = ObjectStorageService(ObjectStorageSecondaryAdapterFS(str(tmp_path / "storage")))

    outcome = await retire_workspace_tasks(filled, lambda: store, now=lambda: NOW)

    assert outcome.error is None
    folder = tmp_path / "storage" / PREFIX
    assert sorted(p.name for p in folder.iterdir()) == sorted(
        [f"{t}.jsonl" for t in TABLES] + [MANIFEST]
    )
    assert len((folder / "tasks.jsonl").read_bytes().splitlines()) == 3


def _statements(engine: AsyncEngine) -> list[str]:
    """The SQL the engine sends from now on."""
    sent: list[str] = []

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def record(_conn, _cursor, statement, *_args) -> None:
        sent.append(statement.strip().upper())

    return sent


async def test_a_commit_that_fails_after_the_server_committed_keeps_the_archive(
    filled, monkeypatch, logged
) -> None:
    """The connection is lost after the server committed: the tables are gone, and the
    archive is the only copy of the rows. It stays."""
    real = archive._commit

    async def committed_then_lost(conn, transaction) -> None:
        await real(conn, transaction)
        raise ConnectionError("connection lost after the COMMIT")

    monkeypatch.setattr(archive, "_commit", committed_then_lost)
    storage = Storage()

    outcome = await retire_workspace_tasks(filled, _given(storage), now=lambda: NOW)

    assert outcome.error is None
    assert (outcome.archive, outcome.rows, outcome.dropped) == (PREFIX, COUNTS, list(TABLES))
    assert _task_tables(await _tables(filled)) == set()
    assert {key for _, key in storage.objects} == {f"{t}.jsonl" for t in TABLES} | {MANIFEST}
    assert any("connection lost" in m and PREFIX in m for m in _warned(logged))


async def test_a_commit_that_fails_before_it_lands_keeps_the_rows_and_frees_the_tables(
    database, monkeypatch
) -> None:
    """``database is locked`` at the COMMIT: the transaction is ended (no write lock is
    kept), the tables and rows stay, the archive goes, and the next start works."""
    engine, other = database(), database()
    await _run(engine, SCHEMA + ROWS)
    sent = _statements(engine)

    async def locked(conn, transaction) -> None:
        raise RuntimeError("database is locked")

    monkeypatch.setattr(archive, "_commit", locked)
    storage = Storage()

    outcome = await retire_workspace_tasks(engine, _given(storage), now=lambda: NOW)

    assert outcome.error is not None and "database is locked" in outcome.error
    assert _task_tables(await _tables(engine)) == set(TABLES)
    for table, count in COUNTS.items():
        assert await _count(engine, table) == count
    assert storage.objects == {}
    if engine.dialect.name == "sqlite":
        # The step's transaction, ended after its DROPs.
        last_drop = max(i for i, sql in enumerate(sent) if sql.startswith("DROP TABLE"))
        assert "ROLLBACK" in sent[last_drop:]
    # Another process writes at once: no transaction of the step holds the tables.
    await asyncio.wait_for(_run(other, ["INSERT INTO workspaces (id) VALUES ('ws-3')"]), timeout=10)

    monkeypatch.undo()
    retried = await retire_workspace_tasks(engine, _given(Storage()), now=lambda: NOW)
    assert retried.rows == COUNTS and retried.error is None


async def test_when_a_failed_commit_cannot_be_checked_the_archive_stays(
    filled, monkeypatch
) -> None:
    async def lost(conn, transaction) -> None:
        raise ConnectionError("connection lost at the COMMIT")

    async def unknown(engine, tables) -> None:
        return None

    monkeypatch.setattr(archive, "_commit", lost)
    monkeypatch.setattr(archive, "_still_there", unknown)
    storage = Storage()

    outcome = await retire_workspace_tasks(filled, _given(storage), now=lambda: NOW)

    assert outcome.error is not None and "connection lost" in outcome.error
    assert outcome.archive == PREFIX
    assert (PREFIX, MANIFEST) in storage.objects


def test_an_incomplete_archive_loses_its_manifest_first() -> None:
    deleted: list[str] = []

    class Recording(Storage):
        def delete_object(self, prefix: str, key: str) -> None:
            deleted.append(key)

    archive._delete(_given(Recording()), PREFIX, ["tasks.jsonl", "task_settings.jsonl", MANIFEST])

    assert deleted == [MANIFEST, "task_settings.jsonl", "tasks.jsonl"]

"""Workspace Tasks' tables, archived to object storage and dropped, at start.

Workspace Tasks was removed (its routes, its agent, its feature). Its five tables stay in a
database it ran on: the first start of this version archives their rows, then drops them.
Rows are not moved to the work service's board.

- No table: nothing to do.
- The tables that exist are all empty: they are dropped, no archive is written.
- Rows in any of them: each table that exists is written as JSON Lines (one object per
  row, column names as keys, dates and times in ISO 8601) with a ``manifest.json`` (each
  table's columns and row count, the time, the ABI version), under
  ``.nexus/archive/workspace_tasks/<UTC time>/`` in the engine's object storage. A path
  segment that starts with "." is read-only over HTTP; the platform admin reads it in
  System Files. Each file is read back and its lines counted against its rows; then the
  tables are dropped.

No row is lost. The read, the archive, the check and the drop are one transaction that
holds the tables: on PostgreSQL an advisory lock (a second start waits, then finds no
table) and ``LOCK TABLE ... IN ACCESS EXCLUSIVE MODE``; on SQLite ``BEGIN IMMEDIATE``.
When the archive or its check fails, the transaction rolls back and the tables stay, a
warning names the error, what was written of the archive is deleted (the manifest first),
and the API starts; the next start tries again.

When the COMMIT itself fails, the database may have dropped the tables all the same (a
connection lost after the server committed). The archive is deleted only when a new
connection finds every table still there; otherwise it stays, and the warning names it.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Any, Protocol

from naas_abi_core import logger
from sqlalchemy import Date, DateTime, Time, inspect, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncTransaction

# In an order the foreign keys allow to drop them.
TABLES: tuple[str, ...] = (
    "task_comments",
    "task_activity",
    "tasks",
    "task_iterations",
    "task_settings",
)
ARCHIVE_ROOT = ".nexus/archive/workspace_tasks"
MANIFEST = "manifest.json"
# PostgreSQL's advisory lock for the step (any constant: the starts of one database agree).
_ADVISORY_LOCK = 0x7461736B73  # "tasks"
# SQLite: how long a second start waits for the first one's transaction.
_SQLITE_BUSY_MS = 120_000


class ArchiveStorage(Protocol):
    """What the step needs of the engine's object storage."""

    def put_object(self, prefix: str, key: str, content: bytes) -> None: ...

    def get_object(self, prefix: str, key: str) -> bytes: ...

    def delete_object(self, prefix: str, key: str) -> None: ...


class ArchiveError(RuntimeError):
    """The archive could not be written or did not read back as written."""


@dataclass
class Outcome:
    # The tables dropped, and with rows, where their archive is and how many rows each had.
    dropped: list[str] = field(default_factory=list)
    archive: str | None = None
    rows: dict[str, int] = field(default_factory=dict)
    # When nothing was dropped: why (the error), else None.
    error: str | None = None


def _value(value: Any) -> Any:
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).hex()
    return str(value)


def _jsonl(rows: list[dict[str, Any]]) -> bytes:
    # json.dumps escapes every control character: a line is one row.
    return "".join(
        json.dumps(row, ensure_ascii=False, default=_value) + "\n" for row in rows
    ).encode()


def _abi_version() -> str:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("naas-abi")
    except PackageNotFoundError:
        return "unknown"


async def _present(conn: AsyncConnection) -> list[str]:
    return await conn.run_sync(
        lambda sync: [table for table in TABLES if inspect(sync).has_table(table)]
    )


@dataclass
class _Table:
    columns: list[str]
    types: dict[str, str]
    rows: list[dict[str, Any]]


def _iso(value: Any, kind: Any) -> Any:
    """A date or time column's value in ISO 8601. SQLite returns the text it stores
    (``2026-12-01 10:00:00``); PostgreSQL returns dates and times."""
    if not isinstance(value, str):
        return value
    try:
        if isinstance(kind, DateTime):
            return datetime.fromisoformat(value).isoformat()
        if isinstance(kind, Date):
            return date.fromisoformat(value).isoformat()
        if isinstance(kind, Time):
            return time.fromisoformat(value).isoformat()
    except ValueError:
        pass
    return value


async def _read(conn: AsyncConnection, table: str) -> _Table:
    kinds = await conn.run_sync(
        lambda sync: {column["name"]: column["type"] for column in inspect(sync).get_columns(table)}
    )
    result = await conn.execute(text(f'SELECT * FROM "{table}"'))  # noqa: S608 - TABLES only
    columns = list(result.keys())
    rows = [
        {column: _iso(value, kinds.get(column)) for column, value in zip(columns, row, strict=True)}
        for row in result.all()
    ]
    return _Table(columns, {c: str(kinds[c]) for c in columns if c in kinds}, rows)


def _check(storage: ArchiveStorage, prefix: str, key: str, rows: int) -> None:
    data = storage.get_object(prefix, key)
    lines = data.count(b"\n")
    if lines != rows:
        raise ArchiveError(f"{prefix}/{key} reads back {lines} lines, not {rows}")
    for line in data.splitlines():
        json.loads(line)


def _write(
    storage: ArchiveStorage,
    prefix: str,
    tables: dict[str, _Table],
    at: datetime,
    written: list[str],
) -> None:
    """Each table's JSON Lines, then the manifest; each read back and checked."""
    manifest: dict[str, Any] = {
        "archived_at": at.isoformat(),
        "abi_version": _abi_version(),
        "format": "jsonl",
        "tables": {},
    }
    for name, table in tables.items():
        key = f"{name}.jsonl"
        storage.put_object(prefix, key, _jsonl(table.rows))
        written.append(key)
        _check(storage, prefix, key, len(table.rows))
        manifest["tables"][name] = {
            "file": key,
            "columns": [
                {"name": column, "type": table.types.get(column, "")} for column in table.columns
            ],
            "rows": len(table.rows),
        }
    body = json.dumps(manifest, indent=2).encode()
    storage.put_object(prefix, MANIFEST, body)
    written.append(MANIFEST)
    if json.loads(storage.get_object(prefix, MANIFEST)) != manifest:
        raise ArchiveError(f"{prefix}/{MANIFEST} does not read back as written")


async def _archive_and_drop(
    conn: AsyncConnection,
    storage: Callable[[], ArchiveStorage | None],
    now: Callable[[], datetime],
    outcome: Outcome,
    written: list[str],
) -> None:
    """In the caller's transaction, which holds the tables."""
    present = await _present(conn)
    if not present:
        return
    tables = {table: await _read(conn, table) for table in present}
    rows = {name: len(table.rows) for name, table in tables.items()}
    if any(rows.values()):
        store = storage()
        if store is None:
            raise ArchiveError("no object storage to archive the rows to")
        at = now().astimezone(UTC)
        prefix = f"{ARCHIVE_ROOT}/{at.strftime('%Y%m%dT%H%M%SZ')}"
        outcome.archive = prefix
        outcome.rows = rows
        await asyncio.to_thread(_write, store, prefix, tables, at, written)
    for table in present:
        await conn.execute(text(f'DROP TABLE IF EXISTS "{table}"'))
    outcome.dropped = present


@dataclass
class _Commit:
    # Set just before the COMMIT is sent: after it, the tables may be gone.
    sent: bool = False


async def _commit(conn: AsyncConnection, transaction: AsyncTransaction | None) -> None:
    """Sends the COMMIT: the transaction's (PostgreSQL), or the statement (SQLite)."""
    if transaction is not None:
        await transaction.commit()
    else:
        await conn.exec_driver_sql("COMMIT")


async def _postgresql(
    conn: AsyncConnection, step: Callable[[AsyncConnection], Any], commit: _Commit
) -> None:
    transaction = await conn.begin()
    try:
        # A second start waits here, then finds no table.
        await conn.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _ADVISORY_LOCK})
        present = await _present(conn)
        if present:
            names = ", ".join(f'"{table}"' for table in present)
            await conn.execute(text(f"LOCK TABLE {names} IN ACCESS EXCLUSIVE MODE"))
        await step(conn)
    except BaseException:
        await transaction.rollback()
        raise
    commit.sent = True
    await _commit(conn, transaction)


async def _sqlite(
    conn: AsyncConnection, step: Callable[[AsyncConnection], Any], commit: _Commit
) -> None:
    # The driver's own transactions off: this one is ``BEGIN IMMEDIATE`` (the write lock
    # first), so a second start waits for it, then finds no table.
    conn = await conn.execution_options(isolation_level="AUTOCOMMIT")
    await conn.exec_driver_sql(f"PRAGMA busy_timeout = {_SQLITE_BUSY_MS}")
    await conn.exec_driver_sql("BEGIN IMMEDIATE")
    try:
        await step(conn)
    except BaseException:
        await conn.exec_driver_sql("ROLLBACK")
        raise
    commit.sent = True
    try:
        await _commit(conn, None)
    except BaseException:
        # A COMMIT that failed (``database is locked``) leaves the transaction open on
        # this AUTOCOMMIT connection, and with it the write lock: end it.
        try:
            await conn.exec_driver_sql("ROLLBACK")
        except Exception:  # noqa: BLE001 - no transaction left: the COMMIT went through
            pass
        raise


async def _still_there(engine: AsyncEngine, tables: list[str]) -> bool | None:
    """After a failed COMMIT: True when every table is still there (rolled back), False
    when none is (committed), None when a new connection cannot tell."""
    try:
        async with engine.connect() as conn:
            present = set(await _present(conn))
    except Exception:  # noqa: BLE001 - unknown: the archive stays
        return None
    if all(table in present for table in tables):
        return True
    if not any(table in present for table in tables):
        return False
    return None


def _delete(storage: Callable[[], ArchiveStorage | None], prefix: str, keys: list[str]) -> None:
    """The manifest first (written last): a folder with a manifest is a whole archive."""
    store = storage()
    if store is None:
        return
    for key in reversed(keys):
        try:
            store.delete_object(prefix, key)
        except Exception:  # noqa: BLE001 - an incomplete archive has no manifest
            logger.warning(f"Could not delete {prefix}/{key} of an incomplete archive")


async def retire_workspace_tasks(
    engine: AsyncEngine,
    storage: Callable[[], ArchiveStorage | None],
    *,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> Outcome:
    """Archive Workspace Tasks' rows and drop its tables (the module's docstring). Never
    raises: an error leaves the tables as they were, logged, in ``Outcome.error``.
    ``storage`` gives the engine's object storage, or None without one; it is only asked
    for when there are rows."""
    outcome = Outcome()
    written: list[str] = []
    commit = _Commit()

    async def step(conn: AsyncConnection) -> None:
        await _archive_and_drop(conn, storage, now, outcome, written)

    try:
        async with engine.connect() as conn:
            if engine.dialect.name == "sqlite":
                await _sqlite(conn, step, commit)
            else:
                await _postgresql(conn, step, commit)
    except Exception as exc:  # noqa: BLE001 - the API starts; the next start tries again
        error = f"{type(exc).__name__}: {exc}"
        if commit.sent:
            return await _after_failed_commit(engine, storage, outcome, written, error)
        if outcome.archive and written:
            await asyncio.to_thread(_delete, storage, outcome.archive, written)
        logger.warning(
            f"Workspace Tasks' tables were not archived and stay as they are ({error}). "
            "The next start tries again."
        )
        return Outcome(error=error)
    # One line at the end, through the core logger (as the other start steps): the API's
    # standard logging keeps WARNING and above only.
    if outcome.archive:
        counts = ", ".join(f"{table} {count}" for table, count in outcome.rows.items())
        logger.info(
            f"Workspace Tasks retired: {sum(outcome.rows.values())} rows archived to "
            f"{outcome.archive} ({counts}), tables dropped: {', '.join(outcome.dropped)}"
        )
    elif outcome.dropped:
        logger.info(
            "Workspace Tasks retired: its tables had no rows, dropped with no archive: "
            + ", ".join(outcome.dropped)
        )
    return outcome


async def _after_failed_commit(
    engine: AsyncEngine,
    storage: Callable[[], ArchiveStorage | None],
    outcome: Outcome,
    written: list[str],
    error: str,
) -> Outcome:
    """The COMMIT failed: the tables may be dropped all the same. The archive is the only
    copy of the rows then, so it is deleted only when every table is still there."""
    there = await _still_there(engine, outcome.dropped)
    if there is False:
        archived = f"; their rows are archived to {outcome.archive}" if outcome.archive else ""
        logger.warning(
            f"Workspace Tasks retired, though the COMMIT reported an error ({error}): the "
            f"tables are dropped{archived}"
        )
        return outcome
    if there is True:
        if outcome.archive and written:
            await asyncio.to_thread(_delete, storage, outcome.archive, written)
        logger.warning(
            "Workspace Tasks' tables were not archived and stay as they are (the COMMIT "
            f"failed: {error}). The next start tries again."
        )
        return Outcome(error=error)
    kept = f" The archive stays at {outcome.archive}." if outcome.archive else ""
    logger.warning(
        f"Workspace Tasks: the COMMIT failed ({error}) and whether the tables were dropped "
        f"is not known.{kept} The next start archives what is left again."
    )
    return Outcome(error=error, archive=outcome.archive, rows=outcome.rows)


__all__ = [
    "ARCHIVE_ROOT",
    "MANIFEST",
    "TABLES",
    "ArchiveError",
    "ArchiveStorage",
    "Outcome",
    "retire_workspace_tasks",
]

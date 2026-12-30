"""
NEXUS Database Module

PostgreSQL-only async database with SQLAlchemy 2.0 ORM.
Uses asyncpg for production-grade performance.
"""

import os
import re
from collections.abc import AsyncGenerator
from typing import Any

from naas_abi.apps.nexus.apps.api.app.core.config import settings
from naas_abi.apps.nexus.apps.api.app.core.released_session import (
    ReleasingAsyncSession,
    ping_outside_a_transaction,
)
from naas_abi_core.engine.api_workers import current_api_workers, per_process_pool
from naas_abi_core.engine.pool_budget import PoolShare
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

# SQLite-only: rewrite Postgres-style `ADD COLUMN IF NOT EXISTS` (which SQLite
# rejects with a syntax error) to plain `ADD COLUMN`. The migration runner
# already catches the duplicate-column error on idempotent re-runs.
_SQLITE_ADD_COLUMN_RE = re.compile(
    r"\bADD\s+COLUMN\s+IF\s+NOT\s+EXISTS\b",
    re.IGNORECASE,
)
# SQLite has no ``DROP COLUMN IF EXISTS``: the runner drops ``IF EXISTS`` and skips
# a column already gone (``_DROP_COLUMN_RE``).
_SQLITE_DROP_COLUMN_RE = re.compile(
    r"\bDROP\s+COLUMN\s+IF\s+EXISTS\b",
    re.IGNORECASE,
)

# Postgres lets you stack multiple ADD COLUMN clauses in one ALTER TABLE.
# SQLite requires one ALTER TABLE per column.
_ALTER_TABLE_PREFIX_RE = re.compile(
    r"^\s*(ALTER\s+TABLE\s+\S+)\s+(.*)$",
    re.IGNORECASE | re.DOTALL,
)
_ADD_COLUMN_SEP_RE = re.compile(
    r",\s*ADD\s+COLUMN\s+",
    re.IGNORECASE,
)

# SQLite has no equivalent for `COMMENT ON {COLUMN,TABLE} ...` — drop these
# silently on the SQLite path.
_COMMENT_ON_RE = re.compile(
    r"^\s*COMMENT\s+ON\s+",
    re.IGNORECASE,
)

# SQLite doesn't support `ALTER TABLE ... ALTER COLUMN ...` in any form
# (SET DEFAULT / DROP DEFAULT / SET NOT NULL / TYPE). For dev these are
# almost always cosmetic adjustments to defaults — drop them rather than
# fail or require a full table-rewrite.
_ALTER_COLUMN_RE = re.compile(
    r"^\s*ALTER\s+TABLE\s+\S+\s+ALTER\s+COLUMN\b",
    re.IGNORECASE,
)

# SQLite doesn't support `ALTER TABLE ... ADD/DROP CONSTRAINT ...` on
# existing tables (constraints can only be declared at CREATE TABLE time).
# Drop these on the SQLite path — they're a Postgres-only feature.
_ALTER_CONSTRAINT_RE = re.compile(
    r"^\s*ALTER\s+TABLE\s+\S+\s+(ADD|DROP)\s+CONSTRAINT\b",
    re.IGNORECASE,
)


# ``DO $$ ... $$``: a PostgreSQL block (a guarded copy, say). SQLite has nothing like it:
# the runner skips it there (the migration says what that leaves out).
_DO_BLOCK_RE = re.compile(r"^\s*DO\s+\$\$", re.IGNORECASE)


# ``ALTER TABLE t DROP COLUMN c``: neither SQLite nor older PostgreSQL drivers
# phrase "already dropped" like "already exists", so a rerun is told apart here.
_DROP_COLUMN_RE = re.compile(r"^\s*ALTER\s+TABLE\s+\S+\s+DROP\s+COLUMN\b", re.IGNORECASE)


# `ALTER TABLE t RENAME COLUMN a TO b` has no IF EXISTS form. Migrations re-run
# on every boot, so the runner skips a rename whose old column is gone and whose
# new column exists (already applied).
_RENAME_COLUMN_RE = re.compile(
    r'^\s*ALTER\s+TABLE\s+"?(\w+)"?\s+RENAME\s+COLUMN\s+"?(\w+)"?\s+TO\s+"?(\w+)"?\s*;?\s*$',
    re.IGNORECASE,
)


def parse_rename_column(statement: str) -> tuple[str, str, str] | None:
    """(table, old, new) for an `ALTER TABLE ... RENAME COLUMN ... TO ...`, else None."""
    match = _RENAME_COLUMN_RE.match(statement)
    return (match.group(1), match.group(2), match.group(3)) if match else None


def rename_already_applied(columns: set[str], old: str, new: str) -> bool:
    return old not in columns and new in columns


# `ALTER TABLE t ADD COLUMN [IF NOT EXISTS] c ... [, ADD COLUMN ...]`: PostgreSQL takes
# the table's ACCESS EXCLUSIVE lock before it checks IF NOT EXISTS, so on every boot such
# a statement would queue behind any long transaction on the table (and every query of it
# behind the ALTER). The runner skips it once all its columns exist.
_ADD_COLUMN_STATEMENT_RE = re.compile(
    r'^\s*ALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?"?(\w+)"?\s+(ADD\s+COLUMN\s+.*?)\s*;?\s*$',
    re.IGNORECASE | re.DOTALL,
)
_ADD_COLUMN_CLAUSE_RE = re.compile(
    r'^\s*ADD\s+COLUMN\s+(?:IF\s+NOT\s+EXISTS\s+)?"?(\w+)"?(?:\s|$)',
    re.IGNORECASE,
)


def parse_add_columns(statement: str) -> tuple[str, list[str]] | None:
    """(table, columns) for an `ALTER TABLE ... ADD COLUMN ...` made of ADD COLUMN
    clauses only, else None."""
    match = _ADD_COLUMN_STATEMENT_RE.match(statement)
    if not match:
        return None
    table, body = match.group(1), match.group(2)
    # Any other clause (``, DROP COLUMN ...``): run as written. Literals and
    # parentheses (``NUMERIC(10,2)``) are left out of the look.
    bare = re.sub(r"'[^']*'|\([^()]*\)", "", body)
    if re.search(r",(?!\s*ADD\s+COLUMN\s)", bare, flags=re.I):
        return None
    columns = []
    for clause in re.split(r",\s*(?=ADD\s+COLUMN\s)", body, flags=re.I):
        found = _ADD_COLUMN_CLAUSE_RE.match(clause)
        if found is None:
            return None
        columns.append(found.group(1))
    return table, columns


def add_columns_already_applied(columns: set[str], added: list[str]) -> bool:
    return bool(added) and all(column in columns for column in added)


def split_statements(sql: str) -> list[str]:
    """The statements of a migration file, each on one line: comment lines and inline
    ``--`` comments dropped, a statement ending at a line that ends with ``;``, except
    inside a dollar-quoted body (``DO $$ ... $$;``), which stays one statement. The
    lines are joined with spaces, so a body's comment lines are dropped too; a body
    keeps no inline ``--`` comment."""
    statements: list[str] = []
    current: list[str] = []
    quoted = False
    for raw in sql.split("\n"):
        line = raw.strip()
        if not line or line.startswith("--"):
            continue
        if not quoted and "--" in line:
            line = line[: line.index("--")].strip()
            if not line:
                continue
        current.append(line)
        if line.count("$$") % 2:
            quoted = not quoted
        if not quoted and line.endswith(";"):
            statements.append(" ".join(current))
            current = []
    return statements


async def _columns_of(table: str, engine: Any = None) -> set[str] | None:
    """The table's column names; None when it does not exist."""
    async with (engine or async_engine).connect() as conn:

        def read(sync_conn) -> set[str] | None:
            inspector = inspect(sync_conn)
            if not inspector.has_table(table):
                return None
            return {c["name"] for c in inspector.get_columns(table)}

        return await conn.run_sync(read)


def _adapt_statement_for_dialect(statement: str, dialect: str) -> list[str]:
    """Return the statement(s) to actually execute for the active dialect.

    Most migrations are dialect-agnostic, so this returns `[statement]`. For
    SQLite, two Postgres-isms get rewritten:
      - `ADD COLUMN IF NOT EXISTS` → `ADD COLUMN` (duplicate errors are
        caught and skipped by the runner for idempotent re-runs).
      - `DROP COLUMN IF EXISTS` → `DROP COLUMN` (a column already dropped is
        skipped by the runner).
      - `ALTER TABLE t ADD COLUMN a, ADD COLUMN b` → two separate ALTERs.
    """
    if dialect != "sqlite":
        return [statement]

    # `COMMENT ON COLUMN/TABLE/...` is a no-op on SQLite — silently drop.
    if _COMMENT_ON_RE.match(statement):
        return []

    # `ALTER TABLE ... ALTER COLUMN ...` is unsupported on SQLite.
    if _ALTER_COLUMN_RE.match(statement):
        return []

    # `ALTER TABLE ... ADD/DROP CONSTRAINT ...` is unsupported on SQLite.
    if _ALTER_CONSTRAINT_RE.match(statement):
        return []

    # `DO $$ ... $$` is PostgreSQL's alone.
    if _DO_BLOCK_RE.match(statement):
        return []

    rewritten = _SQLITE_ADD_COLUMN_RE.sub("ADD COLUMN", statement)
    rewritten = _SQLITE_DROP_COLUMN_RE.sub("DROP COLUMN", rewritten)

    # Detect "ALTER TABLE x ADD COLUMN ... , ADD COLUMN ..." and split.
    match = _ALTER_TABLE_PREFIX_RE.match(rewritten)
    if not match or "ADD COLUMN" not in match.group(2).upper():
        return [rewritten]

    prefix, body = match.group(1), match.group(2)
    parts = _ADD_COLUMN_SEP_RE.split(body)
    if len(parts) <= 1:
        return [rewritten]

    # `parts[0]` keeps its leading "ADD COLUMN " (the regex only splits on the
    # comma-separated ones), the rest lose it and need it re-added.
    statements = [f"{prefix} {parts[0].strip()}"]
    for tail in parts[1:]:
        statements.append(f"{prefix} ADD COLUMN {tail.strip()}")
    return statements


# Known tables for safe row count queries
KNOWN_TABLES = frozenset(
    {
        "users",
        "organizations",
        "organization_members",
        "workspaces",
        "workspace_members",
        "conversations",
        "messages",
        "chat_ingestion_jobs",
        "knowledge_graphs",
        "ontology_catalog",
        "graph_stats",
        "graph_terms",
        "graph_nodes",
        "graph_edges",
        "provider_configs",
        "agent_configs",
        "app_configs",
        "secrets",
        "audit_logs",
        "rate_limit_events",
        "workspace_secrets",
        "model_catalog",
    }
)


# ============ ORM Base ============


class Base(DeclarativeBase):
    """Declarative base for all ORM models."""

    pass


# ============ Async Engine & Session ============

_is_sqlite = settings.database_url.startswith("sqlite")


def pool_limits(config: Any, workers: int) -> tuple[int, int]:
    """The pool's size and overflow in one API process of ``workers`` (#1797).

    ``DATABASE_POOL_SIZE`` / ``DATABASE_MAX_OVERFLOW`` (environment or ``.env``)
    are kept as set; unset, several workers each take 5 + 5 instead of 10 + 20,
    so N workers do not open N times one process's pool.
    """
    fields_set = getattr(config, "model_fields_set", set())
    return per_process_pool(
        config.database_pool_size,
        config.database_max_overflow,
        size_set="database_pool_size" in fields_set,
        overflow_set="database_max_overflow" in fields_set,
        workers=workers,
    )


def nexus_pool_share(config: Any, *, workers: int) -> PoolShare | None:
    """Nexus's pool in the deployment's connection count: one per API worker
    (the engine process opens none). None on SQLite."""
    if str(config.database_url).startswith("sqlite"):
        return None
    size, overflow = pool_limits(config, workers)
    return PoolShare("Nexus database", size, overflow, workers)


def engine_options(config: Any, *, sqlite: bool, workers: int | None = None) -> dict:
    """The async engine's keyword arguments, from the pool settings (``config``),
    sized for one of ``workers`` API processes (default: this API's count)."""
    # The text of a database error has the values of its statement, and some are secrets
    # (the bearer of a sidecar, a password hash): an error that is logged shows none.
    options: dict = {"echo": False, "pool_pre_ping": True, "hide_parameters": True}
    if sqlite:
        # SQLite/aiosqlite uses SingletonThreadPool/NullPool and rejects these kwargs.
        return options
    if workers is None:
        workers = current_api_workers(os.environ)
    options["pool_size"], options["max_overflow"] = pool_limits(config, workers)
    options["pool_timeout"] = config.database_pool_timeout
    timeout_ms = config.database_idle_in_transaction_timeout_ms
    if timeout_ms and config.database_url.startswith("postgresql+asyncpg"):
        options["connect_args"] = {
            "server_settings": {"idle_in_transaction_session_timeout": str(int(timeout_ms))}
        }
    return options


async_engine = create_async_engine(
    settings.database_url, **engine_options(settings, sqlite=_is_sqlite)
)
# Its pooled connections rest in autocommit, so the pre-ping of each checkout
# begins no transaction (asyncpg's ping otherwise does, #1840).
ping_outside_a_transaction(async_engine)

# A session gives its connection back after each read that leaves nothing to
# commit (``core/released_session.py``): a request waiting on IAM, the engine or
# NATS holds no connection, and the pool serves the requests that use it (#1785).
# It must not expire on commit: objects read stay loaded across released reads.
AsyncSessionLocal = async_sessionmaker(
    async_engine,
    class_=ReleasingAsyncSession,
    expire_on_commit=False,
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency that yields an async database session.

    Usage in endpoints:
        async def my_endpoint(db: AsyncSession = Depends(get_db)):
            result = await db.execute(select(User))
    """
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def run_migration_statements(
    statements: list[str], dialect: str, engine: Any = None
) -> tuple[int, int]:
    """Run a migration's statements, each in its own transaction, as every start does:
    adapted to ``dialect``, and skipped when already applied (a column added, renamed
    or dropped by an earlier run, a table or index that exists). Returns
    ``(executed, skipped)``; any other error is raised."""
    engine = engine or async_engine
    executed = 0
    skipped = 0
    for raw_statement in statements:
        adapted = _adapt_statement_for_dialect(raw_statement.strip().rstrip(";"), dialect)
        for statement in adapted:
            if not statement:
                continue
            rename = parse_rename_column(statement)
            if rename is not None:
                table, old, new = rename
                async with engine.connect() as conn:
                    columns = await conn.run_sync(
                        lambda sync_conn, t=table: {
                            c["name"] for c in inspect(sync_conn).get_columns(t)
                        }
                    )
                if rename_already_applied(columns, old, new):
                    skipped += 1
                    continue
            added = parse_add_columns(statement)
            if added is not None:
                existing = await _columns_of(added[0], engine)
                if existing is not None and add_columns_already_applied(existing, added[1]):
                    skipped += 1
                    continue
            try:
                async with engine.begin() as conn:
                    await conn.execute(text(statement))
                    executed += 1
            except Exception as e:
                error_msg = str(e).lower()
                # Idempotent reruns: existing column / table / index
                # surfaces as different wording across drivers.
                if (
                    "already exists" in error_msg
                    or "duplicate" in error_msg
                    or "duplicate column" in error_msg
                    # A column a migration drops, dropped by an earlier run.
                    or (
                        _DROP_COLUMN_RE.match(statement)
                        and ("no such column" in error_msg or "does not exist" in error_msg)
                    )
                ):
                    skipped += 1
                else:
                    print(f"\n✗ Error executing: {statement[:80]}...")
                    print(f"  Error: {e}")
                    raise
    return executed, skipped


async def init_db() -> None:
    """Initialize the database schema (async). Runs all migrations on every startup."""
    import asyncio
    from pathlib import Path

    # Check database connection before attempting migrations
    print("Checking database connection...")
    max_retries = 5
    retry_delay = 2

    for attempt in range(max_retries):
        try:
            async with async_engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
                print("✓ Database connection successful")
                break
        except Exception as e:
            if attempt < max_retries - 1:
                print(f"⚠ Database connection failed (attempt {attempt + 1}/{max_retries}): {e}")
                print(f"  Retrying in {retry_delay}s...")
                await asyncio.sleep(retry_delay)
            else:
                print(f"✗ Database connection failed after {max_retries} attempts")
                print(f"  Error: {e}")
                if _is_sqlite:
                    hint = (
                        "Check that the SQLite file path in `database_url` is "
                        "writable and the parent directory exists."
                    )
                else:
                    hint = "Run 'make db-up' to start PostgreSQL."
                print(f"\n💡 Hint: {hint}")
                raise ConnectionError(f"Database not available. {hint}") from e

    migrations_dir = Path(__file__).parent.parent.parent / "migrations"

    # Run migrations in order
    migration_files = sorted(migrations_dir.glob("*.sql"))

    if not migration_files:
        print("⚠ No migration files found")
        return

    print("Running migrations...")
    print(f"Found {len(migration_files)} migration(s)")

    current_dialect = "sqlite" if _is_sqlite else "postgresql"

    # Run each migration file in its own transaction
    for migration_file in migration_files:
        print(f"  • {migration_file.name}...", end=" ")
        sql = migration_file.read_text()

        # Honor `-- @dialect: <name>[, <name>...]` directive — file is skipped
        # if the current dialect is not in the list.
        allowed_dialects: set[str] | None = None
        for line in sql.split("\n"):
            stripped = line.strip()
            if stripped.lower().startswith("-- @dialect:"):
                allowed_dialects = {
                    d.strip().lower() for d in stripped.split(":", 1)[1].split(",") if d.strip()
                }
                break
        if allowed_dialects is not None and current_dialect not in allowed_dialects:
            print(f"⊘ (skipped on {current_dialect})")
            continue

        executed, skipped = await run_migration_statements(split_statements(sql), current_dialect)

        # Report result
        if executed > 0 and skipped > 0:
            print(f"✓ ({executed} applied, {skipped} skipped)")
        elif executed > 0:
            print(f"✓ ({executed} applied)")
        elif skipped > 0:
            print("⊘ (already applied)")
        else:
            print("⊘ (empty)")

    print("✓ Migrations complete")


async def table_exists(table_name: str) -> bool:
    """Check if a table exists in the database."""
    async with async_engine.begin() as conn:
        if _is_sqlite:
            result = await conn.execute(
                text("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = :name"),
                {"name": table_name},
            )
            return result.scalar() is not None
        result = await conn.execute(
            text("""
                SELECT EXISTS (
                    SELECT FROM information_schema.tables
                    WHERE table_schema = 'public'
                    AND table_name = :name
                )
            """),
            {"name": table_name},
        )
        return result.scalar() or False


async def get_row_count(table_name: str) -> int:
    """Get the number of rows in a table."""
    if table_name not in KNOWN_TABLES:
        raise ValueError(f"Unknown table: {table_name}. Allowed: {KNOWN_TABLES}")

    async with async_engine.begin() as conn:
        result = await conn.execute(text(f"SELECT COUNT(*) FROM {table_name}"))
        return result.scalar() or 0

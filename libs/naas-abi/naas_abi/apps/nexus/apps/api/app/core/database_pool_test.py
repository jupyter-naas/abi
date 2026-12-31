"""The API's pool follows its settings (``DATABASE_POOL_SIZE`` ...), #1785."""

from __future__ import annotations

import ast
import asyncio
from pathlib import Path

import naas_abi
from naas_abi.apps.nexus.apps.api.app.core.config import Settings
from naas_abi.apps.nexus.apps.api.app.core.database import engine_options
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import create_async_engine

PG = "postgresql+asyncpg://nexus:nexus@db.example.org:5432/nexus"


def test_the_defaults_are_the_pool_nexus_had(monkeypatch, tmp_path) -> None:
    monkeypatch.chdir(tmp_path)  # no .env
    options = engine_options(Settings(database_url=PG), sqlite=False)
    assert options == {
        "echo": False,
        "pool_pre_ping": True,
        "hide_parameters": True,
        "pool_size": 10,
        "max_overflow": 20,
        "pool_timeout": 30.0,
    }


def test_the_environment_sizes_the_pool(monkeypatch, tmp_path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATABASE_POOL_SIZE", "20")
    monkeypatch.setenv("DATABASE_MAX_OVERFLOW", "10")
    monkeypatch.setenv("DATABASE_POOL_TIMEOUT", "5")
    monkeypatch.setenv("DATABASE_IDLE_IN_TRANSACTION_TIMEOUT_MS", "60000")
    options = engine_options(Settings(database_url=PG), sqlite=False)
    assert (options["pool_size"], options["max_overflow"], options["pool_timeout"]) == (20, 10, 5.0)
    assert options["connect_args"] == {
        "server_settings": {"idle_in_transaction_session_timeout": "60000"}
    }


def test_sqlite_takes_no_pool_options(monkeypatch, tmp_path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATABASE_IDLE_IN_TRANSACTION_TIMEOUT_MS", "60000")
    settings = Settings(database_url="sqlite+aiosqlite:///nexus.sqlite")
    assert engine_options(settings, sqlite=True) == {
        "echo": False,
        "pool_pre_ping": True,
        "hide_parameters": True,
    }


def test_each_engine_hides_the_values_of_its_statements() -> None:
    """Also those that a tool or a job makes for itself: a value can be a hash of a
    token, a name or an email, and the text of an error goes to a log."""
    root = Path(naas_abi.__file__).parent
    shown = [
        f"{path.relative_to(root)}:{call.lineno}"
        for path in root.rglob("*.py")
        if not path.name.endswith(("_test.py", "conftest.py", "benchmark.py"))
        and not {"tests", "node_modules"} & set(path.parts)
        for call in _engine_calls(path)
        if not any(
            k.arg == "hide_parameters" or (k.arg is None and "engine_options" in ast.dump(k))
            for k in call.keywords
        )
    ]
    assert not shown


def _engine_calls(path: Path) -> list[ast.Call]:
    source = path.read_text(encoding="utf-8")
    if "create_engine(" not in source and "create_async_engine(" not in source:
        return []
    return [
        node
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in ("create_engine", "create_async_engine")
    ]


def test_the_text_of_a_database_error_has_no_values(tmp_path) -> None:
    async def fail() -> str:
        url = f"sqlite+aiosqlite:///{tmp_path / 'nexus.sqlite'}"
        engine = create_async_engine(url, **engine_options(Settings(database_url=url), sqlite=True))
        try:
            async with engine.connect() as conn:
                await conn.execute(text("INSERT INTO nowhere VALUES (:v)"), {"v": "the-secret"})
        except OperationalError as exc:
            return str(exc)
        finally:
            await engine.dispose()
        return ""

    message = asyncio.run(fail())
    assert "nowhere" in message and "the-secret" not in message


# --- several API workers (#1797) ---------------------------------------------------


def test_one_worker_keeps_the_pool(monkeypatch, tmp_path) -> None:
    monkeypatch.chdir(tmp_path)
    options = engine_options(Settings(database_url=PG), sqlite=False, workers=1)
    assert (options["pool_size"], options["max_overflow"]) == (10, 20)


def test_each_of_several_workers_takes_a_smaller_pool(monkeypatch, tmp_path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DATABASE_POOL_SIZE", raising=False)
    monkeypatch.delenv("DATABASE_MAX_OVERFLOW", raising=False)
    options = engine_options(Settings(database_url=PG), sqlite=False, workers=4)
    assert (options["pool_size"], options["max_overflow"]) == (5, 5)


def test_a_pool_sized_in_the_environment_is_kept_per_worker(monkeypatch, tmp_path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATABASE_POOL_SIZE", "8")
    monkeypatch.delenv("DATABASE_MAX_OVERFLOW", raising=False)
    options = engine_options(Settings(database_url=PG), sqlite=False, workers=4)
    assert (options["pool_size"], options["max_overflow"]) == (8, 5)


def test_a_pool_sized_in_dotenv_is_kept_per_worker(monkeypatch, tmp_path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DATABASE_POOL_SIZE", raising=False)
    monkeypatch.delenv("DATABASE_MAX_OVERFLOW", raising=False)
    (tmp_path / ".env").write_text("DATABASE_MAX_OVERFLOW=0\n")
    options = engine_options(Settings(database_url=PG), sqlite=False, workers=4)
    assert (options["pool_size"], options["max_overflow"]) == (5, 0)


def test_the_worker_count_comes_from_the_api(monkeypatch, tmp_path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DATABASE_POOL_SIZE", raising=False)
    monkeypatch.delenv("DATABASE_MAX_OVERFLOW", raising=False)
    monkeypatch.setenv("ABI_API_WORKERS", "2")
    options = engine_options(Settings(database_url=PG), sqlite=False)
    assert (options["pool_size"], options["max_overflow"]) == (5, 5)


def test_the_nexus_pool_share(monkeypatch, tmp_path) -> None:
    from naas_abi.apps.nexus.apps.api.app.core.database import nexus_pool_share
    from naas_abi_core.engine.pool_budget import PoolShare

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DATABASE_POOL_SIZE", raising=False)
    monkeypatch.delenv("DATABASE_MAX_OVERFLOW", raising=False)
    assert nexus_pool_share(Settings(database_url=PG), workers=1) == PoolShare(
        "Nexus database", 10, 20, 1
    )
    assert nexus_pool_share(Settings(database_url=PG), workers=4) == PoolShare(
        "Nexus database", 5, 5, 4
    )
    sqlite = Settings(database_url="sqlite+aiosqlite:///nexus.sqlite")
    assert nexus_pool_share(sqlite, workers=1) is None

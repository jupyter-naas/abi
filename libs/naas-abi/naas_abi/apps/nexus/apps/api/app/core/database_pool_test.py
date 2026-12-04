"""The API's pool follows its settings (``DATABASE_POOL_SIZE`` ...), #1785."""

from __future__ import annotations

from naas_abi.apps.nexus.apps.api.app.core.config import Settings
from naas_abi.apps.nexus.apps.api.app.core.database import engine_options

PG = "postgresql+asyncpg://nexus:nexus@db.example.org:5432/nexus"


def test_the_defaults_are_the_pool_nexus_had(monkeypatch, tmp_path) -> None:
    monkeypatch.chdir(tmp_path)  # no .env
    options = engine_options(Settings(database_url=PG), sqlite=False)
    assert options == {
        "echo": False,
        "pool_pre_ping": True,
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
    assert engine_options(settings, sqlite=True) == {"echo": False, "pool_pre_ping": True}

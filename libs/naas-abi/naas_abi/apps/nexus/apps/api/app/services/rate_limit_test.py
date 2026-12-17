from __future__ import annotations

import pytest
import pytest_asyncio
from fastapi import HTTPException
from naas_abi.apps.nexus.apps.api.app.services import rate_limit
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine


@pytest_asyncio.fixture
async def engine(monkeypatch: pytest.MonkeyPatch):
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "CREATE TABLE rate_limit_events "
                "(id TEXT PRIMARY KEY, identifier TEXT, endpoint TEXT, created_at TIMESTAMP)"
            )
        )
    monkeypatch.setattr(rate_limit, "async_engine", engine)
    monkeypatch.setattr(rate_limit.settings, "rate_limit_enabled", True)
    yield engine
    await engine.dispose()


@pytest.mark.asyncio
async def test_the_limit_applies_to_recorded_attempts_only(engine) -> None:
    for _ in range(3):
        await rate_limit.ensure_under_limit("email:a@example.com", "/login", limit=3)
        await rate_limit.record_attempt("email:a@example.com", "/login")

    with pytest.raises(HTTPException) as exc_info:
        await rate_limit.ensure_under_limit("email:a@example.com", "/login", limit=3)

    assert exc_info.value.status_code == 429


@pytest.mark.asyncio
async def test_limits_are_per_identifier_and_endpoint(engine) -> None:
    for _ in range(3):
        await rate_limit.record_attempt("email:a@example.com", "/login")

    await rate_limit.ensure_under_limit("email:b@example.com", "/login", limit=3)
    await rate_limit.ensure_under_limit("email:a@example.com", "/otp", limit=3)


@pytest.mark.asyncio
async def test_check_rate_limit_counts_every_call(engine) -> None:
    await rate_limit.check_rate_limit("ip:1", "/register", limit=2)
    await rate_limit.check_rate_limit("ip:1", "/register", limit=2)

    with pytest.raises(HTTPException):
        await rate_limit.check_rate_limit("ip:1", "/register", limit=2)


# -- the purge keeps every window whole (#904, An3) -------------------------------------------


async def _insert(engine, id: str, age) -> None:
    from datetime import datetime

    async with engine.begin() as conn:
        await conn.execute(
            text("INSERT INTO rate_limit_events VALUES (:id, 'ip:1', '/x', :at)"),
            {"id": id, "at": datetime.utcnow() - age},
        )


async def _left(engine) -> list[str]:
    async with engine.connect() as conn:
        return sorted((await conn.execute(text("SELECT id FROM rate_limit_events"))).scalars())


@pytest.mark.asyncio
async def test_the_purge_keeps_events_inside_a_configured_window_above_a_day(
    engine, monkeypatch
) -> None:
    from datetime import timedelta

    monkeypatch.setattr(rate_limit.settings, "rate_limit_window_seconds", 7 * 24 * 3600)
    await _insert(engine, "three-days", timedelta(days=3))
    await _insert(engine, "eight-days", timedelta(days=8))

    await rate_limit.cleanup_old_rate_limit_events()

    assert await _left(engine) == ["three-days"]


@pytest.mark.asyncio
async def test_the_purge_keeps_events_inside_the_longest_window_asked_for(
    engine, monkeypatch
) -> None:
    from datetime import timedelta

    monkeypatch.setattr(rate_limit, "_longest_window_seconds", 0)
    await rate_limit.ensure_under_limit("ip:1", "/weekly", limit=10, window_seconds=5 * 24 * 3600)
    await _insert(engine, "four-days", timedelta(days=4))
    await _insert(engine, "six-days", timedelta(days=6))

    await rate_limit.cleanup_old_rate_limit_events()

    assert await _left(engine) == ["four-days"]


@pytest.mark.asyncio
async def test_the_purge_drops_what_no_window_counts(engine) -> None:
    from datetime import timedelta

    await _insert(engine, "recent", timedelta(minutes=5))
    await _insert(engine, "two-days", timedelta(days=2))

    await rate_limit.cleanup_old_rate_limit_events()

    assert await _left(engine) == ["recent"]


@pytest.mark.asyncio
async def test_a_caller_on_its_own_loop_counts_on_its_own_engine(engine) -> None:
    """The agent's admin tools run on an event loop of their own, where the API's
    pool cannot be used: given an engine, the counters use it and never the pool."""
    own = create_async_engine("sqlite+aiosqlite://")
    async with own.begin() as conn:
        await conn.execute(
            text(
                "CREATE TABLE rate_limit_events "
                "(id TEXT PRIMARY KEY, identifier TEXT, endpoint TEXT, created_at TIMESTAMP)"
            )
        )
    try:
        await rate_limit.check_rate_limit("user:u", "/invite", limit=1, engine=own)
        await rate_limit.check_invitation_mail_quota("org-1", None, engine=own)
        with pytest.raises(HTTPException):
            await rate_limit.check_rate_limit("user:u", "/invite", limit=1, engine=own)

        async def counted(bind) -> list[str]:
            async with bind.begin() as conn:
                rows = await conn.execute(text("SELECT identifier FROM rate_limit_events"))
                return sorted(r.identifier for r in rows)

        assert await counted(own) == ["org:org-1", "user:u"]
        assert await counted(engine) == []
    finally:
        await own.dispose()

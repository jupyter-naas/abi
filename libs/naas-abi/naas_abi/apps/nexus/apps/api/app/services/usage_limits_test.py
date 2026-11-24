"""Usage limits count what a caller spent in a sliding window and refuse with 429
once a limit is reached (#904, C10)."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
import pytest_asyncio
from fastapi import HTTPException
from naas_abi.apps.nexus.apps.api.app.core.datetime_compat import UTC
from naas_abi.apps.nexus.apps.api.app.services import usage_limits
from naas_abi.apps.nexus.usage_limits_config import RequestRate, UsageLimitsConfig
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine


async def make_engine():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "CREATE TABLE rate_limit_events (id TEXT PRIMARY KEY, identifier TEXT, "
                "endpoint TEXT, created_at TIMESTAMP, units BIGINT NOT NULL DEFAULT 1)"
            )
        )
    return engine


@pytest_asyncio.fixture
async def engine(monkeypatch: pytest.MonkeyPatch):
    engine = await make_engine()
    monkeypatch.setattr(usage_limits, "async_engine", engine)
    monkeypatch.setattr(usage_limits.config.settings, "rate_limit_enabled", True)
    monkeypatch.setattr(usage_limits.config.settings, "usage_limits", UsageLimitsConfig())
    yield engine
    await engine.dispose()


def limits(**values) -> UsageLimitsConfig:
    return UsageLimitsConfig(**values)


@pytest.mark.asyncio
async def test_a_request_rate_refuses_past_its_limit_with_retry_after(engine) -> None:
    charge = usage_limits.Charge("user:u1", "usage:test", limit=2, window_seconds=60)
    await usage_limits.spend(charge)
    await usage_limits.spend(charge)

    with pytest.raises(HTTPException) as refused:
        await usage_limits.spend(charge)

    assert refused.value.status_code == 429
    assert 1 <= int(refused.value.headers["Retry-After"]) <= 60


@pytest.mark.asyncio
async def test_a_budget_counts_units_and_lets_the_crossing_request_run(engine) -> None:
    def charge(units: int) -> usage_limits.Charge:
        return usage_limits.Charge("user:u1", "usage:chars", 1000, 86400, units)

    await usage_limits.spend(charge(600))
    await usage_limits.spend(charge(600))  # 600 < 1000: runs, and crosses the budget

    with pytest.raises(HTTPException) as refused:
        await usage_limits.spend(charge(1))
    assert refused.value.status_code == 429


@pytest.mark.asyncio
async def test_a_refused_request_spends_nothing(engine) -> None:
    turn = usage_limits.Charge("user:u1", "usage:turns", 5, 60)
    chars = usage_limits.Charge("user:u1", "usage:chars", 10, 86400, 50)
    await usage_limits.spend(turn, chars)

    for _ in range(3):
        with pytest.raises(HTTPException):
            await usage_limits.spend(turn, chars)

    async with engine.connect() as conn:
        turns = await conn.scalar(
            text("SELECT COUNT(*) FROM rate_limit_events WHERE endpoint = 'usage:turns'")
        )
    assert turns == 1


@pytest.mark.asyncio
async def test_what_left_the_window_no_longer_counts(engine) -> None:
    old = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=120)
    async with engine.begin() as conn:
        for index in range(5):
            await conn.execute(
                text("INSERT INTO rate_limit_events VALUES (:id, 'user:u1', 'usage:test', :at, 1)"),
                {"id": f"old-{index}", "at": old},
            )

    await usage_limits.spend(usage_limits.Charge("user:u1", "usage:test", 1, 60))


@pytest.mark.asyncio
async def test_zero_or_disabled_means_no_limit(engine, monkeypatch) -> None:
    for _ in range(3):
        await usage_limits.spend(usage_limits.Charge("user:u1", "usage:test", 0, 60))

    monkeypatch.setattr(usage_limits.config.settings, "rate_limit_enabled", False)
    charge = usage_limits.Charge("user:u2", "usage:test", 1, 60)
    for _ in range(3):
        await usage_limits.spend(charge)


@pytest.mark.asyncio
async def test_a_model_turn_counts_per_user_and_per_workspace(engine, monkeypatch) -> None:
    monkeypatch.setattr(
        usage_limits.config.settings,
        "usage_limits",
        limits(
            model_turns_per_user=RequestRate(requests=2, window_seconds=60),
            model_turns_per_workspace=RequestRate(requests=3, window_seconds=60),
        ),
    )
    await usage_limits.model_turn("alice", "ws-1", chars=10)
    await usage_limits.model_turn("alice", "ws-1", chars=10)
    with pytest.raises(HTTPException):
        await usage_limits.model_turn("alice", "ws-1", chars=10)

    # Another member of the workspace has turns of their own, until the
    # workspace's run out.
    await usage_limits.model_turn("bob", "ws-1", chars=10)
    with pytest.raises(HTTPException):
        await usage_limits.model_turn("bob", "ws-1", chars=10)
    # Elsewhere, bob is not limited by ws-1.
    await usage_limits.model_turn("bob", "ws-2", chars=10)


@pytest.mark.asyncio
async def test_a_model_turn_spends_the_daily_character_budget(engine, monkeypatch) -> None:
    monkeypatch.setattr(
        usage_limits.config.settings, "usage_limits", limits(model_chars_per_user_per_day=100)
    )
    await usage_limits.model_turn("alice", None, chars=150)
    with pytest.raises(HTTPException) as refused:
        await usage_limits.model_turn("alice", None, chars=1)
    assert "budget" in refused.value.detail


@pytest.mark.asyncio
async def test_sign_in_is_counted_per_client_address(engine, monkeypatch) -> None:
    monkeypatch.setattr(
        usage_limits.config.settings,
        "usage_limits",
        limits(sign_in_per_ip=RequestRate(requests=1, window_seconds=60)),
    )
    await usage_limits.sign_in("203.0.113.7")
    with pytest.raises(HTTPException):
        await usage_limits.sign_in("203.0.113.7")
    await usage_limits.sign_in("203.0.113.8")


@pytest.mark.asyncio
async def test_events_older_than_a_day_are_cleaned_up(engine, monkeypatch) -> None:
    old = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=2)
    async with engine.begin() as conn:
        await conn.execute(
            text("INSERT INTO rate_limit_events VALUES ('old', 'user:u1', 'usage:x', :at, 1)"),
            {"at": old},
        )
    monkeypatch.setattr(usage_limits, "_last_cleanup", 0.0)

    await usage_limits.spend(usage_limits.Charge("user:u1", "usage:test", 5, 60))

    async with engine.connect() as conn:
        left = await conn.scalar(text("SELECT COUNT(*) FROM rate_limit_events WHERE id = 'old'"))
    assert left == 0

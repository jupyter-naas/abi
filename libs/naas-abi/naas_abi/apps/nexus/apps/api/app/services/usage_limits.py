"""What one user, workspace or client address may spend of the platform's model,
speech and search budget (``usage_limits`` in the Nexus config).

Each limit counts what its holder spent in a sliding window, in
``rate_limit_events`` (``units``): a request rate counts 1 a request, a budget
counts the request's size (characters sent to a model, bytes of audio). A request
is refused with 429 and ``Retry-After`` once what was spent reaches a limit: the
request that crosses a budget runs, the next one does not. A refused request
spends nothing. A limit of 0, or ``rate_limit_enabled: false``, is no limit.

The settings are read at call time: the API replaces ``config.settings`` once the
engine loaded its configuration.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import uuid4

from fastapi import HTTPException, Request, status
from naas_abi.apps.nexus.apps.api.app.core import config
from naas_abi.apps.nexus.apps.api.app.core.database import async_engine
from naas_abi.apps.nexus.apps.api.app.core.datetime_compat import UTC
from naas_abi.apps.nexus.usage_limits_config import RequestRate, UsageLimitsConfig
from sqlalchemy import text

DAY_SECONDS = 24 * 60 * 60
# Events are kept a day: no window is longer.
_CLEANUP_EVERY_SECONDS = 15 * 60
_last_cleanup = time.monotonic()

MODEL_TURNS = "usage:model_turns"
MODEL_CHARS = "usage:model_chars"
SPEECH = "usage:speech"
SPEECH_CHARS = "usage:speech_chars"
TRANSCRIBE = "usage:transcribe"
TRANSCRIBE_BYTES = "usage:transcribe_bytes"
WEB_SEARCH = "usage:web_search"
SEARCH_SUGGESTIONS = "usage:search_suggestions"
SIGN_IN = "usage:sign_in"

# How a refusal names what ran out.
_LABELS = {
    MODEL_TURNS: "model requests",
    MODEL_CHARS: "model",
    SPEECH: "speech requests",
    SPEECH_CHARS: "speech",
    TRANSCRIBE: "transcription requests",
    TRANSCRIBE_BYTES: "transcription",
    WEB_SEARCH: "web searches",
    SEARCH_SUGGESTIONS: "search suggestions",
    SIGN_IN: "sign-in attempts",
}
# Budgets (as opposed to request rates): their refusal says the budget is spent.
_BUDGETS = frozenset({MODEL_CHARS, SPEECH_CHARS, TRANSCRIBE_BYTES})


@dataclass(frozen=True)
class Charge:
    """``units`` spent by ``identifier`` on ``bucket``, which may hold at most
    ``limit`` units in any ``window_seconds``."""

    identifier: str
    bucket: str
    limit: int
    window_seconds: int
    units: int = 1


def limits() -> UsageLimitsConfig:
    return config.settings.usage_limits


def _rate(identifier: str, bucket: str, rate: RequestRate) -> Charge:
    return Charge(identifier, bucket, rate.requests, rate.window_seconds)


def _budget(identifier: str, bucket: str, limit: int, units: int) -> Charge:
    return Charge(identifier, bucket, limit, DAY_SECONDS, max(0, int(units)))


def _refused(charge: Charge, retry_after: int) -> HTTPException:
    label = _LABELS.get(charge.bucket, "requests")
    if charge.bucket in _BUDGETS:
        detail = f"The daily {label} budget is spent: try again later."
    else:
        detail = f"Too many {label}: try again in {retry_after} seconds."
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail=detail,
        headers={"Retry-After": str(retry_after)},
    )


async def spend(*charges: Charge) -> None:
    """Refuse (429) when any charge's holder already spent its limit in its window;
    else count every charge. Nothing is counted for a refused request.

    Concurrent requests are serialized per holder and bucket, so they cannot all
    read the same total and all run: on PostgreSQL by a transaction-scoped advisory
    lock taken before anything is read, on SQLite by the database's write lock,
    which the first insert takes and holds until the transaction ends. The rows are
    written first, the totals read after (without this request's own rows), and
    the transaction rolls back on a refusal."""
    if not config.settings.rate_limit_enabled:
        return
    active = [charge for charge in charges if charge.limit > 0]
    if not active:
        return
    now = datetime.now(UTC).replace(tzinfo=None)
    ids = [f"rl-{uuid4().hex}" for _ in active]
    async with async_engine.begin() as conn:
        if conn.dialect.name == "postgresql":
            for key in sorted({f"{c.identifier}|{c.bucket}" for c in active}):
                await conn.execute(
                    text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key}
                )
        for row_id, charge in zip(ids, active, strict=True):
            await conn.execute(
                text("""
                    INSERT INTO rate_limit_events (id, identifier, endpoint, units, created_at)
                    VALUES (:id, :identifier, :endpoint, :units, :created_at)
                """),
                {
                    "id": row_id,
                    "identifier": charge.identifier,
                    "endpoint": charge.bucket,
                    "units": charge.units,
                    "created_at": now,
                },
            )
        for row_id, charge in zip(ids, active, strict=True):
            window_start = now - timedelta(seconds=charge.window_seconds)
            row = (
                await conn.execute(
                    text("""
                        SELECT COALESCE(SUM(units), 0) AS spent, MIN(created_at) AS oldest
                        FROM rate_limit_events
                        WHERE identifier = :identifier
                          AND endpoint = :endpoint
                          AND created_at >= :window_start
                          AND id <> :own
                    """),
                    {
                        "identifier": charge.identifier,
                        "endpoint": charge.bucket,
                        "window_start": window_start,
                        "own": row_id,
                    },
                )
            ).fetchone()
            if row is not None and int(row.spent or 0) >= charge.limit:
                oldest = row.oldest
                if isinstance(oldest, str):
                    oldest = datetime.fromisoformat(oldest)
                retry = charge.window_seconds
                if isinstance(oldest, datetime):
                    left = (oldest + timedelta(seconds=charge.window_seconds) - now).total_seconds()
                    retry = int(min(max(left, 1), charge.window_seconds) + 0.999)
                raise _refused(charge, retry)  # rolls the inserts back
    await _maybe_clean_up(now)


async def _maybe_clean_up(now: datetime) -> None:
    """Forget events older than a day, at most once every quarter of an hour."""
    global _last_cleanup
    clock = time.monotonic()
    if clock - _last_cleanup < _CLEANUP_EVERY_SECONDS:
        return
    _last_cleanup = clock
    async with async_engine.begin() as conn:
        await conn.execute(
            text("DELETE FROM rate_limit_events WHERE created_at < :cutoff"),
            {"cutoff": now - timedelta(seconds=DAY_SECONDS)},
        )


async def model_turn(user_id: object, workspace_id: str | None, *, chars: int) -> None:
    """One model turn (the chat, the gateway) of ``user_id`` in ``workspace_id``,
    asking a model to read ``chars`` characters."""
    rules = limits()
    user = f"user:{user_id}"
    charges = [
        _rate(user, MODEL_TURNS, rules.model_turns_per_user),
        _budget(user, MODEL_CHARS, rules.model_chars_per_user_per_day, chars),
    ]
    if workspace_id:
        workspace = f"workspace:{workspace_id}"
        charges += [
            _rate(workspace, MODEL_TURNS, rules.model_turns_per_workspace),
            _budget(workspace, MODEL_CHARS, rules.model_chars_per_workspace_per_day, chars),
        ]
    await spend(*charges)


async def speech_request(user_id: object) -> None:
    """One speech request, counted before its text is prepared."""
    await spend(_rate(f"user:{user_id}", SPEECH, limits().speech_per_user))


async def speech_chars(user_id: object, *, chars: int) -> None:
    """``chars`` characters spoken on the platform's key."""
    await spend(
        _budget(f"user:{user_id}", SPEECH_CHARS, limits().speech_chars_per_user_per_day, chars)
    )


async def transcription(user_id: object, *, size: int) -> None:
    rules = limits()
    user = f"user:{user_id}"
    await spend(
        _rate(user, TRANSCRIBE, rules.transcribe_per_user),
        _budget(user, TRANSCRIBE_BYTES, rules.transcribe_bytes_per_user_per_day, size),
    )


async def web_search(user_id: object) -> None:
    await spend(_rate(f"user:{user_id}", WEB_SEARCH, limits().web_search_per_user))


async def search_suggestions(user_id: object) -> None:
    await spend(_rate(f"user:{user_id}", SEARCH_SUGGESTIONS, limits().search_suggestions_per_user))


def client_address(request: Request) -> str:
    """The client's address, as uvicorn resolved it (``X-Forwarded-For`` from the
    trusted proxies only)."""
    return request.client.host if request.client else "unknown"


async def sign_in(address: str) -> None:
    await spend(_rate(f"ip:{address}", SIGN_IN, limits().sign_in_per_ip))

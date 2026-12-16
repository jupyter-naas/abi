"""
Rate limiting: the token exchange, and the invitation routes (per inviting user, per
address, per invitation and, for the mail they send, per organization a day),
against abuse.
"""

from datetime import datetime, timedelta
from uuid import uuid4

from fastapi import HTTPException, Request, status
from naas_abi.apps.nexus.apps.api.app.core.config import settings
from naas_abi.apps.nexus.apps.api.app.core.database import async_engine
from naas_abi.apps.nexus.apps.api.app.core.datetime_compat import UTC
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine


def _bind(engine: AsyncEngine | None) -> AsyncEngine:
    """The engine to count on: the caller's, else the API's pool. A caller on an
    event loop of its own (the agent's admin tools run in ``asyncio.run`` on a
    worker thread) passes its engine: the pool's connections belong to the API's
    loop, and asyncpg refuses them anywhere else ("attached to a different loop")."""
    return engine if engine is not None else async_engine

# The longest window asked for in this process (``event_retention``).
_longest_window_seconds = 0


def _remember_window(window_seconds: int) -> None:
    global _longest_window_seconds
    _longest_window_seconds = max(_longest_window_seconds, int(window_seconds))


async def ensure_under_limit(
    identifier: str,
    endpoint: str,
    limit: int,
    window_seconds: int | None = None,
    *,
    engine: AsyncEngine | None = None,
) -> None:
    """Raise 429 when ``identifier`` already has ``limit`` recorded attempts in the
    window (``rate_limit_window_seconds`` unless given)."""
    if not settings.rate_limit_enabled:
        return

    window = settings.rate_limit_window_seconds if window_seconds is None else window_seconds
    _remember_window(window)
    window_start = datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=window)
    async with _bind(engine).begin() as conn:
        result = await conn.execute(
            text("""
                SELECT COUNT(*) as count
                FROM rate_limit_events
                WHERE identifier = :identifier
                  AND endpoint = :endpoint
                  AND created_at >= :window_start
            """),
            {"identifier": identifier, "endpoint": endpoint, "window_start": window_start},
        )
        count = result.fetchone().count

    if count >= limit:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many attempts. Please try again in {max(window // 60, 1)} minutes.",
            headers={"Retry-After": str(window)},
        )


async def record_attempt(
    identifier: str, endpoint: str, *, engine: AsyncEngine | None = None
) -> None:
    """Count one attempt by ``identifier`` against ``endpoint``."""
    if not settings.rate_limit_enabled:
        return

    async with _bind(engine).begin() as conn:
        await conn.execute(
            text("""
                INSERT INTO rate_limit_events (id, identifier, endpoint, created_at)
                VALUES (:id, :identifier, :endpoint, :created_at)
            """),
            {
                "id": f"rl-{uuid4().hex[:12]}",
                "identifier": identifier,
                "endpoint": endpoint,
                "created_at": datetime.now(UTC).replace(tzinfo=None),
            },
        )


async def check_rate_limit(
    identifier: str,
    endpoint: str,
    limit: int | None = None,
    window_seconds: int | None = None,
    *,
    engine: AsyncEngine | None = None,
) -> None:
    """Refuse once ``identifier`` hit ``limit`` attempts, then count this one.

    Counts every call. For sign-in attempts that should only count failures,
    use ``ensure_under_limit`` then ``record_attempt`` on failure.
    """
    await ensure_under_limit(
        identifier,
        endpoint,
        settings.rate_limit_attempts if limit is None else limit,
        window_seconds,
        engine=engine,
    )
    await record_attempt(identifier, endpoint, engine=engine)


INVITATION_MAIL = "/api/invitations/mail"
# A person's sign-in mail sent again (the member routes' resend, the invitations'):
# once a window for one person, whoever asks.
RESEND_LIMIT = "/api/invitations/resend"
_DAY_SECONDS = 24 * 60 * 60


async def check_invitation_mail_quota(
    organization_id: str | None,
    workspace_id: str | None,
    *,
    engine: AsyncEngine | None = None,
) -> None:
    """Count one invitation email against the day's quota of the organization (or of
    the workspace, for one in none): ``invitation_mails_per_day``."""
    scope = f"org:{organization_id}" if organization_id else f"ws:{workspace_id or '-'}"
    await check_rate_limit(
        scope, INVITATION_MAIL, settings.invitation_mails_per_day, _DAY_SECONDS, engine=engine
    )


# The shortest time an event is kept: a day, the longest window of this module
# (the invitation mails). ``event_retention`` keeps longer windows whole.
EVENT_RETENTION = timedelta(hours=24)


def event_retention() -> timedelta:
    """How long an event is kept, read when the purge runs: no window loses an
    event it still counts. The longest of a day, the configured default window
    (``rate_limit_window_seconds``, which an operator may set above a day), the
    explicit windows of this module, and the longest window asked for in this
    process."""
    return max(
        EVENT_RETENTION,
        timedelta(seconds=settings.rate_limit_window_seconds),
        timedelta(seconds=_DAY_SECONDS),
        timedelta(seconds=_longest_window_seconds),
    )


async def cleanup_old_rate_limit_events() -> None:
    """Delete the rate limit events no window counts any more (older than
    ``event_retention()``), on a schedule (``services/housekeeping``)."""
    cutoff = datetime.now(UTC).replace(tzinfo=None) - event_retention()

    async with async_engine.begin() as conn:
        await conn.execute(
            text("DELETE FROM rate_limit_events WHERE created_at < :cutoff"),
            {"cutoff": cutoff},
        )


def get_rate_limit_identifier(request: Request, user_id: str | None = None) -> str:
    """Get the identifier for rate limiting (user_id if authenticated, otherwise IP)."""
    if user_id:
        return f"user:{user_id}"
    if request.client:
        return f"ip:{request.client.host}"
    return "unknown"

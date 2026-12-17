"""Nexus's scheduled cleanup of the rows that only grow (#904, An3).

* ``rate_limit_events``: an attempt is counted within its window, so the rows
  older than ``rate_limit.event_retention()`` (at least a day, and the longest
  window configured or asked for) are dropped.
* ``auth_sessions``: a session that ended (signed out, revoked, expired) more
  than ``SESSION_RETENTION`` ago is dropped, except each user's most recent row,
  whose groups view-as reads (``services/view_as``).

Every process runs it every ``HOUSEKEEPING_SECONDS`` (and first at start): each
step is an idempotent ``DELETE``, so two processes running it at once is harmless.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from naas_abi.apps.nexus.apps.api.app.core.datetime_compat import UTC
from naas_abi.apps.nexus.apps.api.app.services import rate_limit
from naas_abi.apps.nexus.apps.api.app.services.oidc.adapters.secondary.postgres import (
    OidcSessionSecondaryAdapterPostgres,
)

logger = logging.getLogger(__name__)

HOUSEKEEPING_SECONDS = 3600.0
SESSION_RETENTION = timedelta(days=30)

SessionFactory = Callable[[], Any]


async def run_housekeeping(sessions: SessionFactory, now: datetime | None = None) -> None:
    """One pass: old rate limit events, then sessions that ended long ago. Each
    step on its own: one that fails is logged and retried at the next pass, and
    never skips the other."""
    now = now or datetime.now(UTC).replace(tzinfo=None)
    try:
        await rate_limit.cleanup_old_rate_limit_events()
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 - retried at the next pass
        logger.warning("[housekeeping] rate limit events not purged", exc_info=True)
    try:
        async with sessions() as db:
            adapter = OidcSessionSecondaryAdapterPostgres(db)
            purged = await adapter.purge_ended_sessions(now - SESSION_RETENTION)
            await adapter.commit()
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 - retried at the next pass
        logger.warning("[housekeeping] ended sessions not purged", exc_info=True)
        return
    if purged:
        logger.info("[housekeeping] purged %d sessions that ended long ago", purged)


async def housekeeping_loop(
    sessions: SessionFactory, *, every: float = HOUSEKEEPING_SECONDS
) -> None:
    while True:
        try:
            await run_housekeeping(sessions)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - retried at the next pass
            logger.warning("[housekeeping] pass failed", exc_info=True)
        await asyncio.sleep(every)


_task: asyncio.Task[None] | None = None


def start_housekeeping(sessions: SessionFactory) -> asyncio.Task[None]:
    """Start the cleanup in this process. Idempotent."""
    global _task
    if _task is None or _task.done():
        _task = asyncio.get_running_loop().create_task(housekeeping_loop(sessions))
    return _task

"""The activity log's per-process queue: events recorded in batches, off the
request path.

``HttpActivityLogMiddleware`` adds one event per request with ``add``, which
never blocks on I/O: no thread and no round trip per request. A flusher
thread, started with the first event, sends what is queued through ``send``
(``ActivityLogService.record_many``) in batches of at most ``max_batch``
events: as soon as a batch is full, else every ``interval_seconds``. Batches
are sent one at a time, in the order the events were added, so each actor's
events keep their order in the log.

When the queue holds ``max_queue`` events (the engine is slow or away), the
oldest is dropped for each new one, counted in ``dropped``; a warning says how
many at most once per ``warn_every_seconds``. A batch that fails is logged and
not retried: as before, recording never breaks or slows a request. ``close``
(at the app's shutdown) stops the flusher and sends what is left, for a
bounded time: past it, or once a batch fails, the rest is dropped and counted.

The queue itself is core's ``Batcher``, which IAM's action log uses too.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from naas_abi_core import logger
from naas_abi_core.services.activity_log.ActivityLogPort import ActivityEvent
from naas_abi_core.utils.Batcher import (
    DEFAULT_CLOSE_TIMEOUT_SECONDS,
    DEFAULT_INTERVAL_SECONDS,
    DEFAULT_MAX_BATCH,
    DEFAULT_MAX_QUEUE,
    DEFAULT_WARN_EVERY_SECONDS,
    Batcher,
)

__all__ = [
    "DEFAULT_CLOSE_TIMEOUT_SECONDS",
    "DEFAULT_INTERVAL_SECONDS",
    "DEFAULT_MAX_BATCH",
    "DEFAULT_MAX_QUEUE",
    "DEFAULT_WARN_EVERY_SECONDS",
    "ActivityLogBatcher",
]


def _warning(message: str) -> None:
    logger.warning(message)


class ActivityLogBatcher(Batcher[ActivityEvent]):
    def __init__(
        self,
        send: Callable[[list[ActivityEvent]], None],
        *,
        max_batch: int = DEFAULT_MAX_BATCH,
        interval_seconds: float = DEFAULT_INTERVAL_SECONDS,
        max_queue: int = DEFAULT_MAX_QUEUE,
        warn_every_seconds: float = DEFAULT_WARN_EVERY_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        warn: Callable[[str], None] = _warning,
    ) -> None:
        super().__init__(
            send,
            max_batch=max_batch,
            interval_seconds=interval_seconds,
            max_queue=max_queue,
            warn_every_seconds=warn_every_seconds,
            clock=clock,
            warn=warn,
            noun="activity log event",
            sink="the log",
            name="activity-log-flusher",
        )

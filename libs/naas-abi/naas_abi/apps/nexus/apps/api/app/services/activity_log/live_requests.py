"""The request log live, for the Requests page (#1916): one tail per API process, while
someone watches, as Activity's events (``event_log.live``).

The activity log has no sequence across actors: the tail reads the requests by time
(``query_across``). A request is recorded once it is answered, stamped with the time it
arrived, so a slow one is stored after quicker ones stamped later: each read goes back
``LOOKBACK`` before the newest request seen, and the requests already sent (by id) are left
out. A request stored more than ``LOOKBACK`` after a later one was is not sent live; Refresh
reads it.

``LiveRequestsHub`` reads about every ``interval`` seconds, and only while at least one viewer
is subscribed: the first viewer starts the tail, the last one to leave stops it. A viewer keeps
the requests of its actor and search (``matches``) in a bounded queue: a slow viewer loses its
oldest requests, it never holds up the tail.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.activity_log.requests import matches

logger = logging.getLogger(__name__)

# How often the tail reads the log while someone watches.
TAIL_INTERVAL_SECONDS = 2.0
# How far back each read goes before the newest request seen (requests stored late).
LOOKBACK = timedelta(seconds=60)
# Requests read per query; a full page is followed at once by the next.
TAIL_BATCH = 500
# Requests a viewer holds before it loses its oldest.
VIEWER_QUEUE = 2_000

Row = dict[str, Any]
# The requests at or after a time, oldest first, at most ``limit`` (``request_view`` rows).
ReadSince = Callable[[datetime, int], list[Row]]


def _at(row: Row) -> datetime:
    return datetime.fromisoformat(row["at"])


class LiveRequestViewer:
    def __init__(self, actor: str, q: str, start: datetime, max_queue: int) -> None:
        self.actor = actor
        self.q = q.strip()
        # When it subscribed: a catch-up read reaches it, the tail sends what is recorded on.
        self.start = start
        self._rows: deque[Row] = deque()
        self._max = max_queue
        self._ready = asyncio.Event()
        self.dropped = 0

    def keeps(self, row: Row) -> bool:
        return (not self.actor or row["actor"] == self.actor) and matches(row, self.q)

    def offer(self, row: Row) -> None:
        if not self.keeps(row):
            return
        if len(self._rows) >= self._max:
            self._rows.popleft()
            self.dropped += 1
        self._rows.append(row)
        self._ready.set()

    async def get(self) -> Row:
        while not self._rows:
            self._ready.clear()
            await self._ready.wait()
        return self._rows.popleft()

    def drain(self, limit: int) -> list[Row]:
        batch: list[Row] = []
        while self._rows and len(batch) < limit:
            batch.append(self._rows.popleft())
        return batch


class LiveRequestsHub:
    def __init__(
        self,
        read_since: ReadSince,
        *,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        interval: float = TAIL_INTERVAL_SECONDS,
        lookback: timedelta = LOOKBACK,
        batch: int = TAIL_BATCH,
        max_queue: int = VIEWER_QUEUE,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    ) -> None:
        self._read_since = read_since
        self._now = now
        self._interval = interval
        self._lookback = lookback
        self._batch = batch
        self._max_queue = max_queue
        self._sleep = sleep
        self._viewers: set[LiveRequestViewer] = set()
        self._task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()
        # The tail starts here (the first viewer's arrival) and follows the newest request.
        self.start = now()
        self.newest = self.start
        # The ids sent, with their time: dropped once they fall out of the lookback.
        self._sent: dict[str, datetime] = {}
        self.reads = 0

    @property
    def running(self) -> bool:
        return self._task is not None

    @property
    def viewers(self) -> int:
        return len(self._viewers)

    def _read_once(self) -> list[Row]:
        """The requests not sent yet, from ``LOOKBACK`` before the newest one seen."""
        since = max(self.start, self.newest - self._lookback)
        fresh: list[Row] = []
        while True:
            rows = self._read_since(since, self._batch)
            self.reads += 1
            for row in rows:
                if row["id"] in self._sent:
                    continue
                at = _at(row)
                self._sent[row["id"]] = at
                self.newest = max(self.newest, at)
                fresh.append(row)
            if len(rows) < self._batch or _at(rows[-1]) <= since:
                break
            since = _at(rows[-1])
        horizon = self.newest - self._lookback
        self._sent = {key: at for key, at in self._sent.items() if at >= horizon}
        return fresh

    async def _tail(self) -> None:
        while True:
            try:
                rows = await asyncio.to_thread(self._read_once)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - the log may come back: read again later
                logger.exception("live requests: the log could not be read")
                rows = []
            for row in rows:
                for viewer in list(self._viewers):
                    viewer.offer(row)
            await self._sleep(self._interval)

    @contextlib.asynccontextmanager
    async def subscribe(self, actor: str = "", q: str = "") -> AsyncIterator[LiveRequestViewer]:
        """A viewer of the requests recorded from now on (``start``: when it subscribed)."""
        async with self._lock:
            if self._task is None:
                # Only what is recorded from now on: the page has read the rest.
                self.start = self.newest = self._now()
                self._sent = {}
                self._task = asyncio.create_task(self._tail())
            viewer = LiveRequestViewer(actor, q, self._now(), self._max_queue)
            self._viewers.add(viewer)
        try:
            yield viewer
        finally:
            async with self._lock:
                self._viewers.discard(viewer)
                if not self._viewers and self._task is not None:
                    task, self._task = self._task, None
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await task


__all__ = ["LOOKBACK", "LiveRequestViewer", "LiveRequestsHub"]

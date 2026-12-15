"""The event log live, for the Activity page: one tail per API process, while someone watches.

``LiveEventsHub`` reads the events stored after the last one it read (``read_after``: the
store's ``seq``) about every ``interval`` seconds, and only while at least one viewer is
subscribed: the first viewer starts the tail, the last one to leave stops it. Each read is
one store query and one serialization for every viewer of the process; a viewer keeps the
events its own filter matches (``EventFilter.matches``, the store's filter language, and the
search) in a bounded queue: a slow viewer loses its oldest events, it never holds up the tail.

It reads the store, not the bus: nothing is added to the publish path, every stored type is
seen (registered or not), and each event carries its ``seq``, so a viewer can catch up from
the last one it holds and drop the ones it already has.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import weakref
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, Generic, TypeVar

from naas_abi_core.services.event.EventFilter import matches

logger = logging.getLogger(__name__)

# How often the tail reads the store while someone watches.
TAIL_INTERVAL_SECONDS = 2.0
# Events read per query; a full page is followed at once by the next.
TAIL_BATCH = 500
# Events a viewer holds before it loses its oldest.
VIEWER_QUEUE = 2_000

Event = dict[str, Any]
ReadAfter = Callable[[int, int], list[Event]]


def keeps(event: Event, json_filter: dict[str, Any] | None, q: str) -> bool:
    """Whether a viewer's filter and search keep ``event`` (a serialized event)."""
    if json_filter and not matches(event, json_filter, event_type=event.get("_class_uri")):
        return False
    if q:
        own = {k: v for k, v in event.items() if not k.startswith("_") or k == "_uri"}
        if q.lower() not in json.dumps(own, default=str).lower():
            return False
    return True


class LiveViewer:
    def __init__(
        self, json_filter: dict[str, Any] | None, q: str, start_seq: int, max_queue: int
    ) -> None:
        self.json_filter = json_filter
        self.q = q.strip()
        # Events after it come from the tail; before it, from a catch-up read.
        self.start_seq = start_seq
        self._events: deque[Event] = deque()
        self._max = max_queue
        self._ready = asyncio.Event()
        self.dropped = 0

    def offer(self, event: Event) -> None:
        if not keeps(event, self.json_filter, self.q):
            return
        if len(self._events) >= self._max:
            self._events.popleft()
            self.dropped += 1
        self._events.append(event)
        self._ready.set()

    async def get(self) -> Event:
        while not self._events:
            self._ready.clear()
            await self._ready.wait()
        return self._events.popleft()

    def drain(self, limit: int) -> list[Event]:
        batch: list[Event] = []
        while self._events and len(batch) < limit:
            batch.append(self._events.popleft())
        return batch


class LiveEventsHub:
    def __init__(
        self,
        read_after: ReadAfter,
        max_seq: Callable[[], int],
        *,
        interval: float = TAIL_INTERVAL_SECONDS,
        batch: int = TAIL_BATCH,
        max_queue: int = VIEWER_QUEUE,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    ) -> None:
        self._read_after = read_after
        self._max_seq = max_seq
        self._interval = interval
        self._batch = batch
        self._max_queue = max_queue
        self._sleep = sleep
        self._viewers: set[LiveViewer] = set()
        self._task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()
        self.cursor = 0
        # What the tail cost: store reads and events read since the hub was made.
        self.reads = 0
        self.events_read = 0

    @property
    def running(self) -> bool:
        return self._task is not None

    @property
    def viewers(self) -> int:
        return len(self._viewers)

    async def _tail(self) -> None:
        while True:
            try:
                rows = await asyncio.to_thread(self._read_after, self.cursor, self._batch)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - the store may come back: read again later
                logger.exception("live events: the log could not be read")
                rows = []
            self.reads += 1
            self.events_read += len(rows)
            for event in rows:
                seq = event.get("_seq")
                if isinstance(seq, int) and seq > self.cursor:
                    self.cursor = seq
                for viewer in list(self._viewers):
                    viewer.offer(event)
            if len(rows) < self._batch:
                await self._sleep(self._interval)

    @contextlib.asynccontextmanager
    async def subscribe(
        self, json_filter: dict[str, Any] | None = None, q: str = ""
    ) -> AsyncIterator[LiveViewer]:
        """A viewer of the events stored from now on (``start_seq``: the last one before)."""
        async with self._lock:
            if self._task is None:
                # Only what is stored from now on: the page has read the rest.
                self.cursor = await asyncio.to_thread(self._max_seq)
                self._task = asyncio.create_task(self._tail())
            viewer = LiveViewer(json_filter, q, self.cursor, self._max_queue)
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


Hub = TypeVar("Hub")


class PerLoop(Generic[Hub]):
    """One hub per event loop of the process (its lock and task belong to that loop)."""

    def __init__(self, build: Callable[[], Hub]) -> None:
        self._build = build
        self._hubs: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, Hub] = (
            weakref.WeakKeyDictionary()
        )

    def get(self) -> Hub:
        loop = asyncio.get_running_loop()
        hub = self._hubs.get(loop)
        if hub is None:
            hub = self._hubs[loop] = self._build()
        return hub


__all__ = ["LiveEventsHub", "LiveViewer", "PerLoop", "keeps"]

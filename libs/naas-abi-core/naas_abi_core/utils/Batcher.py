"""A per-process queue of items sent in batches, off the caller's path.

``add`` never blocks on I/O: no thread and no round trip per item. A flusher
thread, started with the first item, sends what is queued through ``send`` in
batches of at most ``max_batch`` items: as soon as a batch is full, else every
``interval_seconds``. Batches are sent one at a time, in the order the items
were added.

When the queue holds ``max_queue`` items (the sink is slow or away), the
oldest is dropped for each new one, counted in ``dropped``; a warning says how
many at most once per ``warn_every_seconds``. A batch that fails is logged and
not retried: recording never breaks or slows the caller. ``close`` (at
shutdown) stops the flusher and sends what is left, for a bounded time: past
it, or once a batch fails, the rest is dropped and counted.

Nexus's HTTP activity log (``ActivityLogBatcher``, ADR 20261207_activity_log_batches)
and IAM's action log (``services/iam/action_log``, #1865) queue through it.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Generic, TypeVar

from naas_abi_core import logger

T = TypeVar("T")

DEFAULT_MAX_BATCH = 200
DEFAULT_INTERVAL_SECONDS = 2.0
DEFAULT_MAX_QUEUE = 10_000
DEFAULT_WARN_EVERY_SECONDS = 60.0
DEFAULT_CLOSE_TIMEOUT_SECONDS = 10.0


def _warning(message: str) -> None:
    logger.warning(message)


class Batcher(Generic[T]):
    """A per-process queue sent in batches by a flusher thread (module docstring).

    The warnings name one item ``noun`` ("activity log event"), the queue's
    sink ``sink`` ("the log"); ``name`` is the flusher thread's.
    """

    def __init__(
        self,
        send: Callable[[list[T]], None],
        *,
        max_batch: int = DEFAULT_MAX_BATCH,
        interval_seconds: float = DEFAULT_INTERVAL_SECONDS,
        max_queue: int = DEFAULT_MAX_QUEUE,
        warn_every_seconds: float = DEFAULT_WARN_EVERY_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        warn: Callable[[str], None] = _warning,
        noun: str = "item",
        sink: str = "the sink",
        name: str = "batch-flusher",
    ) -> None:
        if max_batch < 1 or max_queue < 1:
            raise ValueError("max_batch and max_queue must be at least 1")
        self._send = send
        self._max_batch = max_batch
        self._interval = interval_seconds
        self._max_queue = max_queue
        self._warn_every = warn_every_seconds
        self._clock = clock
        self._warn = warn
        self._noun = noun
        self._sink = sink
        self._name = name
        self._queue: deque[T] = deque()
        self._wake = threading.Condition()
        # Held while a batch is taken and sent: batches go one at a time, in order.
        self._sending = threading.Lock()
        self._thread: threading.Thread | None = None
        self._closed = False
        self._dropped = 0
        self._unreported = 0  # dropped since the last warning
        self._warned_at: float | None = None

    @property
    def dropped(self) -> int:
        """Events dropped since this queue was made: queue full, or closed."""
        return self._dropped

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def pending(self) -> int:
        return len(self._queue)

    def add(self, event: T) -> None:
        """Queue ``event``; the oldest is dropped when the queue is full."""
        with self._wake:
            if self._closed:
                self._dropped += 1
                return
            if len(self._queue) >= self._max_queue:
                self._queue.popleft()
                self._dropped += 1
                self._unreported += 1
            self._queue.append(event)
            if len(self._queue) >= self._max_batch:
                self._wake.notify()
            if self._thread is None:
                self._thread = threading.Thread(
                    target=self._run, name=self._name, daemon=True
                )
                self._thread.start()
            report = self._due_report()
        if report:
            self._warn(report)

    def flush(self) -> None:
        """Send everything queued now, in the caller's thread."""
        self._drain()

    def close(self, timeout: float = DEFAULT_CLOSE_TIMEOUT_SECONDS) -> None:
        """Stop the flusher and send what is left, for ``timeout`` seconds at
        most: past it, or once a batch fails, the rest is dropped and counted.
        Events added later are dropped. Idempotent."""
        give_up_at = time.monotonic() + timeout
        with self._wake:
            self._closed = True
            self._wake.notify()
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)  # it stops after the batch it is sending
        self._drain(give_up_at=give_up_at)
        with self._wake:
            report = self._due_report(force=True)
        if report:
            self._warn(report)

    def _drain(
        self, *, give_up_at: float | None = None, stop_when_closed: bool = False
    ) -> None:
        """Send what is queued, a batch at a time. ``give_up_at`` (closing):
        past it, or after a failed batch, drop the rest. ``stop_when_closed``
        (the flusher): leave the rest to ``close``."""
        with self._sending:
            while True:
                with self._wake:
                    if not self._queue or (stop_when_closed and self._closed):
                        return
                    if give_up_at is not None and time.monotonic() >= give_up_at:
                        self._drop_queued()
                        return
                    count = min(self._max_batch, len(self._queue))
                    batch = [self._queue.popleft() for _ in range(count)]
                try:
                    self._send(batch)
                except Exception as exc:  # noqa: BLE001 - never breaks the caller
                    self._warn(f"{len(batch)} {self._noun}s not recorded: {exc}")
                    if give_up_at is not None:
                        with self._wake:
                            self._drop_queued()
                        return

    def _drop_queued(self) -> None:
        """Count what is queued as dropped. Call holding ``_wake``."""
        count = len(self._queue)
        self._queue.clear()
        self._dropped += count
        self._unreported += count

    def _run(self) -> None:
        while True:
            with self._wake:
                deadline = time.monotonic() + self._interval
                while not self._closed and len(self._queue) < self._max_batch:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    self._wake.wait(remaining)
                if self._closed:
                    return
                report = self._due_report()
            if report:
                self._warn(report)
            self._drain(stop_when_closed=True)

    def _due_report(self, force: bool = False) -> str | None:
        """The warning for the drops not yet reported, at most once per
        ``warn_every_seconds`` (``force``: now). Call holding ``_wake``."""
        if not self._unreported:
            return None
        now = self._clock()
        if (
            not force
            and self._warned_at is not None
            and now - self._warned_at < self._warn_every
        ):
            return None
        count, self._unreported, self._warned_at = self._unreported, 0, now
        noun = self._noun if count == 1 else f"{self._noun}s"
        reason = (
            f"{self._sink} is closed or unreachable"
            if self._closed
            else f"the queue is full ({self._max_queue} {self._noun.rsplit(' ', 1)[-1]}s)"
        )
        return f"{count} {noun} dropped: {reason}"

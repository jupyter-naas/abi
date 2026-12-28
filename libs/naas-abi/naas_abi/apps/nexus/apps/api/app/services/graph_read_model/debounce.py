"""Debounced background work, one key at a time: a burst of writes to one graph is
counted once, after the burst, and never while a page renders; a burst of identity
changes is one sync of the identity graph (``main``)."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable

logger = logging.getLogger(__name__)


class Debouncer:
    """``schedule(key)`` runs ``work(key)`` ``delay`` seconds after the last call for
    that key. A key whose work is running is run again once it ends, if it was
    scheduled meanwhile; two runs of one key never overlap. A failure is logged.

    With ``spacing``, a key's next run also waits ``spacing`` times as long as its last
    run took, from its end (at most ``max_spacing`` seconds): a graph that takes a
    minute to count, written all the time, is not counted back to back."""

    def __init__(
        self,
        work: Callable[[str], Awaitable[None]],
        delay: float,
        *,
        spacing: float = 0.0,
        max_spacing: float = 900.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._work = work
        self.delay = delay
        self.spacing = spacing
        self.max_spacing = max_spacing
        self._clock = clock
        # Per key: when its last run ended and how long it took.
        self._last: dict[str, tuple[float, float]] = {}
        self._timers: dict[str, asyncio.TimerHandle] = {}
        self._running: set[str] = set()
        self._again: set[str] = set()
        self._tasks: set[asyncio.Task[None]] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        """The loop work runs on when ``schedule`` is called from another thread."""
        self._loop = loop

    def schedule(self, key: str, delay: float | None = None) -> None:
        """Run ``work(key)`` after ``delay`` (the debouncer's by default), from the loop
        or from any thread (then on the bound loop; nothing is run without one)."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        wait = self.delay if delay is None else delay
        if loop is not None and (self._loop is None or loop is self._loop):
            self._loop = self._loop or loop
            self._arm(key, wait)
        elif self._loop is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._arm, key, wait)
        else:
            logger.debug("Background work: no loop to run %s on", key)

    def pending(self, key: str) -> bool:
        return key in self._timers or key in self._running

    def cancel(self, key: str) -> None:
        timer = self._timers.pop(key, None)
        if timer is not None:
            timer.cancel()
        self._again.discard(key)

    async def drain(self) -> None:
        """Run what is scheduled now and wait for every run (tests, shutdown)."""
        for key, timer in list(self._timers.items()):
            timer.cancel()
            self._timers.pop(key, None)
            self._start(key)
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    def spaced(self, key: str, wait: float) -> float:
        """``wait``, or longer when the key's last run was long and ended recently."""
        last = self._last.get(key)
        if last is None or self.spacing <= 0:
            return wait
        ended, took = last
        rest = ended + min(self.spacing * took, self.max_spacing) - self._clock()
        return max(wait, rest)

    def _arm(self, key: str, wait: float) -> None:
        if key in self._running:
            self._again.add(key)
            return
        timer = self._timers.pop(key, None)
        if timer is not None:
            timer.cancel()
        assert self._loop is not None
        self._timers[key] = self._loop.call_later(self.spaced(key, wait), self._start, key)

    def _start(self, key: str) -> None:
        self._timers.pop(key, None)
        if key in self._running:
            self._again.add(key)
            return
        self._running.add(key)
        assert self._loop is not None
        task = self._loop.create_task(self._run(key))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _run(self, key: str) -> None:
        started = self._clock()
        try:
            await self._work(key)
        except Exception as exc:  # noqa: BLE001 - background work: the write stood
            logger.warning("Background work: %s failed (%s)", key, exc)
        finally:
            ended = self._clock()
            self._last[key] = (ended, ended - started)
            self._running.discard(key)
            if key in self._again:
                self._again.discard(key)
                self._arm(key, self.delay)


__all__ = ["Debouncer"]

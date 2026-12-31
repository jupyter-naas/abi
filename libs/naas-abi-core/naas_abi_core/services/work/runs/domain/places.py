"""The queue of the starts that wait for a free place.

The `agent_session` service runs a limited number of live agents. A start or a resume of a run that finds no free
place waits here (`RunStatus.WAITING`), and begins by itself once an agent gives its place back. It takes no place from
another agent, also from an idle one.

One queue serves every workspace of the work host, as the places are the engine's. The start asked for first goes
first. While starts wait, a new one goes behind them, with no try of its own.

The queue holds the order only: each waiting run is in the store (`Run.wait`), and the stage engine that has it does
the try (`Waiter.try_place`), with every check of a start made again. A restart puts the runs back in their order
(`RunService.adopt`), before the first try (`open`).

A pass begins when a place may be free (`poke`), and every `every` seconds for a report that got lost:

- it first ends the waits that are over (`Waiter.end_if_over`: the task left the column, is held, ...);
- it tries the first start, then the next one, until one finds no place;
- a start that found a place and failed leaves the queue, and the next one is tried;
- one that the engine could not check (a read failed, also the one of its workspace's offer, or of the forge's
  default branch) keeps its position, and
  the pass goes on to the next one;
- a service that does not answer ends the pass: each start keeps its position.
"""

import asyncio
import bisect
import contextvars
import logging
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Protocol

log = logging.getLogger(__name__)

# The time between two passes at least, and how often a pass begins with no report of a free place.
GAP_SECONDS = 1.0
EVERY_SECONDS = 30.0


class Tried(StrEnum):
    """What a try of a start gave."""

    STARTED = "started"
    FAILED = "failed"  # there was a place, and the start failed: its run says why
    OVER = "over"  # it does not wait any more: nothing starts
    NO_PLACE = "no_place"
    UNAVAILABLE = "unavailable"  # the agent session service does not serve now
    UNREAD = "unread"  # a read for this start failed: nothing is decided

    @property
    def waits(self) -> bool:
        return self in (Tried.NO_PLACE, Tried.UNAVAILABLE, Tried.UNREAD)


class Waiter(Protocol):
    """The stage engine of a waiting run."""

    async def try_place(self, run_id: str) -> Tried:
        """Starts the run, or resumes it, if a place is free."""
        ...

    async def end_if_over(self, run_id: str) -> bool:
        """Ends the wait when nothing is to start any more: whether it did."""
        ...

    def ahead_changed(self, run_id: str) -> None:
        """Another number of starts is ahead of the run (`StartQueue.ahead`)."""
        ...


@dataclass(order=True)
class _Entry:
    since: datetime
    joined: int
    run_id: str = field(compare=False)
    waiter: Waiter = field(compare=False)
    ahead: int = field(default=-1, compare=False)  # the last number told


class StartQueue:
    """Made and used on one event loop. A pass runs in the `contextvars` context the queue was made in, never in the
    one of the call that began it: each try acts for its own person."""

    def __init__(
        self,
        gap: float = GAP_SECONDS,
        every: float = EVERY_SECONDS,
        opened: bool = True,
    ) -> None:
        """`opened=False`: no pass before `open`, so that each waiting run has its place in the order first."""
        self._gap = gap
        self._every = every
        self._opened = opened
        self._context = contextvars.copy_context()
        self._entries: list[_Entry] = []
        self._joined = 0
        self._look = self._try = False  # what the next pass does
        self._pass: asyncio.Task[None] | None = None
        self._timer: asyncio.TimerHandle | None = None

    @property
    def size(self) -> int:
        """How many starts wait."""
        return len(self._entries)

    def join(self, run_id: str, since: datetime, waiter: Waiter) -> None:
        """The run waits from `since` on: behind each start asked for before. A place may have become free since its
        try: the queue tries again."""
        if any(entry.run_id == run_id for entry in self._entries):
            return
        self._joined += 1
        bisect.insort(self._entries, _Entry(since, self._joined, run_id, waiter))
        self._tell()
        self.poke()

    def leave(self, run_id: str) -> None:
        before = len(self._entries)
        self._entries = [e for e in self._entries if e.run_id != run_id]
        if len(self._entries) != before:
            self._tell()

    def ahead(self, run_id: str) -> int | None:
        """How many starts go before the run; None when it does not wait here."""
        return next(
            (n for n, entry in enumerate(self._entries) if entry.run_id == run_id),
            None,
        )

    def behind(self, since: datetime) -> int:
        """How many starts go before one that joins now, asked for at `since`."""
        return sum(entry.since <= since for entry in self._entries)

    def poke(self) -> None:
        """A place may be free: a pass tries the starts."""
        self._try = True
        self._begin()

    def look(self) -> None:
        """Something changed on a board: a pass ends the waits that are over, and tries nothing."""
        self._look = True
        self._begin()

    def open(self) -> None:
        self._opened = True
        self.poke()

    def drop(self) -> None:
        """No new pass, and nothing waits for the one in progress."""
        self._opened = False
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    async def settled(self) -> None:
        """Waits for the passes in progress and asked for (tests, shutdown)."""
        while self._pass is not None:
            await asyncio.wait([self._pass])

    def _begin(self) -> None:
        if not self._entries:
            self._look = self._try = False
        if self._pass is not None or not self._opened or not self._entries:
            return
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        self._pass = asyncio.get_running_loop().create_task(
            self._passes(), context=self._context.copy()
        )
        self._pass.add_done_callback(self._ended)

    def _ended(self, done: asyncio.Task[None]) -> None:
        self._pass = None
        if not done.cancelled() and (error := done.exception()) is not None:
            log.error("the queue of waiting starts: %r", error)
        if self._look or self._try:
            self._begin()  # asked for as the last pass ended
        if self._pass is None and self._opened and self._entries:
            self._timer = asyncio.get_running_loop().call_later(self._every, self.poke)

    async def _passes(self) -> None:
        while self._opened and self._entries and (self._look or self._try):
            trying, self._look, self._try = self._try, False, False
            await self._end_the_over()
            if trying:
                await self._try_in_order()
            await asyncio.sleep(self._gap)

    async def _end_the_over(self) -> None:
        for entry in list(self._entries):
            try:
                if await entry.waiter.end_if_over(entry.run_id):
                    self.leave(entry.run_id)
            except Exception:
                log.warning(
                    "could not read whether %s still waits for a place",
                    entry.run_id,
                    exc_info=True,
                )

    async def _try_in_order(self) -> None:
        passed: set[str] = set()
        while self._opened:
            entry = next((e for e in self._entries if e.run_id not in passed), None)
            if entry is None:
                return
            try:
                tried = await entry.waiter.try_place(entry.run_id)
            except Exception:
                log.exception("could not try the start of %s", entry.run_id)
                tried = Tried.UNREAD
            if tried in (Tried.NO_PLACE, Tried.UNAVAILABLE):
                return
            if tried is Tried.UNREAD:
                passed.add(entry.run_id)
            else:
                self.leave(entry.run_id)

    def _tell(self) -> None:
        for number, entry in enumerate(self._entries):
            if entry.ahead != number:
                entry.ahead = number
                entry.waiter.ahead_changed(entry.run_id)

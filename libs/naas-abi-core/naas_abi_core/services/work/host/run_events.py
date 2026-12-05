"""The events of a run: the events of its agent session while the run had it (`WorkService.run_events`).

A run's session belongs to the person the run acts for. When the run ends (a stop, or
its column's stay is over), the session stays theirs and open: what they do with it
then is theirs alone. So the events of a run are those of its current stay only:

* from when it was last started or resumed (``asked_at``, else ``started_at``);
* to when it ended (``ended_at``), and the end of the turn that ran then (a stop
  cancels the turn: its last events can come just after the run's end).

A run that is live when the stream opens is read again (as the caller, who must still
read its task) before the stream gives an event later than the last read, and every
``RUN_CHECK_SECONDS`` while no event comes. Once the run ended, the stream ends after
its last event. A run that started a new stay meanwhile (a resume) ends the stream at
the last event read while the old stay was live: a client that connects again (an
``EventSource`` does, with ``Last-Event-ID``) gets the events of the new stay.

A stream that starts after a ``seq`` (a client that connects again) reads the
``REPLAY_EVENTS`` events before it too, for the turn in progress only: it gives none
of them. So a stream that starts after the run's end, during the turn that ran then,
gives the rest of that turn; a start point in what the owner did later gives nothing.
A start point more than ``REPLAY_EVENTS`` events after the run's end gives nothing.

The serving engine applies these rules, also for a reader over NATS (``run_events`` on the work transfer stream
``abi.svc.work.v1.events``): no caller gets the session's other events. The ``seq`` of the events given can skip.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime

from naas_abi_core.services.agent_session.AgentSessionPorts import (
    EventKind,
    SessionEvent,
    SessionEventStream,
)
from naas_abi_core.services.work.runs.domain.models import RunStatus
from naas_abi_core.services.work.WorkPorts import Run

# How often a live run is read again while no event comes.
RUN_CHECK_SECONDS = 2.0
# How long the stream waits, after the run ended, for the end of the turn that ran then.
TURN_END_SECONDS = 10.0
# The events before a stream's start point it reads again, for the turn in progress only.
REPLAY_EVENTS = 64
# The statuses of a live run (``RunStatus.live``).
LIVE = frozenset(status.value for status in RunStatus if status.live)


def is_live(run: Run) -> bool:
    return run.status in LIVE


def stay_start(run: Run) -> datetime:
    """When the run's current stay began: its last start or resume."""
    return run.asked_at or run.started_at


class RunEventStream(SessionEventStream):
    """The events of ``run``'s current stay after ``after_seq``, from the session's
    ``stream``, which starts at most ``REPLAY_EVENTS`` events before it (``replay_from``):
    the events up to ``after_seq`` are read for the turn in progress, never given.
    ``read_run``: the run as stored now; None when it is gone, or the caller may no
    longer read it (the stream then ends)."""

    def __init__(
        self,
        stream: SessionEventStream,
        run: Run,
        read_run: Callable[[], Run | None],
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        monotonic: Callable[[], float] = time.monotonic,
        *,
        after_seq: int = 0,
    ) -> None:
        self._stream = stream
        self._after = after_seq
        self._read_run = read_run
        self._clock = clock
        self._monotonic = monotonic
        self._since = stay_start(run)
        self._live = is_live(run)
        self._until = None if self._live else run.ended_at
        self._checked_at = clock()
        self._checked_mono = monotonic()
        self._ended_mono: float | None = None if self._live else monotonic()
        self._turn: str | None = None  # the turn in progress, as its events show it
        self._done = False

    @property
    def ended(self) -> bool:
        return self._done or self._stream.ended

    @ended.setter
    def ended(self, value: bool) -> None:
        """The port's ``ended`` is writable: true ends the stream here."""
        self._done = self._done or value

    def read(self, timeout: float | None = None) -> SessionEvent | None:
        if self.ended:
            return None
        event = self._stream.read(timeout)
        if event is None:
            self._quiet()
            return None
        if event.at < self._since:
            return None  # before this stay: an earlier stay, or what the owner did then
        if self._live and event.at > self._checked_at:
            self._check()
            if self._done:
                return None
        if not self._live and not self._of_the_stay(event):
            self._done = True
            return None
        self._follow_turn(event)
        return event if event.seq > self._after else None  # a replayed one: read only

    def close(self) -> None:
        self._stream.close()

    def _of_the_stay(self, event: SessionEvent) -> bool:
        """Of an ended run: up to its end, then the events of the turn that ran then."""
        if self._until is not None and event.at <= self._until:
            return True
        return self._turn is not None and event.turn_id == self._turn

    def _follow_turn(self, event: SessionEvent) -> None:
        if event.kind is EventKind.TURN_END:
            self._turn = None
            if not self._live and (self._until is None or event.at > self._until):
                self._done = True  # the run ended, and so did the turn that ran then
        elif event.turn_id is not None:
            self._turn = event.turn_id

    def _quiet(self) -> None:
        """No event came: read a live run again from time to time; end the stream of an
        ended run once its last turn ended, or after ``TURN_END_SECONDS``."""
        now = self._monotonic()
        if self._live and now - self._checked_mono >= RUN_CHECK_SECONDS:
            self._check()
        if not self._live and not self._done:
            assert self._ended_mono is not None
            if self._turn is None or now - self._ended_mono >= TURN_END_SECONDS:
                self._done = True

    def _check(self) -> None:
        checked_at = self._clock()
        run = self._read_run()
        self._checked_mono = self._monotonic()
        if run is None or stay_start(run) != self._since:
            # Gone, no longer readable, or a new stay: what came after the last read
            # may be the owner's alone.
            self._done = True
            return
        self._checked_at = checked_at
        if not is_live(run):
            self._live = False
            self._until = run.ended_at
            self._ended_mono = self._checked_mono


def replay_from(after_seq: int) -> int:
    """Where the session's stream of a ``RunEventStream`` after ``after_seq`` starts."""
    return max(0, after_seq - REPLAY_EVENTS)

"""The events of a run: the events of its agent session while the run had it (`WorkService.run_events`).

A run's session belongs to the person the run acts for. When the run ends (a stop, or
its column's stay is over), the session stays theirs and open: what they do with it
then is theirs alone. So the events of a run are those of its current stay only:

* from when it was last started or resumed (``asked_at``, else ``started_at``);
* to when it ended (``ended_at``), and the end of the turn that ran then (a stop
  cancels the turn: its last events can come just after the run's end).

The stream reads the run again (as the caller, who must still read its task) at most
once in ``RUN_CHECK_SECONDS``. An event later than the last read waits for the next
read: it is given only when that read shows it in the stay. So, while a run is live, its
events can come up to ``RUN_CHECK_SECONDS`` late. An event read before a read of the run
that shows the same live stay is given, whatever its time: it was stored before that read.
(The events are stamped by the ``agent_session`` runner of the serving engine, also for a
session on a machine, so their times and the run's are of one clock.) A read that fails with an error that
is not "gone" or "refused" is raised by ``read``, and the event waits for the next one.

* A run that is being resumed (live, its new stay not begun: it still has the old
  stay's ``ended_at``) is read as ended at ``ended_at``. An event after that waits until
  a read shows the new stay, which it is then of or not.
* A read that shows a new stay (a resume) moves the stream on to it: the events between
  the last one given and the new stay's start are not given (the end of the old stay,
  or what the owner did between the two).
* The stream ends once the run is not live and the turn that ran at its end ended (or
  after ``TURN_END_SECONDS``), or when the run is gone or the caller may no longer read
  it. A run that moved to another session (still live) is not an end: ``read`` raises
  ``WorkUnavailable``, so the reader opens the stream again. That cannot happen now: a
  run keeps its session for life (``AgentSessionRuns`` resumes a run on its own
  session id). A ``Runs`` adapter that moves a run to a new session must also make its
  readers start again from seq 0 there: a reader that connects again after the old
  session's last seq drops the new session's events up to it (here and in
  ``FollowStream``), and the raise drops the frame that a reader over NATS was building.

A stream that starts after a ``seq`` (a client that connects again) reads the
``REPLAY_EVENTS`` events before it too, for the turn in progress only: it gives none
of them. So a stream that starts after the run's end, during the turn that ran then,
gives the rest of that turn; a start point in what the owner did later gives nothing.
A start point more than ``REPLAY_EVENTS`` events after the run's end gives nothing.

The serving engine applies these rules, also for a reader over NATS (``run_events`` on the work transfer stream
``abi.svc.work.v1.events``): no caller gets the session's other events. The ``seq`` of the events given can skip.
"""

from __future__ import annotations

import enum
import time
from collections.abc import Callable
from datetime import UTC, datetime

from naas_abi_core.services.agent_session.AgentSessionPorts import (
    EventKind,
    SessionEvent,
    SessionEventStream,
)
from naas_abi_core.services.work.runs.domain.models import RunStatus
from naas_abi_core.services.work.WorkPorts import Run, WorkUnavailable

# At most one read of the run in this time.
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


class _Stay(enum.Enum):
    LIVE = "live"  # the stay runs: its events up to the last read
    RESUMING = "resuming"  # live, the new stay not begun: read as ended until it begins
    ENDED = "ended"  # the run is not live: its events up to its end, and its last turn


class RunEventStream(SessionEventStream):
    """The events of ``run``'s current stay after ``after_seq``, from the session's
    ``stream``, which starts at most ``REPLAY_EVENTS`` events before it (``replay_from``):
    the events up to ``after_seq`` are read for the turn in progress, never given.
    ``read_run``: the run as stored now; None when it is gone, or the caller may no
    longer read it (the stream then ends). ``checked_at``: the time taken just before
    ``run`` was read (now by default): the events up to it are of the stay ``run`` shows,
    and a later one waits for a read of the run."""

    def __init__(
        self,
        stream: SessionEventStream,
        run: Run,
        read_run: Callable[[], Run | None],
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        *,
        after_seq: int = 0,
        checked_at: datetime | None = None,
    ) -> None:
        self._stream = stream
        self._after = after_seq
        self._read_run = read_run
        self._clock = clock
        self._monotonic = monotonic
        self._sleep = sleep
        self._session_id = run.session_id
        self._since = stay_start(run)
        self._checked_at = checked_at if checked_at is not None else clock()
        self._checked_mono = monotonic()
        # An event later than the last read: it waits for the next one.
        self._held: SessionEvent | None = None
        self._turn: str | None = None  # the turn in progress, as its events show it
        self._done = False
        self._apply(run)

    @property
    def ended(self) -> bool:
        return self._done or (self._held is None and self._stream.ended)

    @ended.setter
    def ended(self, value: bool) -> None:
        """The port's ``ended`` is writable: true ends the stream here."""
        self._done = self._done or value

    def read(self, timeout: float | None = None) -> SessionEvent | None:
        if self._done:
            return None
        event, self._held = self._held, None
        if event is None:
            if self._stream.ended:
                return None
            event = self._stream.read(timeout)
        if event is None:
            self._quiet()
            return None
        while True:
            if event.at < self._since:
                return None  # before this stay: an earlier stay, or what the owner did then
            if self._given(event):
                self._follow_turn(event)
                # A replayed one (up to the start point) is read only.
                return event if event.seq > self._after else None
            if self._stay is _Stay.ENDED:
                self._done = True  # after the run's end, and not of its last turn
                return None
            # Later than the last read (a live stay), or after the end of a stay that a
            # resume will follow: the next read says whether it is of the stay.
            self._held = event  # also when the read fails: the next read tries again
            if not self._wait_for_check(timeout):
                return None
            stay, since = self._stay, self._since
            self._check()
            self._held = None
            if self._done:
                return None
            if stay is _Stay.LIVE and self._stay is _Stay.LIVE and self._since == since:
                # Stored before a read that shows the same live stay: of the stay, whatever
                # its time says.
                self._follow_turn(event)
                return event if event.seq > self._after else None

    def close(self) -> None:
        self._stream.close()

    def _given(self, event: SessionEvent) -> bool:
        """Whether ``event`` (of this stay or later) is of the stay, as the last read
        showed it."""
        if self._stay is _Stay.LIVE:
            return event.at <= self._checked_at
        if self._until is not None and event.at <= self._until:
            return True
        return self._turn is not None and event.turn_id == self._turn

    def _wait_for_check(self, timeout: float | None) -> bool:
        """Waits for the time of the next read, at most ``timeout``: whether it came."""
        wait = RUN_CHECK_SECONDS - (self._monotonic() - self._checked_mono)
        if wait <= 0:
            return True
        if timeout is not None and wait > timeout:
            self._sleep(timeout)
            return False
        self._sleep(wait)
        return True

    def _follow_turn(self, event: SessionEvent) -> None:
        if event.kind is EventKind.TURN_END:
            self._turn = None
            if self._stay is _Stay.ENDED and (
                self._until is None or event.at > self._until
            ):
                self._done = True  # the run ended, and so did the turn that ran then
        elif event.turn_id is not None:
            self._turn = event.turn_id

    def _quiet(self) -> None:
        """No event came: read a live run again in time; end the stream of an ended run
        once its last turn ended, or after ``TURN_END_SECONDS``."""
        now = self._monotonic()
        if (
            self._stay is not _Stay.ENDED
            and now - self._checked_mono >= RUN_CHECK_SECONDS
        ):
            self._check()
        if self._stay is _Stay.ENDED and not self._done:
            if self._turn is None or now - self._ended_mono >= TURN_END_SECONDS:
                self._done = True

    def _check(self) -> None:
        checked_at = self._clock()
        self._checked_mono = self._monotonic()  # a read that fails waits its time too
        run = self._read_run()
        if run is None:
            self._done = True  # gone, or no longer readable
            return
        if run.session_id != self._session_id:
            # Still live, on another session: not an end. The reader opens the stream again, on that session.
            self._done = True
            raise WorkUnavailable(
                "The run moved to another agent session: read its events again."
            )
        start = stay_start(run)
        if start != self._since:
            # A new stay: what came between the last event given and its start may be
            # the owner's alone. The old stay's last turn is not followed any more.
            self._since = start
            self._turn = None
        self._checked_at = checked_at
        self._apply(run)

    def _apply(self, run: Run) -> None:
        """The stay as ``run`` shows it."""
        if not is_live(run):
            self._stay, self._until = _Stay.ENDED, run.ended_at
            self._ended_mono = self._monotonic()
        elif run.ended_at is not None and run.ended_at >= self._since:
            # Being resumed: it keeps the old stay's times until its new stay begins.
            self._stay, self._until = _Stay.RESUMING, run.ended_at
        else:
            self._stay, self._until = _Stay.LIVE, None


def replay_from(after_seq: int) -> int:
    """Where the session's stream of a ``RunEventStream`` after ``after_seq`` starts."""
    return max(0, after_seq - REPLAY_EVENTS)

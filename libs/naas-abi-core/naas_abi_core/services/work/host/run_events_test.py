"""The events of a run: only those of its current stay (``RunEventStream``)."""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta

import pytest

from naas_abi_core.services.agent_session.AgentSessionPorts import (
    EventKind,
    SessionEvent,
    SessionEventStream,
)
from naas_abi_core.services.work.host.run_events import (
    REPLAY_EVENTS,
    RUN_CHECK_SECONDS,
    RunEventStream,
    replay_from,
)
from naas_abi_core.services.work.WorkPorts import Run, WorkUnavailable

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def at(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


class Time:
    """The test's time, in seconds after ``T0``: the stream's waits move it on."""

    def __init__(self, now: float) -> None:
        self.now = now

    def clock(self) -> datetime:
        return at(self.now)

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def event(
    seq: int, seconds: float, kind=EventKind.TEXT, turn: str | None = "t1"
) -> SessionEvent:
    return SessionEvent("s1", seq, at(seconds), kind, {}, turn)


class Events(SessionEventStream):
    """The session's events, each once its time came; None while none is there."""

    def __init__(self, time: Time, *events: SessionEvent, ahead: float = 0) -> None:
        """``ahead``: the seconds the clock that stamps them is ahead of the test's."""
        self._time = time
        self._events = list(events)
        self._ahead = timedelta(seconds=ahead)
        self.ended = False  # an open session

    def read(self, timeout: float | None = None) -> SessionEvent | None:
        if self._events and self._events[0].at - self._ahead <= self._time.clock():
            return self._events.pop(0)
        self._time.sleep(timeout or 0)
        return None

    def close(self) -> None:
        pass


RUN = Run("r1", 1, "build", "in_progress", "running", at(0), "s1", asked_at=at(10))


class Stored:
    """The run as stored, from each given time on (an exception: that read fails); the
    times it was read."""

    def __init__(
        self, time: Time, *versions: tuple[float, Run | Exception | None]
    ) -> None:
        self._time = time
        self._versions = versions
        self.reads: list[float] = []

    def __call__(self) -> Run | None:
        self.reads.append(self._time.now)
        now = [run for since, run in self._versions if since <= self._time.now][-1]
        if isinstance(now, Exception):
            raise now
        return now


def stream_of(
    time: Time, run: Run, stored: Stored, *events: SessionEvent, after_seq: int = 0
) -> RunEventStream:
    return RunEventStream(
        Events(time, *events),
        run,
        stored,
        clock=time.clock,
        monotonic=time.monotonic,
        sleep=time.sleep,
        after_seq=after_seq,
    )


def ended_at_30(status: str = "stopped") -> Run:
    return dataclasses.replace(RUN, status=status, ended_at=at(30))


def read_all(
    stream: RunEventStream, time: Time, until: float
) -> list[tuple[int, float]]:
    """Each event given, with when, as the SSE body reads them (one second at most)."""
    given = []
    while not stream.ended and time.now < until:
        found = stream.read(1.0)
        if found is not None:
            given.append((found.seq, time.now))
    return given


def test_a_live_run_is_read_at_most_once_in_the_check_time():
    time = Time(11)
    stored = Stored(time, (0, RUN))
    stream = stream_of(
        time,
        RUN,
        stored,
        event(1, 5),  # of an earlier stay
        event(2, 11),
        event(3, 11.2),
        event(4, 11.5),
        event(5, 12),
        event(6, 20),
    )
    given = read_all(stream, time, until=25)
    # 3 came after the stream's first read of the run: it waits for the next one.
    assert given == [(2, 11), (3, 13), (4, 13), (5, 13), (6, 21)]
    gaps = [b - a for a, b in zip([11, *stored.reads], stored.reads, strict=False)]
    assert all(gap >= RUN_CHECK_SECONDS for gap in gaps), stored.reads
    assert not stream.ended


def test_events_after_the_first_read_of_the_run_wait_for_the_next_one():
    """The run was read at 11, and the stream was made at 14 (the session took long to open): the run ended at 12,
    and what its owner did at 13 is not of the stay."""
    time = Time(14)
    ended = dataclasses.replace(RUN, status="stopped", ended_at=at(12))
    stream = RunEventStream(
        Events(
            time,
            event(1, 10.5, turn=None),
            event(2, 13, EventKind.USER_MESSAGE, turn="t2"),
        ),
        RUN,
        Stored(time, (0, ended)),
        clock=time.clock,
        monotonic=time.monotonic,
        sleep=time.sleep,
        checked_at=at(11),
    )
    assert [seq for seq, _ in read_all(stream, time, until=30)] == [1]
    assert stream.ended


def test_a_run_that_ended_meanwhile_gives_its_last_turn_then_nothing():
    time = Time(11)
    ended = ended_at_30()
    stream = stream_of(
        time,
        RUN,
        Stored(time, (0, RUN), (30, ended)),
        event(1, 12),
        event(2, 31),  # the cancelled turn's last events, just after the run's end
        event(3, 32, EventKind.TURN_END),
        event(4, 33, EventKind.STATUS, turn=None),
        event(5, 50, EventKind.USER_MESSAGE, turn="t2"),  # its owner's own turn
    )
    assert [seq for seq, _ in read_all(stream, time, until=60)] == [1, 2, 3]
    assert stream.ended


def test_an_ended_run_gives_nothing_after_its_end_but_its_last_turn():
    time = Time(60)
    ended = dataclasses.replace(RUN, status="exited", ended_at=at(30))
    stream = stream_of(
        time,
        ended,
        Stored(time, (0, ended)),
        event(1, 12, turn=None),
        event(2, 50, EventKind.USER_MESSAGE, turn="t2"),
    )
    assert [seq for seq, _ in read_all(stream, time, until=80)] == [1]
    assert stream.ended


def test_a_stream_opened_while_the_run_is_resumed_gives_nothing_of_the_owner():
    """A resume keeps the old stay's times until the session runs again: the stream
    reads the run as ended until then."""
    time = Time(41)
    resuming = dataclasses.replace(RUN, status="starting", ended_at=at(30))
    resumed = dataclasses.replace(RUN, asked_at=at(45))
    stream = stream_of(
        time,
        resuming,
        Stored(time, (0, resuming), (47, resumed)),
        event(1, 12),
        event(2, 20, EventKind.TURN_END),
        event(
            3, 35, EventKind.USER_MESSAGE, turn="t2"
        ),  # the owner's, between the stays
        event(4, 36, EventKind.TURN_END, turn="t2"),
        event(5, 46, EventKind.USER_MESSAGE, turn="t3"),  # the new stay's brief
    )
    assert [seq for seq, _ in read_all(stream, time, until=60)] == [1, 2, 5]
    assert not stream.ended


def test_a_live_stream_moves_on_to_the_new_stay_of_a_resume():
    time = Time(11)
    resumed = dataclasses.replace(RUN, asked_at=at(41))
    stream = stream_of(
        time,
        RUN,
        Stored(time, (0, RUN), (41, resumed)),
        event(1, 11),
        event(
            2, 40.5, EventKind.USER_MESSAGE, turn="t2"
        ),  # the owner's, between the stays
        event(3, 42, EventKind.USER_MESSAGE, turn="t3"),
    )
    assert [seq for seq, _ in read_all(stream, time, until=60)] == [1, 3]
    assert not stream.ended


def test_a_run_gone_or_unreadable_ends_the_stream():
    time = Time(12)
    stream = stream_of(
        time, RUN, Stored(time, (0, RUN), (13, None)), event(1, 12), event(2, 14)
    )
    assert [seq for seq, _ in read_all(stream, time, until=30)] == [1]
    assert stream.ended


def test_a_run_on_another_session_is_read_again_not_ended():
    """Still live: the read fails (`WorkUnavailable`), so the reader opens the stream
    again and gets no end."""
    time = Time(12)
    moved = dataclasses.replace(RUN, session_id="s2")
    stream = stream_of(
        time, RUN, Stored(time, (0, RUN), (13, moved)), event(1, 12), event(2, 14)
    )
    assert stream.read(1.0).seq == 1  # type: ignore[union-attr]
    with pytest.raises(WorkUnavailable):
        read_all(stream, time, until=30)


def test_a_read_of_the_run_that_fails_is_raised_and_the_event_waits_for_the_next():
    """Not "gone" nor "refused" (a late host call): the stream does not end, and gives
    the event once a read shows it in the stay."""
    time = Time(11)
    stream = stream_of(
        time,
        RUN,
        Stored(time, (0, RUN), (12, TimeoutError("late")), (15, RUN)),
        event(1, 12),
    )
    with pytest.raises(TimeoutError):
        while True:
            stream.read(1.0)
    assert not stream.ended
    assert [seq for seq, _ in read_all(stream, time, until=20)] == [1]


def test_an_ended_run_gives_every_turn_of_its_stay():
    """A turn that ended before the run's end does not end the stream: only the turn that ran at its end does."""
    time = Time(60)
    ended = ended_at_30()
    stream = stream_of(
        time,
        ended,
        Stored(time, (0, ended)),
        event(1, 12, EventKind.TURN_START),
        event(2, 13, EventKind.TURN_END),
        event(3, 20, EventKind.TURN_START, turn="t2"),
        event(4, 29, turn="t2"),
        event(5, 31, EventKind.TURN_END, turn="t2"),  # cancelled by the stop
        event(6, 50, EventKind.TURN_START, turn="t3"),  # its owner's own turn
    )
    assert [seq for seq, _ in read_all(stream, time, until=80)] == [1, 2, 3, 4, 5]
    assert stream.ended


TAIL = (  # a stay whose last turn ran at the run's end (30), then its owner's own turn
    event(1, 12, EventKind.TURN_START),
    event(2, 29),
    event(3, 31),  # the turn that ran at the end, after it
    event(4, 32, EventKind.TURN_END),
    event(5, 50, EventKind.TURN_START, turn="t2"),
    event(6, 51, EventKind.TEXT, turn="t2"),
    event(7, 52, EventKind.TURN_END, turn="t2"),
)


def test_a_stream_that_starts_after_the_run_s_end_gives_the_rest_of_its_last_turn():
    """A client that connects again after the run's end (`Last-Event-ID`): the events before its start point are read
    again for the turn in progress, and not given."""
    time = Time(60)
    ended = ended_at_30()
    stream = stream_of(time, ended, Stored(time, (0, ended)), *TAIL, after_seq=3)
    assert [seq for seq, _ in read_all(stream, time, until=80)] == [4]
    assert stream.ended


@pytest.mark.parametrize("after_seq", [4, 5, 6])
def test_a_start_point_in_what_the_owner_did_later_gives_nothing(after_seq):
    time = Time(60)
    ended = ended_at_30()
    stream = stream_of(
        time, ended, Stored(time, (0, ended)), *TAIL, after_seq=after_seq
    )
    assert read_all(stream, time, until=80) == []
    assert stream.ended


def test_the_replay_starts_at_most_replay_events_before_the_start_point():
    assert replay_from(0) == 0
    assert replay_from(10) == 0
    assert replay_from(REPLAY_EVENTS + 5) == 5


def test_an_event_read_before_a_read_of_the_same_live_stay_is_given_whatever_its_time():
    """A clock ahead of the reader's does not hold the events of a live stay."""
    time = Time(12)
    stored = Stored(time, (0, RUN))
    stream = RunEventStream(
        Events(time, event(1, 22), event(2, 25), ahead=10),
        RUN,
        stored,
        clock=time.clock,
        monotonic=time.monotonic,
        sleep=time.sleep,
    )
    assert read_all(stream, time, until=20) == [(1, 14), (2, 16)]

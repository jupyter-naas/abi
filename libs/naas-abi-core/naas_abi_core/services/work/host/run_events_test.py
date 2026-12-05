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
    RunEventStream,
    replay_from,
)
from naas_abi_core.services.work.WorkPorts import Run

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def at(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


def event(
    seq: int, seconds: float, kind=EventKind.TEXT, turn: str | None = "t1"
) -> SessionEvent:
    return SessionEvent("s1", seq, at(seconds), kind, {}, turn)


class Events(SessionEventStream):
    """The session's events, one per read; None once they are all read."""

    def __init__(self, *events: SessionEvent) -> None:
        self._events = list(events)
        self.ended = False

    def read(self, timeout: float | None = None) -> SessionEvent | None:
        return self._events.pop(0) if self._events else None

    def close(self) -> None:
        self.ended = True


RUN = Run("r1", 1, "build", "in_progress", "running", at(0), "s1", asked_at=at(10))


class Stored:
    """The run as stored, and the times it was read."""

    def __init__(self, run: Run | None) -> None:
        self.run = run
        self.reads = 0

    def __call__(self) -> Run | None:
        self.reads += 1
        return self.run


def ticks(*times: datetime):
    """A clock that gives these times, one per reading."""
    left = iter(times)
    return lambda: next(left)


def read_all(stream: RunEventStream) -> list[int]:
    seqs = []
    for _ in range(50):
        if stream.ended:
            break
        found = stream.read(0)
        if found is not None:
            seqs.append(found.seq)
    return seqs


def test_a_live_run_gives_the_events_of_its_stay_and_reads_the_run_before_newer_ones():
    stored = Stored(RUN)
    clock = ticks(at(20), at(30), at(40))
    stream = RunEventStream(
        Events(event(1, 5), event(2, 12), event(3, 25), event(4, 35)),
        RUN,
        stored,
        clock=clock,
    )
    # 1 is of an earlier stay; 3 and 4 came after the last read: the run is read again first.
    assert read_all(stream) == [2, 3, 4]
    assert stored.reads == 2
    assert not stream.ended


def test_a_run_that_ended_meanwhile_gives_its_last_turn_then_nothing():
    ended = dataclasses.replace(RUN, status="stopped", ended_at=at(30))
    stored = Stored(ended)
    clock = ticks(at(15), at(40))
    stream = RunEventStream(
        Events(
            event(1, 12),
            event(2, 31),  # the cancelled turn's last events, just after the run's end
            event(3, 32, EventKind.TURN_END),
            event(4, 33, EventKind.STATUS, turn=None),
            event(5, 50, EventKind.USER_MESSAGE, turn="t2"),  # its owner's own turn
        ),
        RUN,
        stored,
        clock=clock,
    )
    assert read_all(stream) == [1, 2, 3]
    assert stream.ended


def test_an_ended_run_gives_nothing_after_its_end_but_its_last_turn():
    ended = dataclasses.replace(RUN, status="exited", ended_at=at(30))
    stream = RunEventStream(
        Events(
            event(1, 12, turn=None), event(2, 50, EventKind.USER_MESSAGE, turn="t2")
        ),
        ended,
        Stored(ended),
    )
    assert read_all(stream) == [1]
    assert stream.ended


def test_a_new_stay_or_a_run_the_caller_no_longer_reads_ends_the_stream():
    resumed = dataclasses.replace(RUN, asked_at=at(60))
    for now in (resumed, None):
        clock = ticks(at(15), at(70))
        stream = RunEventStream(
            Events(event(1, 12), event(2, 40), event(3, 65)),
            RUN,
            Stored(now),
            clock=clock,
        )
        # 2 may be what the owner did between the two stays: it is not given.
        assert read_all(stream) == [1]
        assert stream.ended


def test_an_ended_run_gives_every_turn_of_its_stay():
    """A turn that ended before the run's end does not end the stream: only the turn that ran at its end does."""
    ended = dataclasses.replace(RUN, status="stopped", ended_at=at(30))
    stream = RunEventStream(
        Events(
            event(1, 12, EventKind.TURN_START),
            event(2, 13, EventKind.TURN_END),
            event(3, 20, EventKind.TURN_START, turn="t2"),
            event(4, 29, turn="t2"),
            event(5, 31, EventKind.TURN_END, turn="t2"),  # cancelled by the stop
            event(6, 50, EventKind.TURN_START, turn="t3"),  # its owner's own turn
        ),
        ended,
        Stored(ended),
    )
    assert read_all(stream) == [1, 2, 3, 4, 5]
    assert stream.ended


def _tail() -> Events:
    """A stay whose last turn ran at the run's end (30), then its owner's own turn."""
    return Events(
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
    ended = dataclasses.replace(RUN, status="stopped", ended_at=at(30))
    stream = RunEventStream(_tail(), ended, Stored(ended), after_seq=3)
    assert read_all(stream) == [4]
    assert stream.ended


@pytest.mark.parametrize("after_seq", [4, 5, 6])
def test_a_start_point_in_what_the_owner_did_later_gives_nothing(after_seq):
    ended = dataclasses.replace(RUN, status="stopped", ended_at=at(30))
    stream = RunEventStream(_tail(), ended, Stored(ended), after_seq=after_seq)
    assert read_all(stream) == []
    assert stream.ended


def test_the_replay_starts_at_most_replay_events_before_the_start_point():
    assert replay_from(0) == 0
    assert replay_from(10) == 0
    assert replay_from(REPLAY_EVENTS + 5) == 5

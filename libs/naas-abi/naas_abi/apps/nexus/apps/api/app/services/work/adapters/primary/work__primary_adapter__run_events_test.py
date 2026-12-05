"""The events of a run: only those of its current stay (``RunEventStream``)."""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta

from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary.work__primary_adapter__run_events import (  # noqa: E501
    RunEventStream,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    EventKind,
    SessionEvent,
    SessionEventStream,
)
from naas_abi_core.services.work.WorkPorts import Run

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def at(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


def event(seq: int, seconds: float, kind=EventKind.TEXT, turn: str | None = "t1") -> SessionEvent:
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
        Events(event(1, 12, turn=None), event(2, 50, EventKind.USER_MESSAGE, turn="t2")),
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

"""The activity log's per-process queue: events recorded in batches, off the
request path."""

from __future__ import annotations

import threading

from naas_abi.apps.nexus.apps.api.app.services.activity_log.ActivityLogBatcher import (
    ActivityLogBatcher,
)
from naas_abi_core.services.activity_log.ActivityLogPort import ActivityEvent

WAIT = 5.0  # seconds a test waits for the flusher thread at most


def event(i: int) -> ActivityEvent:
    return ActivityEvent(actor_id="a", event_type="x", attributes={"i": i})


class Sink:
    """The batches sent, in order; ``arrived`` is set on each."""

    def __init__(self, fail_first: int = 0) -> None:
        self.batches: list[list[int]] = []
        self.threads: list[threading.Thread] = []
        self.arrived = threading.Event()
        self._fail = fail_first

    def __call__(self, events: list[ActivityEvent]) -> None:
        self.threads.append(threading.current_thread())
        if self._fail:
            self._fail -= 1
            raise RuntimeError("engine unavailable")
        self.batches.append([e.attributes["i"] for e in events])
        self.arrived.set()

    @property
    def sent(self) -> list[int]:
        return [i for batch in self.batches for i in batch]


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_a_full_batch_is_sent_at_once_by_the_flusher_thread():
    sink = Sink()
    batcher = ActivityLogBatcher(sink, max_batch=3, interval_seconds=60)
    for i in range(3):
        batcher.add(event(i))

    assert sink.arrived.wait(WAIT)
    assert sink.batches == [[0, 1, 2]]
    assert sink.threads[0] is not threading.current_thread()
    batcher.close()


def test_a_partial_batch_is_sent_after_the_interval():
    sink = Sink()
    batcher = ActivityLogBatcher(sink, max_batch=100, interval_seconds=0.05)
    batcher.add(event(0))
    batcher.add(event(1))

    assert sink.arrived.wait(WAIT)
    assert sink.batches == [[0, 1]]
    batcher.close()


def test_flush_sends_what_is_queued_in_order_and_in_batches_of_at_most_max_batch():
    sink = Sink()
    batcher = ActivityLogBatcher(sink, max_batch=2, interval_seconds=60)
    batcher.flush()  # nothing queued: nothing sent
    for i in range(5):
        batcher._queue.append(event(i))  # queued, flusher not woken

    batcher.flush()

    assert sink.batches == [[0, 1], [2, 3], [4]]
    assert batcher.pending == 0


def test_close_sends_what_is_left_and_later_events_are_dropped():
    sink = Sink()
    batcher = ActivityLogBatcher(sink, max_batch=100, interval_seconds=60)
    for i in range(5):
        batcher.add(event(i))

    batcher.close()
    batcher.add(event(5))
    batcher.close()  # twice is harmless

    assert sink.sent == [0, 1, 2, 3, 4]
    assert batcher.dropped == 1


def test_a_full_queue_drops_the_oldest_events_and_counts_them():
    sink = Sink()
    warnings: list[str] = []
    clock = Clock()
    batcher = ActivityLogBatcher(
        sink,
        max_batch=100,
        interval_seconds=60,
        max_queue=3,
        clock=clock,
        warn=warnings.append,
    )
    for i in range(5):
        batcher.add(event(i))

    assert batcher.dropped == 2
    assert warnings == ["1 activity log event dropped: the queue is full (3 events)"]
    clock.now += 30  # within the minute: counted, not logged again
    batcher.add(event(5))
    assert (batcher.dropped, len(warnings)) == (3, 1)
    clock.now += 31
    batcher.add(event(6))
    assert (batcher.dropped, len(warnings)) == (4, 2)
    # The drops since the last warning.
    assert warnings[1] == "3 activity log events dropped: the queue is full (3 events)"

    batcher.close()
    assert sink.sent == [4, 5, 6]


def test_a_failed_send_is_logged_and_the_flusher_goes_on():
    sink = Sink(fail_first=1)
    warnings: list[str] = []
    batcher = ActivityLogBatcher(sink, max_batch=1, interval_seconds=60, warn=warnings.append)
    batcher.add(event(0))  # its batch fails
    batcher.add(event(1))

    assert sink.arrived.wait(WAIT)
    batcher.close()
    assert sink.sent == [1]
    assert any("not recorded" in w for w in warnings)


def test_adding_never_waits_for_a_send_in_progress():
    release = threading.Event()
    started = threading.Event()

    def slow(events: list[ActivityEvent]) -> None:
        started.set()
        release.wait(WAIT)

    batcher = ActivityLogBatcher(slow, max_batch=1, interval_seconds=60)
    batcher.add(event(0))
    assert started.wait(WAIT)

    done = threading.Event()

    def add_more() -> None:
        for i in range(1, 50):
            batcher.add(event(i))
        done.set()

    threading.Thread(target=add_more).start()
    assert done.wait(1.0)  # while the send above is still blocked
    release.set()
    batcher.close()


def test_close_gives_up_after_a_failed_batch_and_counts_the_rest():
    sink = Sink(fail_first=1)
    warnings: list[str] = []
    batcher = ActivityLogBatcher(sink, max_batch=2, interval_seconds=60, warn=warnings.append)
    for i in range(3):
        batcher._queue.append(event(i))  # queued, flusher not started

    batcher.close()

    assert sink.batches == []  # the first batch failed: the engine is away
    assert batcher.dropped == 1 and batcher.pending == 0
    assert warnings[-1] == ("1 activity log event dropped: the log is closed or unreachable")


def test_close_sends_nothing_past_its_time():
    sink = Sink()
    batcher = ActivityLogBatcher(sink, max_batch=2, interval_seconds=60)
    for i in range(3):
        batcher._queue.append(event(i))

    batcher.close(timeout=0)

    assert sink.batches == []
    assert batcher.dropped == 3

"""The queue of the starts that wait for a free place: its order, who is ahead, and what a pass does."""

import asyncio
import contextvars
from datetime import UTC, datetime, timedelta

import pytest

from naas_abi_core.services.work.runs.domain.places import StartQueue, Tried

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 10, 12, 9, 0, tzinfo=UTC)
caller = contextvars.ContextVar("caller", default="engine")


class Engine:
    """A stage engine whose waiting runs start while there are `places`."""

    def __init__(self, places=0, **results):
        self.places = places
        self.results = results  # what the next try of a run gives instead
        self.over = set()
        self.tried = []
        self.told = []
        self.callers = set()
        self.queue = None

    async def try_place(self, run_id):
        self.tried.append(run_id)
        self.callers.add(caller.get())
        result = self.results.pop(run_id, None)
        if isinstance(result, Exception):
            raise result
        if result is not None:
            return result
        if self.places == 0:
            return Tried.NO_PLACE
        self.places -= 1
        return Tried.STARTED

    async def end_if_over(self, run_id):
        return run_id in self.over

    def ahead_changed(self, run_id):
        self.told.append((run_id, self.queue.ahead(run_id)))


async def queue_of(engine, *runs, gap=0.0, every=60.0):
    """Joined out of order: each run was asked for in the order named."""
    queue = engine.queue = StartQueue(gap, every)
    for n, run_id in reversed(list(enumerate(runs))):
        queue.join(run_id, T0 + timedelta(seconds=n), engine)
    await queue.settled()
    engine.tried.clear()
    engine.told.clear()
    return queue


async def test_the_start_asked_for_first_goes_first():
    engine = Engine()
    queue = await queue_of(engine, "a", "b", "c")
    assert [queue.ahead(run) for run in "abc"] == [0, 1, 2]

    engine.places = 1
    queue.poke()
    await queue.settled()

    assert engine.tried == ["a", "b"]  # and `b` finds no place
    assert [queue.ahead(run) for run in "abc"] == [None, 0, 1]
    assert engine.told == [("b", 0), ("c", 1)]


async def test_starts_of_two_engines_share_one_order():
    first, second = Engine(), Engine()
    queue = first.queue = second.queue = StartQueue(0.0)
    queue.join("a", T0, first)
    queue.join("b", T0 + timedelta(seconds=1), second)
    queue.join("c", T0 + timedelta(seconds=2), first)
    await queue.settled()
    first.tried.clear()

    first.places, second.places = 1, 0
    queue.poke()
    await queue.settled()

    assert (first.tried, second.tried) == (["a"], ["b"])
    assert (queue.ahead("b"), queue.ahead("c")) == (0, 1)


async def test_a_start_that_fails_gives_its_turn_to_the_next_one():
    engine = Engine(1, a=Tried.FAILED)
    queue = await queue_of(engine, "a", "b", "c")

    assert (queue.ahead("a"), queue.ahead("b"), queue.ahead("c")) == (None, None, 0)


@pytest.mark.parametrize("fault", [Tried.UNREAD, ConnectionError("no store")])
async def test_a_start_that_could_not_be_checked_keeps_its_position(fault):
    engine = Engine()
    queue = await queue_of(engine, "a", "b", "c")

    engine.places, engine.results["a"] = 1, fault
    queue.poke()
    await queue.settled()

    assert engine.tried == ["a", "b", "c"]
    assert (queue.ahead("a"), queue.ahead("c")) == (0, 1)


async def test_a_service_that_does_not_serve_changes_nothing():
    engine = Engine()
    queue = await queue_of(engine, "a", "b")

    engine.places, engine.results["a"] = 2, Tried.UNAVAILABLE
    queue.poke()
    await queue.settled()

    assert engine.tried == ["a"] and queue.size == 2


async def test_a_change_of_a_board_ends_the_waits_that_are_over_and_tries_nothing():
    engine = Engine()
    queue = await queue_of(engine, "a", "b")

    engine.over.add("a")
    queue.look()
    await queue.settled()

    assert engine.tried == [] and queue.ahead("b") == 0


async def test_nothing_is_tried_before_the_queue_opens():
    """A restart: each workspace puts its runs back first."""
    engine = Engine(1)
    queue = engine.queue = StartQueue(0.0, opened=False)
    queue.join("late", T0 + timedelta(seconds=1), engine)
    await asyncio.sleep(0.01)
    assert engine.tried == []
    queue.join("early", T0, engine)

    queue.open()
    await queue.settled()

    assert engine.tried == ["early", "late"] and queue.ahead("late") == 0


async def test_a_lost_report_of_a_free_place_is_late_and_not_lost():
    engine = Engine()
    queue = await queue_of(engine, "a", every=0.01)

    engine.places = 1
    async with asyncio.timeout(5):
        while queue.size:
            await asyncio.sleep(0.005)


async def test_a_dropped_queue_tries_nothing_more():
    engine = Engine()
    queue = await queue_of(engine, "a", every=0.01)

    queue.drop()
    engine.places = 1
    queue.poke()
    await asyncio.sleep(0.05)

    assert engine.tried == [] and queue.size == 1


async def test_a_pass_never_runs_in_the_context_of_the_call_that_began_it():
    engine = Engine()
    queue = engine.queue = StartQueue(0.0)
    caller.set("ada")

    queue.join("a", T0, engine)
    await queue.settled()

    assert engine.callers == {"engine"}


async def test_a_place_that_comes_free_as_a_pass_ends_is_not_missed():
    engine = Engine()
    queue = await queue_of(engine, "a")

    async def frees():
        engine.places = 1
        queue.poke()

    queue.poke()
    await asyncio.sleep(0)
    await frees()
    await queue.settled()

    assert queue.size == 0

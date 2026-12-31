import asyncio
import dataclasses
from datetime import UTC, date, datetime, timedelta

import pytest

from naas_abi_core.services.work.waits.adapters.secondary.board_wait_facts import (
    workflow_fact,
)
from naas_abi_core.services.work.waits.adapters.secondary.in_memory_project_places import (
    InMemoryProjectPlaces,
)
from naas_abi_core.services.work.waits.adapters.secondary.in_memory_wait_facts import (
    InMemoryWaitFacts,
)
from naas_abi_core.services.work.waits.adapters.secondary.in_memory_wait_history import (
    InMemoryWaitHistory,
)
from naas_abi_core.services.work.waits.domain.models import (
    AgentFact,
    Facts,
    Hand,
    InvalidStatsRange,
    On,
    ProjectFact,
    ProjectPlace,
    Route,
    RunFact,
    StatsReport,
    TaskFact,
    WaitKind,
)
from naas_abi_core.services.work.waits.domain.rules import BACKGROUND_PATIENCE
from naas_abi_core.services.work.waits.domain.waits import Waits
from naas_abi_core.services.work.workflows.domain.standard import (
    DEFAULT_RECIPES,
    standard,
)

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 11, 11, 9, 0, tzinfo=UTC)
MIN = timedelta(minutes=1)
HOUR = timedelta(hours=1)
STANDARD = workflow_fact(standard(1, 2, DEFAULT_RECIPES, 5))
WEB = ProjectFact(10, "w1")


class Clock:
    def __init__(self, now: datetime = T0) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def building(
    status: str = "blocked",
    since: datetime = T0,
    held: str | None = None,
    session: str = "session-1",
) -> Facts:
    """Task 12 in its build, its build agent on the agent session `session` in `status`."""
    task = TaskFact(12, 10, "in_progress", T0 - 10 * MIN, STANDARD, held)
    run = RunFact(
        "ab12", 12, "build", "in_progress", "builds", "running", T0 - 5 * MIN, session
    )
    return Facts(
        (AgentFact(session, status, since, 10),), (task,), {12: (run,)}, {}, (WEB,)
    )


class Counting(InMemoryWaitFacts):
    reads = 0

    async def facts(self):
        self.reads += 1
        await asyncio.sleep(0)
        return await super().facts()


def waits_of(
    facts: Facts = Facts(), clock: Clock | None = None, history=None, **options
):
    source = Counting(facts)
    history = history if history is not None else InMemoryWaitHistory()
    places = InMemoryProjectPlaces([ProjectPlace(10, "web", "w1", "Acme")])
    service = Waits(source, history, places, clock or Clock(), **options)
    return service, source, history


async def test_a_wait_opens_on_whom_it_waits_and_shows_among_the_open_waits():
    clock = Clock(T0 + MIN)
    waits, _, history = waits_of(building(), clock)
    await waits.start()

    [wait] = waits.open()
    assert (wait.id, wait.kind, wait.task_id, wait.on) == (
        "agent:session-1",
        WaitKind.BLOCKED,
        12,
        On.YOU,
    )
    [span] = await history.open_waits()
    # Its `since` came before the API started: it counts from the start.
    assert (span.opened, span.hands) == (T0 + MIN, (Hand(On.YOU, T0 + MIN),))
    await waits.stop()


async def test_a_wait_that_appears_while_the_api_runs_opens_at_its_since():
    clock = Clock(T0)
    waits, source, history = waits_of(Facts(), clock)
    await waits.start()

    clock.now = T0 + 2 * MIN
    source.set(building(since=T0 + MIN))
    await waits.refresh()

    [span] = await history.open_waits()
    assert span.opened == T0 + MIN
    await waits.stop()


async def test_a_wait_gone_closes_now_and_the_listeners_hear_each_change_once():
    clock = Clock(T0)
    waits, source, history = waits_of(Facts(), clock)
    heard = []
    waits.on_change(lambda: heard.append(len(waits.open())))
    await waits.start()
    assert heard == []  # nothing open, as before

    source.set(building())
    await waits.refresh()
    await waits.refresh()  # nothing changed
    clock.now = T0 + 5 * MIN
    source.set(building(status="working"))
    await waits.refresh()

    assert heard == [1, 0]
    assert await history.open_waits() == []
    [span] = (await history.history(T0, T0 + MIN)).waits
    assert (span.opened, span.closed) == (T0, T0 + 5 * MIN)
    await waits.stop()


async def test_a_wait_of_another_kind_under_the_same_id_is_another_wait():
    clock = Clock(T0)
    waits, source, history = waits_of(building(), clock)
    await waits.start()

    clock.now = T0 + 3 * MIN
    source.set(building(status="idle", since=T0 + 3 * MIN))
    await waits.refresh()

    spans = (await history.history(T0, T0 + 10 * MIN)).waits
    assert [(s.kind, s.opened, s.closed) for s in spans] == [
        (WaitKind.BLOCKED, T0, T0 + 3 * MIN),
        (WaitKind.READY, T0 + 3 * MIN, None),
    ]
    await waits.stop()


async def test_a_wait_back_again_never_opens_before_it_last_closed():
    clock = Clock(T0)
    held = building(status="working", held="Held.")
    waits, source, history = waits_of(held, clock)
    await waits.start()

    clock.now = T0 + 2 * MIN
    source.set(building(status="working"))
    await waits.refresh()
    clock.now = T0 + 4 * MIN
    source.set(held)  # its since is the same as before
    await waits.refresh()

    spans = (await history.history(T0 - MIN, T0 + 10 * MIN)).waits
    assert [(s.opened, s.closed) for s in spans] == [
        (T0, T0 + 2 * MIN),
        (T0 + 4 * MIN, None),
    ]
    await waits.stop()


async def test_a_wait_changing_hands_is_handed_over_and_heard():
    clock = Clock(T0)
    whom = {"agent:session-1": On.YOU}
    waits, _, history = waits_of(
        building(), clock, on=lambda wait: Route(whom[wait.id])
    )
    heard = []
    waits.on_change(lambda: heard.append([w.on for w in waits.open()]))
    await waits.start()

    clock.now = T0 + 2 * MIN
    whom["agent:session-1"] = On.COORDINATOR
    await waits.refresh()

    [span] = await history.open_waits()
    assert span.hands == (
        Hand(On.YOU, T0, T0 + 2 * MIN),
        Hand(On.COORDINATOR, T0 + 2 * MIN),
    )
    assert heard == [[On.YOU], [On.COORDINATOR]]
    # The time it counts on whom it waits now begins with the hand-over, not at its `since`.
    assert waits.on_since().get("agent:session-1") == T0 + 2 * MIN

    clock.now = T0 + 5 * MIN
    whom["agent:session-1"] = On.YOU
    await waits.refresh()
    assert waits.on_since().get("agent:session-1") == T0 + 5 * MIN
    await waits.stop()


async def test_a_task_works_while_one_of_its_agents_works():
    clock = Clock(T0)
    waits, source, history = waits_of(building(status="working"), clock)
    await waits.start()
    assert [
        (s.task_id, s.project_id, s.workspace_id, s.start)
        for s in await history.working()
    ] == [(12, 10, "w1", T0)]

    clock.now = T0 + 7 * MIN
    source.set(building(status="idle"))
    await waits.refresh()

    assert await history.working() == []
    [span] = (await history.history(T0, T0 + MIN)).work
    assert (span.start, span.end) == (T0, T0 + 7 * MIN)
    await waits.stop()


async def test_the_projects_working_are_known_and_their_listeners_hear_each_change_once():
    """A quiet project's coordinator follows them."""
    clock = Clock(T0)
    waits, source, _ = waits_of(Facts(), clock)
    heard = []
    waits.on_work(lambda: heard.append(waits.working_projects()))
    waits.on_work(
        lambda: 1 / 0
    )  # a listener failing keeps none of the others from hearing
    await waits.start()
    assert (waits.working_projects(), heard) == (frozenset(), [])

    source.set(building(status="working"))
    await waits.refresh()
    await waits.refresh()
    source.set(building(status="blocked"))
    await waits.refresh()

    assert heard == [frozenset({10}), frozenset()]
    await waits.stop()


async def test_each_project_s_last_work_is_the_last_read_that_saw_it_working_or_stop():
    clock = Clock(T0)
    waits, source, _ = waits_of(Facts(), clock)
    await waits.start()
    assert waits.last_worked() == {}

    clock.now = T0 + MIN
    source.set(building(status="working"))
    await waits.refresh()
    clock.now = T0 + 2 * MIN
    source.set(building(status="blocked"))
    await waits.refresh()  # it stopped: it worked until now
    clock.now = T0 + 9 * MIN
    await waits.refresh()

    assert waits.last_worked() == {10: T0 + 2 * MIN}
    await waits.stop()


async def test_a_coordinator_s_session_working_makes_no_project_work():
    coordinator = AgentFact("session-8", "working", T0, 10, coordinator=True)
    waits, _, _ = waits_of(
        dataclasses.replace(building(status="idle"), agents=(coordinator,)), Clock(T0)
    )
    await waits.start()

    assert waits.working_projects() == frozenset()
    await waits.stop()


async def test_a_burst_of_changes_reads_the_facts_once_more_and_a_listener_reading_again_is_not_heard():
    waits, source, _ = waits_of(building())
    waits.on_change(waits.changed)  # as the board's signal does: it calls back
    await waits.start()
    reads = source.reads

    for _ in range(5):
        waits.changed()
    await waits.settled()

    assert source.reads == reads + 1
    await waits.stop()


async def test_while_changes_keep_coming_the_facts_are_read_a_part_of_the_time_only():
    waits, source, _ = waits_of(building())
    await waits.start()

    async def slow():
        source.reads += 1
        waits.changed()  # one more change during each read
        await asyncio.sleep(0.02)
        return building()

    source.facts = slow
    before = source.reads
    waits.changed()
    await asyncio.sleep(0.25)

    # A read of 20 ms, then a rest of 80 ms: at most 3 in 250 ms, where 12 would fit.
    assert 1 <= source.reads - before <= 3
    await asyncio.wait_for(waits.stop(), 1)  # the rest ends with the stop


async def test_the_facts_are_read_a_moment_after_a_change_and_at_once_for_who_waits_for_them():
    waits, source, _ = waits_of(building(), after=30)
    await waits.start()
    before = source.reads

    waits.changed()
    await asyncio.sleep(0.02)
    assert source.reads == before

    await asyncio.wait_for(waits.settled(), 1)
    assert source.reads == before + 1
    await waits.stop()


async def test_a_turn_between_two_reads_is_not_missed():
    """The read comes a moment after the change, and the turn may have ended by then: its report counts."""
    clock = Clock()
    waits, source, _ = waits_of(building("idle"), clock, after=30)
    await waits.start()
    reads, heard = source.reads, []
    waits.on_work(lambda: heard.append(waits.last_worked_people()))
    assert waits.last_worked_people() == {}

    clock.now = T0 + MIN
    waits.worked(10, "ana")
    waits.changed()

    assert waits.last_worked_people() == {(10, "ana"): T0 + MIN}
    assert waits.last_worked() == {10: T0 + MIN}
    assert heard == [{(10, "ana"): T0 + MIN}]  # so its quiet time starts again
    assert source.reads == reads
    clock.now = T0 + 2 * MIN
    waits.worked(10, None)  # a task with no owner: the project alone
    assert waits.last_worked()[10] == T0 + 2 * MIN
    assert waits.last_worked_people() == {(10, "ana"): T0 + MIN}
    await waits.stop()
    waits.worked(11, "ana")
    assert 11 not in waits.last_worked()


@pytest.mark.parametrize("while_reading", [False, True])
async def test_a_read_asked_for_soon_does_not_rest_long(while_reading):
    """Changes that keep coming make the reads rest: not when an agent may wait on a person."""
    waits, source, _ = waits_of(building(), after=0.05)
    await waits.start()
    began: list[float] = []
    loop = asyncio.get_running_loop()

    async def slow():
        began.append(loop.time())
        waits.changed(soon=while_reading and len(began) == 1)
        await asyncio.sleep(0.3)  # then a rest of 1.2 s
        return building()

    source.facts = slow
    waits.changed()
    await asyncio.sleep(0.5)
    assert len(began) == (2 if while_reading else 1)
    if not while_reading:
        asked = loop.time()
        waits.changed(soon=True)
        await asyncio.sleep(0.2)
        assert len(began) == 2
        assert 0.04 <= began[1] - asked < 0.15
    await waits.stop()


async def test_changes_before_the_start_read_nothing():
    waits, source, _ = waits_of(building())
    waits.changed()

    assert source.reads == 0


async def test_a_failing_read_is_logged_and_the_next_change_reads_again(caplog):
    waits, source, _ = waits_of(Facts())
    await waits.start()

    async def broken():
        raise RuntimeError("database locked")

    source.facts = broken
    waits.changed()
    await waits.settled()
    assert "could not record the waits" in caplog.text

    del source.facts
    source.set(building())
    waits.changed()
    await waits.settled()
    assert [w.id for w in waits.open()] == ["agent:session-1"]
    await waits.stop()


# A restart.


async def test_after_a_restart_a_wait_still_there_carries_on_and_one_gone_closes_when_the_api_went_down():
    history = InMemoryWaitHistory()
    clock = Clock(T0)
    both = dataclasses.replace(building(held="Held."))
    first, _, _ = waits_of(both, clock, history, settle=30)
    await first.start()
    clock.now = T0 + 10 * MIN
    await first.stop()  # the last sign of life

    clock.now = T0 + 60 * MIN
    second, source, _ = waits_of(
        building(status="idle", held="Held."), clock, history, settle=30
    )
    source.set(
        Facts((), building(held="Held.").tasks, building().sessions, {}, (WEB,))
    )  # the agent sessions haven't reported yet
    await second.start()

    # Within `settle`, the agent's wait isn't gone yet: its agent session service may not have reported.
    assert sorted(s.id for s in await history.open_waits()) == [
        "agent:session-1",
        "task:12:held",
    ]

    clock.now = T0 + 61 * MIN
    await second.refresh()
    spans = {s.id: s for s in (await history.history(T0, T0 + 2 * 60 * MIN)).waits}
    assert (spans["task:12:held"].opened, spans["task:12:held"].closed) == (
        T0,
        None,
    )  # carried on
    assert (
        spans["agent:session-1"].closed == T0 + 10 * MIN
    )  # gone while the API was down
    await second.stop()


async def test_after_a_restart_a_wait_seen_again_once_the_agent_sessions_report_carries_on():
    history = InMemoryWaitHistory()
    clock = Clock(T0)
    first, _, _ = waits_of(building(), clock, history, settle=30)
    await first.start()
    clock.now = T0 + 10 * MIN
    await first.stop()

    clock.now = T0 + 60 * MIN
    second, source, _ = waits_of(Facts(), clock, history, settle=30)
    await second.start()
    clock.now = T0 + 60 * MIN + timedelta(seconds=5)
    source.set(
        building(since=clock.now)
    )  # the agent sessions' `since` starts again with the API
    await second.refresh()
    clock.now = T0 + 70 * MIN
    await second.refresh()

    [span] = (await history.history(T0, T0 + 2 * 60 * MIN)).waits
    assert (span.opened, span.closed) == (T0, None)
    # The hour the API was down counts for nothing.
    [row] = (await second.report(date(2026, 11, 11), date(2026, 11, 11), "UTC")).days
    assert row.waiting_on_you == 20 * 60
    await second.stop()


async def test_after_a_restart_a_task_no_longer_working_stops_when_the_api_went_down():
    history = InMemoryWaitHistory()
    clock = Clock(T0)
    first, _, _ = waits_of(building(status="working"), clock, history, settle=0)
    await first.start()
    clock.now = T0 + 10 * MIN
    await first.stop()

    clock.now = T0 + 60 * MIN
    second, _, _ = waits_of(building(status="idle"), clock, history, settle=0)
    await second.start()

    [span] = (await history.history(T0, T0 + 2 * 60 * MIN)).work
    assert (span.start, span.end) == (T0, T0 + 10 * MIN)
    await second.stop()


async def test_the_settle_time_ends_with_a_read_of_its_own():
    history = InMemoryWaitHistory()
    clock = Clock(T0)
    first, _, _ = waits_of(building(), clock, history)
    await first.start()
    await first.stop()

    second, _, _ = waits_of(Facts(), Clock(T0 + MIN), history, settle=0.01)
    await second.start()
    second._clock.now = T0 + 2 * MIN
    await asyncio.sleep(0.05)
    await second.settled()

    assert await history.open_waits() == []
    await second.stop()


async def test_a_heartbeat_marks_the_api_alive():
    history = InMemoryWaitHistory()
    clock = Clock(T0)
    waits, _, _ = waits_of(Facts(), clock, history, alive_every=0.01)
    await waits.start()
    clock.now = T0 + 5 * MIN
    await asyncio.sleep(0.05)

    assert (await history.history(T0, T0)).uptimes[0].alive == T0 + 5 * MIN
    await waits.stop()


# The KPI.


async def test_stats_count_the_projects_you_see_in_your_timezone():
    clock = Clock(T0)
    waits, source, _ = waits_of(building(), clock)
    await waits.start()
    clock.now = T0 + 30 * MIN
    source.set(building(status="working"))
    await waits.refresh()
    clock.now = T0 + 90 * MIN

    report = await waits.report(date(2026, 11, 11), date(2026, 11, 11), "Europe/Paris")
    [row] = report.days
    assert (row.day, row.project.name, row.waiting_on_you, row.working, row.waits) == (
        date(2026, 11, 11),
        "web",
        30 * 60,
        60 * 60,
        1,
    )
    [(place, totals)] = report.projects
    assert (place.name, totals.waiting_on_you, totals.working, totals.waits) == (
        "web",
        30 * 60,
        60 * 60,
        1,
    )
    assert report.total == totals
    assert (
        await waits.report(date(2026, 11, 12), date(2026, 11, 13), "Europe/Paris")
        == StatsReport()
    )  # still to come
    await waits.stop()


async def test_stats_refuse_an_unknown_timezone_and_a_range_out_of_order():
    waits, _, _ = waits_of()

    with pytest.raises(InvalidStatsRange, match="timezone"):
        await waits.report(date(2026, 11, 11), date(2026, 11, 11), "Mars/Olympus")
    with pytest.raises(InvalidStatsRange):
        await waits.report(date(2026, 11, 11), date(2026, 11, 10), "UTC")


# A wait that moves, failures, and the stop.


def on_no_task(status: str = "blocked") -> Facts:
    """The agent session `session-1`, started for web, on no task; task 12 in its build with no agent."""
    task = TaskFact(12, 10, "in_progress", T0 - 10 * MIN, STANDARD)
    return Facts((AgentFact("session-1", status, T0, 10),), (task,), {}, {}, (WEB,))


def linked(facts: Facts) -> Facts:
    """The same, with the agent linked to task 12."""
    return dataclasses.replace(
        facts, tasks=(dataclasses.replace(facts.tasks[0], agents=("session-1",)),)
    )


async def test_a_wait_that_moves_to_a_task_closes_and_opens_again_on_it():
    clock = Clock(T0)
    waits, source, history = waits_of(on_no_task(), clock)
    await waits.start()

    clock.now = T0 + 10 * MIN
    source.set(linked(on_no_task()))  # still blocked: same id, same kind, another task
    await waits.refresh()

    spans = (await history.history(T0, T0 + HOUR)).waits
    assert [(s.task_id, s.project_id, s.opened, s.closed) for s in spans] == [
        (None, 10, T0, T0 + 10 * MIN),
        (12, 10, T0 + 10 * MIN, None),
    ]
    # Its `since` is still the agent's, but it counts on the task from the move.
    [wait] = waits.open()
    assert (wait.since, waits.on_since().get(wait.id)) == (T0, T0 + 10 * MIN)
    clock.now = T0 + 30 * MIN
    [row] = (await waits.report(date(2026, 11, 11), date(2026, 11, 11), "UTC")).days
    assert (row.waiting_on_you, row.waits) == (30 * 60, 2)
    assert [w.task_id for w in row.longest] == [12, None]
    await waits.stop()


async def test_a_failing_first_read_still_lets_the_api_start_and_the_next_change_reads_again(
    caplog,
):
    waits, source, _ = waits_of(building())

    async def broken():
        raise RuntimeError("database is locked")

    source.facts = broken
    await waits.start()  # does not raise
    assert "could not record the waits" in caplog.text and waits.open() == []

    del source.facts
    waits.changed()
    await waits.settled()
    assert [w.id for w in waits.open()] == ["agent:session-1"]
    await waits.stop()


async def test_a_history_that_cant_record_the_start_still_lets_the_api_start(caplog):
    class Broken(InMemoryWaitHistory):
        async def begin(self, at):
            raise RuntimeError("disk I/O error")

    waits, _, history = waits_of(building(), history=Broken())
    await waits.start()

    assert "could not record the API's start" in caplog.text
    assert [s.id for s in await history.open_waits()] == ["agent:session-1"]
    await waits.stop()


async def test_once_stopped_changes_read_nothing():
    clock = Clock(T0)
    waits, source, history = waits_of(building(), clock)
    await waits.start()
    clock.now = T0 + 5 * MIN
    await waits.stop()
    reads = source.reads

    source.set(Facts())
    waits.changed()
    await waits.settled()

    assert source.reads == reads
    assert [s.id for s in await history.open_waits()] == [
        "agent:session-1"
    ]  # for the next run to reconcile
    assert (await history.history(T0, T0 + HOUR)).uptimes[-1].alive == T0 + 5 * MIN


class Recording(InMemoryWaitHistory):
    """Counts its reads of what is open, and fails its next write when told."""

    def __init__(self) -> None:
        super().__init__()
        self.reads = 0
        self.fail_next = False

    async def open_waits(self):
        self.reads += 1
        return await super().open_waits()

    async def open(self, wait, at):
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("database is locked")
        await super().open(wait, at)


async def test_after_the_start_what_is_open_is_read_from_memory():
    history = Recording()
    clock = Clock(T0)
    waits, source, _ = waits_of(Facts(), clock, history)
    await waits.start()
    for n in range(3):
        clock.now = T0 + n * MIN
        source.set(building() if n % 2 else Facts())
        await waits.refresh()

    assert history.reads == 1
    await waits.stop()


async def test_a_failed_write_reads_the_history_again_and_records_what_it_missed(
    caplog,
):
    history = Recording()
    clock = Clock(T0)
    waits, source, _ = waits_of(Facts(), clock, history)
    await waits.start()

    history.fail_next = True
    source.set(building())
    waits.changed()
    await waits.settled()
    assert (
        "could not record the waits" in caplog.text and await history.open_waits() == []
    )

    clock.now = T0 + MIN
    waits.changed()
    await waits.settled()
    assert [s.id for s in await history.open_waits()] == ["agent:session-1"]
    await waits.stop()


async def test_a_coordinators_own_wait_is_marked_and_its_work_is_no_tasks():
    facts = building(status="blocked")
    coordinator = AgentFact("session-8", "working", T0, 10, coordinator=True)
    waits, _, history = waits_of(
        dataclasses.replace(facts, agents=(*facts.agents, coordinator))
    )
    await waits.start()

    assert [(w.id, w.coordinator) for w in waits.open()] == [("agent:session-1", False)]
    assert await history.working() == []
    await waits.stop()


# Time alone.


def behind_background(since: datetime) -> Facts:
    """`building`, its agent idle since `since` with a shell still running in the background."""
    facts = building(status="idle", since=since)
    return dataclasses.replace(
        facts,
        agents=tuple(
            dataclasses.replace(a, background="1 shell") for a in facts.agents
        ),
    )


async def test_an_agent_behind_background_work_works_then_waits_on_you_once_its_patience_runs_out_with_no_other_change():
    clock = Clock(T0)
    flip = T0 + timedelta(seconds=0.05)
    waits, _, history = waits_of(behind_background(flip - BACKGROUND_PATIENCE), clock)
    heard = []
    waits.on_change(lambda: heard.append(waits.open()))
    await waits.start()

    assert waits.open() == [] and [
        span.task_id for span in await history.working()
    ] == [12]

    clock.now = T0 + 2 * timedelta(seconds=0.05)
    await asyncio.sleep(0.2)
    await waits.settled()

    [wait] = waits.open()
    assert (wait.kind, wait.since) == (WaitKind.BACKGROUND, flip - BACKGROUND_PATIENCE)
    [span] = await history.open_waits()
    # It waits from when its patience ran out: the 30 minutes before, it worked.
    assert span.opened == flip
    assert waits.on_since().get(wait.id) == flip
    assert await history.working() == [] and len(heard) == 1
    await waits.stop()


async def test_the_timer_goes_with_the_background_work_and_with_the_stop():
    before = asyncio.all_tasks()  # the test runner's own
    clock = Clock(T0)
    waits, source, _ = waits_of(
        behind_background(T0 + timedelta(seconds=0.05) - BACKGROUND_PATIENCE), clock
    )
    await waits.start()
    source.set(building(status="working"))
    waits.changed()
    await waits.settled()
    reads = source.reads

    await asyncio.sleep(0.15)
    assert source.reads == reads  # no read when its patience would have run out

    source.set(behind_background(T0 + timedelta(seconds=0.05) - BACKGROUND_PATIENCE))
    waits.changed()
    await waits.settled()
    await waits.stop()
    await asyncio.sleep(0)
    assert [
        task
        for task in asyncio.all_tasks() - before
        if task is not asyncio.current_task() and not task.done()
    ] == []


async def test_a_wait_counts_from_its_since_and_nothing_is_counted_for_a_wait_not_open():
    clock = Clock(T0 + 5 * MIN)
    waits, _, _ = waits_of(building(), clock)
    await waits.start()

    [wait] = waits.open()
    assert waits.on_since().get(wait.id) == max(
        wait.since, T0 + 5 * MIN
    )  # never before the run started
    assert waits.on_since().get("task:99:held") is None
    await waits.stop()


async def test_routing_reads_each_wait_s_start_from_its_span_not_from_since():
    """A status flip moves `since`; the wait is the same span."""
    clock = Clock(T0)
    seen = []
    waits, source, _ = waits_of(
        building(), clock, on=lambda wait: seen.append(wait.began) or Route()
    )
    await waits.start()
    clock.now = T0 + 5 * MIN
    source.set(building(status="blocked", since=T0 + 5 * MIN))
    await waits.refresh()

    assert seen == [T0, T0]
    [wait] = waits.open()
    assert (wait.since, wait.opened) == (T0 + 5 * MIN, T0)
    await waits.stop()


async def test_a_wait_that_moves_is_routed_as_opening_now():
    clock = Clock(T0)
    seen = []
    alone = Facts((AgentFact("session-1", "blocked", T0, 10),), (), {}, {}, (WEB,))
    waits, source, _ = waits_of(
        alone, clock, on=lambda wait: seen.append((wait.task_id, wait.began)) or Route()
    )
    await waits.start()
    clock.now = T0 + 5 * MIN
    source.set(building())  # linked to task 12: another span, opened now
    await waits.refresh()

    assert seen == [(None, T0), (12, T0 + 5 * MIN)]
    await waits.stop()

"""The schedules' tick on the work host: what the kernel job and the loop without NATS call. One task per due time, none
while the last one is open, only in the process that holds the work lease, and on the host's own event loop."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest

from naas_abi_core.services.work.host.composition import WorkspaceWork
from naas_abi_core.services.work.host.history import InMemoryHistory
from naas_abi_core.services.work.host.host import (
    TICK_AFTER_JOB_SECONDS,
    TICK_SECONDS,
    WorkHost,
    failed_retry,
    next_tick_in,
)
from naas_abi_core.services.work.schedules.adapters.secondary.board_task_maker import (
    BoardTaskMaker,
)
from naas_abi_core.services.work.schedules.adapters.secondary.document_schedule_jobs import (
    DocumentScheduleJobs,
)
from naas_abi_core.services.work.schedules.domain.models import ScheduleJob
from naas_abi_core.services.work.WorkPorts import (
    NewProject,
    NewSchedule,
    ScheduleChanges,
    WorkUnavailable,
)
from naas_abi_core.services.work.WorkService import WorkService

# Leases of 1 and 3 s, and the time its ticks take.
pytestmark = pytest.mark.alone

WS = "ws-1"
# A schedule made at T0 runs hourly: its first due time is 09:00.
T0 = datetime(2027, 3, 1, 8, 0, 30, tzinfo=UTC)
NINE = datetime(2027, 3, 1, 9, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now

    def at(self, moment: datetime) -> None:
        self.now = moment


def wait_for(condition, seconds: float = 20.0) -> None:
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.02)


def served(host: WorkHost) -> bool:
    """It serves, and its first sweep ended (the next one is 5 minutes later). The sweep keeps a body that no card
    names while it is younger than a minute, by the store's own times: this fake clock is months ahead of them, so a
    sweep during a task's create would delete the new body, and the board would not show the task."""
    return host.serving and host.sweeps > 0


def serve(
    work_store,
    object_storage,
    clock: Clock,
    tick_seconds: float | None = None,
    lease_seconds: float = 1.0,
) -> tuple[WorkService, WorkHost]:
    host = WorkHost(
        work_store,
        object_storage,
        lease_seconds=lease_seconds,
        clock=clock,
        tick_seconds=tick_seconds,
    )
    return WorkService(host, InMemoryHistory()), host


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def world(work_store, object_storage, clock) -> Iterator[tuple[WorkService, WorkHost]]:
    service, host = serve(work_store, object_storage, clock)
    host.start()
    wait_for(lambda: served(host))
    try:
        yield service, host
    finally:
        host.stop()


def made(service: WorkService, title: str = "Report") -> list[int]:
    """The tasks of the workspace a schedule made, archived ones too, by id."""
    tasks = (*service.board(WS).tasks, *service.board(WS, archived=True).tasks)
    return sorted(t.id for t in tasks if t.title.startswith(title))


def close(service: WorkService, task_id: int) -> None:
    """The task in its workflow's final column (Done, on Standard): closed."""
    service.move_task(task_id, "done")


def hourly(service: WorkService, project_id: int) -> int:
    return service.create_schedule(
        project_id, NewSchedule("Report", "0 * * * *", "UTC")
    ).id


def redue(host: WorkHost, schedule_id: int) -> None:
    """The entry of the schedule due again now, as a register does: a repeat of a due time it fired already."""
    host.run(
        lambda: DocumentScheduleJobs(host._store, WS).register(
            ScheduleJob(schedule_id, "0 * * * *", "UTC")
        )
    )


def test_a_due_schedule_makes_one_task_per_due_time_and_skips_while_it_is_open(
    world, clock
):
    service, host = world
    project = service.create_project(WS, NewProject("web"))
    schedule = hourly(service, project.id)

    host.run_tick()  # a new entry is checked at once: nothing is due before 09:00
    assert made(service) == []
    assert host.run_tick().fired == 0  # its next check is 09:00

    clock.at(NINE + timedelta(seconds=5))
    assert host.run_tick().fired == 1
    [task] = made(service)
    first = service.get_schedule(schedule)
    assert first.last_run is not None and first.last_run.outcome == f"created #{task}"
    assert first.next_run == NINE + timedelta(hours=1)

    # The same due time again: a second tick, and a repeat of the job's fire.
    assert host.run_tick().fired == 0
    redue(host, schedule)
    assert host.run_tick().fired == 1
    assert made(service) == [task]

    # The next due time, while its task is open: skipped.
    clock.at(NINE + timedelta(hours=1, seconds=5))
    host.run_tick()
    skipped = service.get_schedule(schedule)
    assert skipped.last_run is not None
    assert skipped.last_run.outcome == f"skipped: #{task} still open"
    assert made(service) == [task]

    # Closed (in its final column): the next due time makes a new task.
    close(service, task)
    clock.at(NINE + timedelta(hours=2, seconds=5))
    host.run_tick()
    [_, second] = made(service)
    assert second > task
    assert service.get_schedule(schedule).last_run.outcome == f"created #{second}"


def test_a_paused_or_deleted_schedule_leaves_the_due_index(world, clock):
    service, host = world
    project = service.create_project(WS, NewProject("web"))
    paused = hourly(service, project.id)
    deleted = hourly(service, project.id)
    jobs = DocumentScheduleJobs(host._store, WS)
    service.pause_schedule(paused)
    service.delete_schedule(deleted)

    assert host.run(jobs.jobs) == []

    service.resume_schedule(paused)
    assert [job.schedule_id for job in host.run(jobs.jobs)] == [paused]


def test_an_entry_whose_schedule_went_meanwhile_is_removed_by_the_tick(world, clock):
    service, host = world
    project = service.create_project(WS, NewProject("web"))
    schedule = hourly(service, project.id)
    service.delete_schedule(schedule)
    redue(host, schedule)  # an entry a stop left behind

    clock.at(NINE + timedelta(seconds=5))
    assert host.run_tick().removed == 1
    assert host.run(DocumentScheduleJobs(host._store, WS).jobs) == []


def test_a_fire_that_raises_is_tried_again_later_and_the_others_still_fire(
    world, clock, monkeypatch
):
    """A fire that raises keeps its due time, and its entry's next check moves back (1 minute, then 2, doubled at each
    failure in a row): entries that fail each time never take the places of the others in a tick."""
    service, host = world
    project = service.create_project(WS, NewProject("web"))
    broken = hourly(service, project.id)
    fine = service.create_schedule(
        project.id, NewSchedule("Digest", "0 * * * *", "UTC")
    ).id
    real = BoardTaskMaker.create
    calls: list[int] = []

    async def create(self, template, title, schedule_id, *args, **kwargs):
        calls.append(schedule_id)
        if schedule_id == broken:
            raise ConnectionError("the board did not answer")
        return await real(self, template, title, schedule_id, *args, **kwargs)

    def due(at: datetime) -> list[tuple[int, datetime, int]]:
        found = host.run(lambda: DocumentScheduleJobs(host._store, WS).due(at))
        return [(e.schedule_id, e.next_check, e.failures) for e in found]

    monkeypatch.setattr(BoardTaskMaker, "create", create)
    clock.at(NINE + timedelta(seconds=5))
    # One place in the tick: the broken schedule, due first (made first), takes it and fails.
    first = host.run(lambda: host.tick(limit=1))
    assert (first.fired, first.failed) == (0, 1)
    assert due(clock.now) == [(fine, T0, 0)]
    # The next tick's place goes to the other one.
    second = host.run(lambda: host.tick(limit=1))
    assert (second.fired, second.failed) == (1, 0)
    assert made(service, "Digest") != []
    assert made(service, "Report") == []
    retry = NINE + timedelta(minutes=1)  # the next minute's tick, not the one after it
    assert due(retry) == [(broken, retry, 1)]

    clock.at(retry)
    assert host.run_tick().failed == 1
    again = retry + timedelta(minutes=2)  # doubled
    assert due(again - timedelta(seconds=1)) == []
    assert due(again) == [(broken, again, 2)]

    # The board answers again: the due time it kept makes its task, and the count starts again.
    monkeypatch.setattr(BoardTaskMaker, "create", real)
    clock.at(again)
    assert host.run_tick().fired == 1
    assert len(made(service, "Report")) == 1
    assert fine in calls
    assert due(datetime(2027, 3, 1, 10, 0, tzinfo=UTC)) == [
        (broken, datetime(2027, 3, 1, 10, 0, tzinfo=UTC), 0),
        (fine, datetime(2027, 3, 1, 10, 0, tzinfo=UTC), 0),
    ]


def test_the_retry_of_a_failed_fire_doubles_up_to_an_hour():
    assert [failed_retry(n) for n in range(8)] == [
        timedelta(minutes=m) for m in (1, 2, 4, 8, 16, 32, 60, 60)
    ]
    assert failed_retry(10_000) == timedelta(hours=1)


def test_the_tick_from_another_event_loop_thread_fires_on_the_host_s_loop(world, clock):
    """The job host runs the handler in a thread of its own loop: the fire runs on the host's loop, whose locks the
    schedules' domain objects hold, and gives no RuntimeError."""
    service, host = world
    project = service.create_project(WS, NewProject("web"))
    schedule = hourly(service, project.id)
    service.run_schedule(schedule)  # the schedule's locks are made on the host's loop
    close(service, made(service)[0])
    host.run_tick()  # its entry, due at once, now waits for 09:00
    clock.at(NINE + timedelta(seconds=5))
    results: list[object] = []

    def other_loop() -> None:
        async def job() -> None:
            results.append(service.tick_schedules(NINE))
            results.append(await asyncio.to_thread(service.tick_schedules, NINE))

        asyncio.run(job())

    thread = threading.Thread(target=other_loop)
    thread.start()
    thread.join(30)

    first, again = results
    assert getattr(first, "fired", None) == 1
    assert getattr(again, "fired", None) == 0
    assert len(made(service)) == 2


def test_a_fire_during_a_move_to_another_project_makes_one_task(
    world, clock, monkeypatch
):
    """The run lock holds a fire while the board makes its task: a fire of the same due time after the move, in the
    new project, finds that task. With the work lease, two fires of one schedule never run at the same time."""
    service, host = world
    web = service.create_project(WS, NewProject("web"))
    api = service.create_project(WS, NewProject("api"))
    schedule = hourly(service, web.id)
    real = BoardTaskMaker.create
    creating, go_on = threading.Event(), threading.Event()

    async def slow(self, *args, **kwargs):
        creating.set()
        await asyncio.to_thread(go_on.wait, 20)
        return await real(self, *args, **kwargs)

    monkeypatch.setattr(BoardTaskMaker, "create", slow)
    clock.at(NINE + timedelta(seconds=5))
    first = threading.Thread(target=host.run_tick)
    first.start()
    assert creating.wait(20)

    moved = service.update_schedule(schedule, ScheduleChanges(project_id=api.id))
    assert moved.project_id == api.id
    # The same due time fired again, in the new project, while the first fire makes its task.
    again = threading.Thread(
        target=lambda: host.run(
            lambda: _fire(host, schedule, NINE + timedelta(seconds=5))
        )
    )
    again.start()
    time.sleep(0.2)
    go_on.set()
    first.join(30)
    again.join(30)

    assert len(made(service)) == 1


async def _fire(host: WorkHost, schedule_id: int, at: datetime):
    work = await host.workspace(WS)
    return await work.schedules.fire(schedule_id, at=at)


def test_without_the_work_lease_a_process_fires_nothing_and_after_a_handover_the_new_holder_does(
    work_store, object_storage, clock
):
    # A lease of 3 s: a busy machine must not take it from the holder before the handover.
    first, first_host = serve(work_store, object_storage, clock, lease_seconds=3.0)
    second, second_host = serve(work_store, object_storage, clock, lease_seconds=3.0)
    first_host.start()
    wait_for(lambda: served(first_host))
    second_host.start()
    try:
        project = first.create_project(WS, NewProject("web"))
        schedule = hourly(first, project.id)
        clock.at(NINE + timedelta(seconds=5))

        assert not second_host.serving
        assert second.tick_schedules() is None
        with pytest.raises(WorkUnavailable):
            second_host.run_tick()
        assert made(first) == []

        first_host.stop()  # a deploy's handover: the lease is released
        assert first.tick_schedules() is None
        wait_for(lambda: served(second_host))
        ticked = second.tick_schedules()
        assert ticked is not None and ticked.fired == 1
        assert second.tick_schedules().fired == 0
        last = second.get_schedule(schedule).last_run
        assert len(made(second)) == 1, last
    finally:
        first_host.stop()
        second_host.stop()


def test_without_nats_the_lease_holder_s_loop_ticks_each_due_time(
    work_store, object_storage, clock
):
    service, host = serve(work_store, object_storage, clock, tick_seconds=0.2)
    host.start()
    try:
        wait_for(lambda: served(host))
        project = service.create_project(WS, NewProject("web"))
        schedule = hourly(service, project.id)

        clock.at(NINE + timedelta(seconds=5))
        wait_for(lambda: len(made(service)) == 1)
        [task] = made(service)

        clock.at(NINE + timedelta(hours=1, seconds=5))
        wait_for(
            lambda: (
                service.get_schedule(schedule).last_run.outcome
                == f"skipped: #{task} still open"
            )
        )
        close(service, task)
        clock.at(NINE + timedelta(hours=2, seconds=5))
        wait_for(lambda: len(made(service)) == 2)
        time.sleep(0.6)  # more ticks of the same due time make nothing
        assert len(made(service)) == 2
    finally:
        host.stop()


def test_at_the_lease_start_the_due_index_is_put_right(
    work_store, object_storage, clock
):
    """A stop between a schedule's save and its entry left the index wrong: the next holder syncs it after its
    adoption."""
    service, host = serve(work_store, object_storage, clock)
    host.start()
    wait_for(lambda: served(host))
    project = service.create_project(WS, NewProject("web"))
    schedule = hourly(service, project.id)
    jobs = DocumentScheduleJobs(host._store, WS)
    host.run(lambda: jobs.remove(schedule))
    host.run(lambda: jobs.register(ScheduleJob(404, "@daily", "UTC")))
    host.stop()

    _, again_host = serve(work_store, object_storage, clock)
    again_host.start()
    try:
        wait_for(lambda: served(again_host))
        # Put right once it serves, in its adoption's task.
        wait_for(
            lambda: [job.schedule_id for job in again_host.run(jobs.jobs)] == [schedule]
        )
    finally:
        again_host.stop()


def test_the_lease_start_sync_keeps_other_workspaces_entries_and_puts_right_a_workspace_composed_late(
    work_store, object_storage, clock, monkeypatch
):
    """The platform's sync reads the index once: an entry is removed only when its schedule is gone everywhere. A
    workspace whose adoption failed is put right when a call composes it."""
    service, host = serve(work_store, object_storage, clock)
    host.start()
    wait_for(lambda: served(host))
    ours = hourly(service, service.create_project(WS, NewProject("web")).id)
    theirs = hourly(service, service.create_project("ws-2", NewProject("api")).id)
    host.run(lambda: DocumentScheduleJobs(host._store, "ws-2").remove(theirs))
    host.stop()

    failed: list[str] = []
    adopt = WorkspaceWork.adopt

    async def adopt_once(self: WorkspaceWork) -> None:
        if self.workspace == "ws-2" and not failed:
            failed.append(self.workspace)
            raise ConnectionError("the store did not answer")
        await adopt(self)

    monkeypatch.setattr(WorkspaceWork, "adopt", adopt_once)
    again, again_host = serve(work_store, object_storage, clock)
    again_host.start()
    jobs = DocumentScheduleJobs(again_host._store, WS)
    try:
        wait_for(lambda: served(again_host))
        again_host.run_settled()
        wait_for(lambda: again_host.run(jobs.jobs) != [])
        time.sleep(0.2)
        # ws-2 was not adopted: its schedule has no entry yet, and ours is kept.
        assert failed == ["ws-2"]
        assert [j.schedule_id for j in again_host.run(jobs.jobs)] == [ours]
        again.list_schedules("ws-2")  # composes ws-2: its sync follows
        again_host.run_settled()
        assert [j.schedule_id for j in again_host.run(jobs.jobs)] == sorted(
            [ours, theirs]
        )
    finally:
        again_host.stop()


class _Owners:
    """`OwnerAccess` of a test: an owner works on every project but those in `lost`. While `broken`, a check of a
    project in `lost` waits for `gate` (10 s at most), then raises."""

    def __init__(self) -> None:
        self.lost: set[int] = set()
        self.broken = False
        self.gate = threading.Event()

    async def works_on(self, principal_id: str, project_id: int) -> bool:
        if project_id not in self.lost:
            return True
        if self.broken:
            await asyncio.to_thread(self.gate.wait, 10)
            raise ConnectionError("IAM did not answer")
        return False


def test_a_check_of_the_owners_that_fails_never_holds_the_fires_back_nor_runs_at_each_tick(
    work_store, object_storage, clock
):
    owners, revision = _Owners(), [1]
    host = WorkHost(
        work_store,
        object_storage,
        lease_seconds=1.0,
        clock=clock,
        tick_seconds=None,
        owners=owners,
        revision=lambda: revision[0],
    )
    service = WorkService(host, InMemoryHistory())
    host.start()
    wait_for(lambda: served(host))
    try:
        lost = service.create_project(WS, NewProject("lost"))
        web = service.create_project(WS, NewProject("web"))
        paused = hourly(service, lost.id)
        service.hand_over_schedule(paused, "user-1")
        digest = service.create_schedule(
            web.id, NewSchedule("Digest", "0 * * * *", "UTC")
        ).id
        owners.lost.add(lost.id)
        host.run_tick()
        host.run_settled()
        clock.at(NINE + timedelta(seconds=5))
        host.run_tick()  # its owner lost the project: paused
        host.run_settled()
        assert service.get_schedule(paused).paused_reason is not None
        scans = host.owner_scans

        # IAM changed, and the check of that owner hangs, then raises: the due schedule fires all the same.
        owners.broken = True
        revision[0] += 1
        close(service, made(service, "Digest")[0])
        clock.at(NINE + timedelta(hours=1, seconds=5))
        began = time.monotonic()
        ticked = host.run_tick()
        assert time.monotonic() - began < 8.0
        assert ticked.fired == 1 and ticked.owners_checking
        assert len(made(service, "Digest")) == 2
        owners.gate.set()
        host.run_settled()
        assert host.owner_scans == scans + 1

        # The same revision: the failed check is tried again on the clock, not at each tick.
        close(service, made(service, "Digest")[1])
        clock.at(NINE + timedelta(hours=2, seconds=5))
        ticked = host.run_tick()
        assert ticked.fired == 1 and not ticked.owners_checking
        assert host.owner_scans == scans + 1
        assert len(made(service, "Digest")) == 3
        assert service.get_schedule(digest).last_run is not None
    finally:
        owners.gate.set()
        host.stop()


def test_the_loop_ticks_at_each_minute_on_the_wall_clock_and_after_the_job_with_it():
    """At the minute's start (`after` 0), or `after` seconds later; never at once again."""
    assert next_tick_in(120.0, 60.0, 0.0) == 60.0
    assert next_tick_in(125.0, 60.0, 0.0) == 55.0
    assert next_tick_in(125.0, 60.0, 15.0) == 10.0
    assert next_tick_in(135.0, 60.0, 15.0) == 60.0
    assert next_tick_in(170.0, 60.0, 15.0) == 25.0


def test_the_loop_ticks_each_minute_with_the_kernel_job_too_after_it():
    """With the job, its trigger may reach an engine without the work lease: the holder's loop still ticks."""
    for job_ticks, after in ((False, 0.0), (True, TICK_AFTER_JOB_SECONDS)):
        host = Mock(spec=WorkHost)
        WorkService(host, InMemoryHistory()).start(job_ticks=job_ticks)
        host.tick_in_loop.assert_called_once_with(TICK_SECONDS, after)
        host.start.assert_called_once_with()
    assert 0 < TICK_AFTER_JOB_SECONDS < TICK_SECONDS / 2

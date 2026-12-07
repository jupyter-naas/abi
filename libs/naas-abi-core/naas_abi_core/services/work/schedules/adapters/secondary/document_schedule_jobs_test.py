from datetime import UTC, datetime, timedelta

import pytest

from naas_abi_core.services.work.schedules.adapters.contracts.schedule_jobs_contract import (
    ScheduleJobsContract,
)
from naas_abi_core.services.work.schedules.adapters.secondary.document_schedule_jobs import (
    DocumentScheduleJobs,
)
from naas_abi_core.services.work.schedules.domain.models import ScheduleJob

pytestmark = pytest.mark.anyio

T0 = datetime(2027, 3, 1, 8, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


class TestDocumentScheduleJobs(ScheduleJobsContract):
    @pytest.fixture
    def jobs(self, work_store):
        return DocumentScheduleJobs(work_store, "ws-1")


async def test_a_registered_job_is_due_now_and_names_its_workspace(work_store):
    clock = Clock()
    jobs = DocumentScheduleJobs(work_store, "ws-1", clock)
    await jobs.register(ScheduleJob(7, "0 8 * * 1", "Europe/Paris"))

    assert await jobs.due(T0 - timedelta(seconds=1)) == []
    [entry] = await jobs.due(T0)
    assert (entry.schedule_id, entry.workspace, entry.cron, entry.timezone) == (
        7,
        "ws-1",
        "0 8 * * 1",
        "Europe/Paris",
    )
    assert entry.next_check == T0


async def test_the_due_entries_come_oldest_first_and_at_most_the_limit(work_store):
    clock = Clock()
    first = DocumentScheduleJobs(work_store, "ws-1", clock)
    other = DocumentScheduleJobs(work_store, "ws-2", clock)
    for minutes, schedule_id in ((3, 1), (1, 2), (2, 3), (9, 4)):
        clock.now = T0 + timedelta(minutes=minutes)
        await (first if schedule_id % 2 else other).register(
            ScheduleJob(schedule_id, "@hourly", "UTC")
        )

    due = await first.due(T0 + timedelta(minutes=5))
    assert [(e.schedule_id, e.workspace) for e in due] == [
        (2, "ws-2"),
        (3, "ws-1"),
        (1, "ws-1"),
    ]
    assert [e.schedule_id for e in await first.due(T0 + timedelta(hours=1), 2)] == [
        2,
        3,
    ]


async def test_a_checked_entry_waits_for_its_next_check(work_store):
    jobs = DocumentScheduleJobs(work_store, "ws-1", Clock())
    await jobs.register(ScheduleJob(7, "@hourly", "UTC"))
    [entry] = await jobs.due(T0)

    assert await jobs.checked(entry, T0 + timedelta(hours=1))

    assert await jobs.due(T0 + timedelta(minutes=59)) == []
    [again] = await jobs.due(T0 + timedelta(hours=1))
    assert again.next_check == T0 + timedelta(hours=1)
    assert await jobs.jobs() == [ScheduleJob(7, "@hourly", "UTC")]


async def test_a_register_during_a_tick_keeps_its_entry_due_now(work_store):
    """The tick read the entry, then an edit registered the schedule again: the tick's write of the next check is
    refused, and the entry stays due at the edit's time, with the edit's times."""
    clock = Clock()
    jobs = DocumentScheduleJobs(work_store, "ws-1", clock)
    await jobs.register(ScheduleJob(7, "@hourly", "UTC"))
    [read] = await jobs.due(T0)
    clock.now = T0 + timedelta(seconds=20)
    await jobs.register(ScheduleJob(7, "*/5 * * * *", "UTC"))

    assert not await jobs.checked(read, T0 + timedelta(hours=1))
    assert not await jobs.drop(read)

    [entry] = await jobs.due(T0 + timedelta(seconds=20))
    assert (entry.cron, entry.next_check) == ("*/5 * * * *", clock.now)


async def test_an_entry_removed_during_a_tick_stays_removed(work_store):
    jobs = DocumentScheduleJobs(work_store, "ws-1", Clock())
    await jobs.register(ScheduleJob(7, "@hourly", "UTC"))
    [read] = await jobs.due(T0)
    await jobs.remove(7)

    assert not await jobs.checked(read, T0 + timedelta(hours=1))
    assert await jobs.jobs() == []


async def test_a_dropped_entry_goes(work_store):
    jobs = DocumentScheduleJobs(work_store, "ws-1", Clock())
    await jobs.register(ScheduleJob(7, "@hourly", "UTC"))
    [read] = await jobs.due(T0)

    assert await jobs.drop(read)
    assert await jobs.jobs() == []


async def test_a_failed_fire_moves_the_next_check_and_counts_until_a_check_or_a_register(
    work_store,
):
    clock = Clock()
    jobs = DocumentScheduleJobs(work_store, "ws-1", clock)
    await jobs.register(ScheduleJob(7, "@hourly", "UTC"))
    [read] = await jobs.due(T0)
    assert read.failures == 0

    assert await jobs.failed(read, T0 + timedelta(minutes=1))
    assert await jobs.due(T0) == []
    [once] = await jobs.due(T0 + timedelta(minutes=1))
    assert (once.next_check, once.failures) == (T0 + timedelta(minutes=1), 1)
    assert await jobs.failed(once, T0 + timedelta(minutes=3))
    [twice] = await jobs.due(T0 + timedelta(minutes=3))
    assert twice.failures == 2
    # A stale read writes nothing.
    assert not await jobs.failed(once, T0 + timedelta(hours=9))

    assert await jobs.checked(twice, T0 + timedelta(hours=1))
    [checked] = await jobs.due(T0 + timedelta(hours=1))
    assert checked.failures == 0
    assert await jobs.failed(checked, T0 + timedelta(hours=2))
    clock.now = T0 + timedelta(hours=1, minutes=5)
    await jobs.register(ScheduleJob(7, "*/5 * * * *", "UTC"))
    [registered] = await jobs.due(clock.now)
    assert (registered.cron, registered.failures) == ("*/5 * * * *", 0)
    assert await jobs.jobs() == [ScheduleJob(7, "*/5 * * * *", "UTC")]

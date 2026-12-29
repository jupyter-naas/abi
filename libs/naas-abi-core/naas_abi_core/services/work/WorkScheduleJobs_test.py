"""The kernel job `work_schedules`: its declaration, and a schedule fired through the engine's job host on a real
nats-server (>= 2.14; skipped without one). Each run of the job is one tick: one task per due time, no second task
when the same due time fires again, "skipped: #N still open" while that task is open, and a new task at the next due
time once it is closed."""

from __future__ import annotations

import asyncio
import shutil
import socket
import subprocess
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest
from naas_abi_sdk.jobs import JobContext, JobDescriptor, JobProxy
from naas_abi_sdk.transport import Transport

from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
    DiscoveryConfiguration,
    NATSConfiguration,
)
from naas_abi_core.engine.engine_loaders.EngineJobLoader import EngineJobLoader
from naas_abi_core.engine.engine_loaders.EngineJobLoader_integration_test import (
    Documents,
)
from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.module.jobs import Cron
from naas_abi_core.services.work.host.history import InMemoryHistory
from naas_abi_core.services.work.host.host import Ticked, WorkHost
from naas_abi_core.services.work.host.schedules_tick_test import served
from naas_abi_core.services.work.schedules.adapters.secondary.document_schedule_jobs import (
    DocumentScheduleJobs,
)
from naas_abi_core.services.work.schedules.domain.models import ScheduleJob
from naas_abi_core.services.work.WorkPorts import NewProject, NewSchedule
from naas_abi_core.services.work.WorkScheduleJobs import (
    BUSY,
    NOT_SERVED,
    WORK_JOBS_OWNER,
    WorkScheduleJobs,
    due_minute,
)
from naas_abi_core.services.work.WorkService import WorkService

# Leases of 1 s, and triggers that must come in their minute.
pytestmark = pytest.mark.alone

PROJECT = "itest"
WS = "ws-1"
T0 = datetime(2027, 3, 1, 8, 0, 30, tzinfo=UTC)
NINE = datetime(2027, 3, 1, 9, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


def wait_for(condition, seconds: float = 20.0) -> None:
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.02)


def test_the_job_ticks_each_minute_once_at_a_time():
    [descriptor] = WorkScheduleJobs.jobs
    assert descriptor.name == "work_schedules"
    assert descriptor.triggers == (Cron("0 * * * * *", time_zone="UTC"),)
    assert descriptor.skip_if_running
    assert descriptor.max_concurrency == 2
    assert descriptor.timeout is not None
    assert timedelta(minutes=1) < descriptor.timeout <= timedelta(minutes=5)
    assert WORK_JOBS_OWNER == "naas_abi_core.work"


def test_the_job_is_due_at_the_minute_its_trigger_fired_never_a_later_one():
    def at(minute: int, second: int, micro: int = 0) -> datetime:
        return datetime(2027, 3, 1, 8, minute, second, micro, tzinfo=UTC)

    assert due_minute(at(0, 0, 200000)) == at(0, 0)
    # Never the next minute, however close: a run is never due before its trigger fired.
    assert due_minute(at(59, 59, 800000)) == at(59, 0)
    assert due_minute(at(59, 56)) == at(59, 0)
    assert due_minute(at(0, 54)) == at(0, 0)
    assert due_minute(
        datetime(2027, 3, 1, 10, 0, 3, tzinfo=timezone(timedelta(hours=2)))
    ) == at(0, 0)


def test_the_minute_comes_from_the_trigger_not_from_this_clock():
    """A run that starts late (a busy host, a retry), or on a clock behind the broker's, names the minute its trigger
    was stored in."""
    service = _Service(Ticked())
    jobs = WorkScheduleJobs(service)  # type: ignore[arg-type]
    for stored in ("2027-03-01T09:00:00.004000+00:00", "2027-03-01T09:00:00"):
        jobs.schedules(context(fired_at=stored))
    assert service.asked == [datetime(2027, 3, 1, 9, 0, tzinfo=UTC)] * 2

    # Without it, this clock's minute: one that has begun.
    jobs.schedules(context())
    asked = service.asked[-1]
    assert asked is not None and asked.second == 0 and asked <= datetime.now(UTC)


class _Service:
    def __init__(self, ticked: Ticked | None) -> None:
        self.ticked = ticked
        self.asked: list[datetime | None] = []

    def tick_schedules(self, at: datetime | None = None) -> Ticked | None:
        self.asked.append(at)
        return self.ticked


def context(fired_at: str = "") -> JobContext:
    return JobContext(
        run_id="r1",
        job="work_schedules",
        attempt=1,
        trigger={},
        payload={},
        fired_at=fired_at,
    )


def test_a_run_in_an_engine_without_the_work_lease_is_skipped():
    ctx = context()
    jobs = WorkScheduleJobs(_Service(None))  # type: ignore[arg-type]

    assert jobs.schedules(ctx) == {}
    assert ctx.skipped == NOT_SERVED


def test_a_run_says_what_its_tick_did():
    ctx = context()
    service = _Service(Ticked(fired=2, failed=1, removed=0))
    result = WorkScheduleJobs(service).schedules(ctx)  # type: ignore[arg-type]

    assert result == {"fired": 2, "failed": 1, "removed": 0, "owners_checking": False}
    assert ctx.skipped is None
    assert service.asked[0] is not None and service.asked[0].second == 0


def test_a_run_while_another_tick_still_runs_is_skipped():
    ctx = context()
    jobs = WorkScheduleJobs(_Service(Ticked(busy=True)))  # type: ignore[arg-type]

    assert jobs.schedules(ctx) == {}
    assert ctx.skipped == BUSY


@pytest.fixture
def broker(tmp_path) -> Iterator[str]:
    binary = shutil.which("nats-server")
    if binary is None:
        pytest.skip("nats-server is not installed")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    process = subprocess.Popen(
        [
            binary,
            "-a",
            "127.0.0.1",
            "-p",
            str(port),
            "-js",
            "-sd",
            str(tmp_path / "js"),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                    break
            except OSError:
                time.sleep(0.01)
        yield f"nats://127.0.0.1:{port}"
    finally:
        process.terminate()
        process.wait(timeout=5)


class _Ticks:
    """Runs of `work_schedules`, each one triggered as its cron trigger would, through the engine's job host."""

    def __init__(self, broker: str, docs: Documents) -> None:
        self.broker, self.docs = broker, docs

    def run(self) -> dict[str, Any]:
        async def once() -> dict[str, Any]:
            transport = Transport(self.broker, TEST_TOKENS.token("caller"))
            try:
                proxy = JobProxy(
                    transport,
                    PROJECT,
                    WORK_JOBS_OWNER,
                    JobDescriptor("work_schedules"),
                    self.docs,
                )
                started = await proxy.trigger({})
                return await started.wait(timeout=30, poll_seconds=0.05)
            finally:
                await transport.close()

        return asyncio.run(once())


def made(service: WorkService) -> list[int]:
    tasks = (*service.board(WS).tasks, *service.board(WS, archived=True).tasks)
    return sorted(t.id for t in tasks if t.title.startswith("Report"))


@pytest.mark.integration
def test_the_job_host_fires_a_schedule_once_per_due_time_and_skips_while_its_task_is_open(
    broker, work_store, object_storage
):
    clock = Clock()
    host = WorkHost(
        work_store, object_storage, lease_seconds=1.0, clock=clock, tick_seconds=None
    )
    service = WorkService(host, InMemoryHistory())
    standby = WorkService(
        WorkHost(
            work_store,
            object_storage,
            lease_seconds=1.0,
            clock=clock,
            tick_seconds=None,
        ),
        InMemoryHistory(),
    )
    docs = Documents()
    loader = EngineJobLoader(
        NATSConfiguration(
            nats_url=broker, discovery=DiscoveryConfiguration(project=PROJECT)
        ),
        credentials=TEST_TOKENS.source("engine"),
        documents_factory=lambda transport, module_id: docs,
        host_options={"fetch_timeout_seconds": 0.2},
    )
    host.start()
    wait_for(lambda: served(host))
    loader.start({WORK_JOBS_OWNER: WorkScheduleJobs(service)}, document_available=True)
    ticks = _Ticks(broker, docs)
    try:
        project = service.create_project(WS, NewProject("web"))
        schedule = service.create_schedule(
            project.id, NewSchedule("Report", "0 * * * *", "UTC")
        ).id
        assert ticks.run()["status"] == "SUCCEEDED"  # the new entry: nothing due yet
        assert made(service) == []

        # The due time: one task.
        clock.now = NINE + timedelta(seconds=5)
        record = ticks.run()
        assert record["status"] == "SUCCEEDED"
        assert record["result"]["fired"] == 1
        [task] = made(service)

        # The same due time again: a second tick, then a repeat of its fire (its entry due again).
        assert ticks.run()["result"]["fired"] == 0
        host.run(
            lambda: DocumentScheduleJobs(host._store, WS).register(
                ScheduleJob(schedule, "0 * * * *", "UTC")
            )
        )
        assert ticks.run()["result"]["fired"] == 1
        assert made(service) == [task]

        # The next due time while the task is open: skipped.
        clock.now = NINE + timedelta(hours=1, seconds=5)
        assert ticks.run()["status"] == "SUCCEEDED"
        assert (
            service.get_schedule(schedule).last_run.outcome
            == f"skipped: #{task} still open"
        )
        assert made(service) == [task]

        # Closed: the next due time makes a new task.
        service.move_task(task, "done")
        clock.now = NINE + timedelta(hours=2, seconds=5)
        assert ticks.run()["status"] == "SUCCEEDED"
        [_, second] = made(service)
        assert service.get_schedule(schedule).last_run.outcome == f"created #{second}"

        # An engine that does not hold the work lease fires nothing: its run is skipped.
        ctx = context()
        assert WorkScheduleJobs(standby).schedules(ctx) == {}
        assert ctx.skipped == NOT_SERVED
    finally:
        loader.stop()
        host.stop()


def _loader(broker: str, docs: Documents) -> EngineJobLoader:
    return EngineJobLoader(
        NATSConfiguration(
            nats_url=broker, discovery=DiscoveryConfiguration(project=PROJECT)
        ),
        credentials=TEST_TOKENS.source("engine"),
        documents_factory=lambda transport, module_id: docs,
        host_options={"fetch_timeout_seconds": 0.2},
    )


@pytest.mark.integration
def test_each_due_minute_fires_in_its_minute_when_its_trigger_reaches_an_engine_without_the_work_lease(
    broker, work_store, object_storage
):
    """Two engines host the job on one nats-server, and one of them holds the work lease. The job host gives each
    trigger to one of them: in the other, the run ends SKIPPED. The holder's own loop ticks after the job's minute
    (`tick_in_loop(..., after=)`), so each due minute still fires in that minute: its task is "created", never "caught
    up" a minute or more later."""
    clock = Clock()
    holder = WorkHost(
        work_store, object_storage, lease_seconds=1.0, clock=clock, tick_seconds=None
    )
    # The engine's minute (`TICK_SECONDS`, `TICK_AFTER_JOB_SECONDS`), shrunk to half a second for the test.
    holder.tick_in_loop(0.5, after=0.2)
    service = WorkService(holder, InMemoryHistory())
    standby = WorkService(
        WorkHost(work_store, object_storage, lease_seconds=1.0, clock=clock),
        InMemoryHistory(),
    )
    docs = Documents()
    engines = [_loader(broker, docs), _loader(broker, docs)]
    holder.start()
    wait_for(lambda: served(holder))
    engines[0].start(
        {WORK_JOBS_OWNER: WorkScheduleJobs(service)}, document_available=True
    )
    engines[1].start(
        {WORK_JOBS_OWNER: WorkScheduleJobs(standby)}, document_available=True
    )
    ticks = _Ticks(broker, docs)
    try:
        project = service.create_project(WS, NewProject("web"))
        schedule = service.create_schedule(
            project.id, NewSchedule("Report", "* * * * *", "UTC")
        ).id
        skipped = 0
        first = minute = T0.replace(second=0) + timedelta(minutes=1)  # 08:01
        # Until a trigger reached the engine without the lease (about one in two), at least 3 minutes.
        for _ in range(40):
            clock.now = minute + timedelta(seconds=5)
            record = ticks.run()
            assert record["status"] in ("SUCCEEDED", "SKIPPED"), record
            if record.get("skip_reason") == NOT_SERVED:
                skipped += 1

            def fired(due: datetime = minute) -> bool:
                last = service.get_schedule(schedule).last_run
                return last is not None and last.due == due

            wait_for(fired, seconds=10)
            last = service.get_schedule(schedule).last_run
            assert last is not None and last.outcome == f"created #{last.task_id}"
            assert minute <= last.at < minute + timedelta(minutes=1)
            service.move_task(last.task_id, "done")
            minute += timedelta(minutes=1)
            if skipped and minute >= first + timedelta(minutes=3):
                break
        assert skipped, "no trigger reached the engine without the work lease"
        assert len(made(service)) == (minute - first) // timedelta(minutes=1)
    finally:
        for engine in engines:
            engine.stop()
        holder.stop()

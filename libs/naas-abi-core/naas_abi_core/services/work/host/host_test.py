"""Two work hosts on one database, as two engines in a handover: only the one that holds the work lease serves; when
it stops, the other takes the lease, adopts what it left, and serves. No run starts in both."""

import asyncio
import threading
import time
from collections.abc import Iterator

import pytest

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.work.host.composition import WorkspaceWork
from naas_abi_core.services.work.host.host import WorkHost
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_runs import (
    InMemoryRuns,
)
from naas_abi_core.services.work.store.change_events import OutboxChangeEvents
from naas_abi_core.services.work.store.documents import NAMESPACE, WorkStore
from naas_abi_core.services.work.WorkPorts import (
    NewProject,
    NewTask,
    WorkUnavailable,
    WorkUnknown,
)
from naas_abi_core.services.work.WorkService import WorkService

# A lease of 2 s: other tests at the same time can make its renewal late.
pytestmark = pytest.mark.alone

# Of 1 s, a slow disk of a CI machine ended it before its renewal.
LEASE = 2.0


def wait_for(condition, seconds: float = 20.0) -> None:
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.02)


def new_host(document_root, object_storage, owner: str, **options) -> WorkHost:
    store = WorkStore(document_root.for_namespace(NAMESPACE), OutboxChangeEvents())
    return WorkHost(
        store,
        object_storage,
        sessions=InMemoryRuns(),
        owner=owner,
        lease_seconds=LEASE,
        **options,
    )


@pytest.fixture
def hosts(document_root, object_storage) -> Iterator[tuple[WorkHost, WorkHost]]:
    made = [new_host(document_root, object_storage, owner) for owner in ("a", "b")]
    try:
        yield made[0], made[1]
    finally:
        for host in made:
            host.stop()


def test_one_host_serves_and_the_other_takes_over_after_its_stop(hosts):
    a, b = hosts
    a.start()
    wait_for(lambda: a.serving)
    b.start()
    on_a, on_b = WorkService(a), WorkService(b)

    with as_service_account("engine"):
        project = on_a.create_project("ws-1", NewProject("web"))
        task = on_a.create_task(project.id, NewTask("Fix the login", stage="ready"))
        run = on_a.start_run(task.id, "build")
    a.run_settled()
    a_runs, b_runs = a._sessions, b._sessions
    assert isinstance(a_runs, InMemoryRuns) and isinstance(b_runs, InMemoryRuns)
    assert len(a_runs.started) == 1

    time.sleep(3 * LEASE)  # many ticks of b
    assert not b.serving
    with pytest.raises(WorkUnavailable), as_service_account("engine"):
        on_b.get_task(task.id)

    a.stop()
    assert not a.serving
    wait_for(lambda: b.serving)

    with as_service_account("engine"):
        detail = on_b.get_task(task.id)
        with pytest.raises(WorkUnavailable):
            on_a.get_task(task.id)
    b.run_settled()
    assert [r.id for r in detail.runs] == [run.id]
    assert detail.task.stage == "in_progress"
    # b adopted the live run: it started nothing again.
    assert b_runs.started == []
    assert len(a_runs.started) == 1


def test_a_host_that_stops_renewing_stops_serving_and_the_other_serves_after_the_expiry(
    hosts,
):
    a, b = hosts
    a.start()
    wait_for(lambda: a.serving)
    b.start()
    # A hangs: its ticks stop, and it never releases the lease.
    assert a._loop is not None and a._main is not None
    a._loop.call_soon_threadsafe(a._main.cancel)

    wait_for(lambda: not a.serving)  # by its own count, once its lease ran out
    wait_for(lambda: b.serving)
    with pytest.raises(WorkUnavailable), as_service_account("engine"):
        WorkService(a).list_projects("ws-1")


def watch(host: WorkHost) -> list[float]:
    """When `host` first serves, from a thread of its own."""
    first: list[float] = []

    def look() -> None:
        end = time.monotonic() + 30
        while time.monotonic() < end and not host.serving:
            time.sleep(0.01)
        first.append(time.monotonic())

    threading.Thread(target=look, daemon=True).start()
    return first


def test_a_slow_adoption_keeps_the_lease_and_the_other_host_waits(
    document_root, object_storage
):
    seed = new_host(document_root, object_storage, "seed")
    seed.start()
    wait_for(lambda: seed.serving)
    with as_service_account("engine"):
        WorkService(seed).create_project("ws-1", NewProject("web"))
    seed.stop()

    adopting = threading.Event()

    def slowly(workspace: str) -> str:  # a's adoption takes 4 leases
        adopting.set()
        time.sleep(4 * LEASE)
        return workspace

    a = new_host(document_root, object_storage, "a", organisation_of=slowly)
    b = new_host(document_root, object_storage, "b")
    try:
        a.start()
        assert adopting.wait(10)
        b.start()
        end = time.monotonic() + 3 * LEASE
        while time.monotonic() < end:
            # A renews its lease while it adopts: b never takes it.
            assert a._lease.held and not a.serving and not b.serving
            time.sleep(0.05)
        wait_for(lambda: a.serving)
        assert not b.serving
    finally:
        a.stop()
        b.stop()


def test_a_slow_sweep_keeps_the_lease_and_the_host_serves_meanwhile(hosts, monkeypatch):
    sweeping = threading.Event()

    async def slowly(self, now) -> int:  # each sweep takes 4 leases
        sweeping.set()
        await asyncio.sleep(4 * LEASE)
        return 0

    monkeypatch.setattr(WorkspaceWork, "sweep", slowly)
    a, b = hosts
    a._sweep_seconds = 0.0
    a.start()
    wait_for(lambda: a.serving)
    on_a = WorkService(a)
    with as_service_account("engine"):
        on_a.create_project("ws-1", NewProject("web"))
    assert sweeping.wait(10)
    b.start()

    end = time.monotonic() + 3 * LEASE
    while time.monotonic() < end:
        assert a.serving and not b.serving
        with as_service_account("engine"):
            assert [p.name for p in on_a.list_projects("ws-1")] == ["web"]
        time.sleep(0.05)


def test_stop_waits_for_a_call_in_flight_before_the_lease_goes(hosts):
    a, b = hosts
    a.start()
    wait_for(lambda: a.serving)
    b.start()
    ended: list[float] = []

    async def slowly() -> str:
        await asyncio.sleep(3 * LEASE)
        ended.append(time.monotonic())
        return "done"

    answers: list[str] = []
    caller = threading.Thread(target=lambda: answers.append(a.run(slowly)))
    caller.start()
    wait_for(lambda: bool(a._calls))
    b_serves = watch(b)

    a.stop(timeout=10 * LEASE)

    caller.join(10)
    assert answers == ["done"]
    wait_for(lambda: bool(b_serves))
    assert b_serves[0] > ended[0]


def test_a_call_longer_than_the_stop_s_timeout_is_cancelled_before_the_lease_goes(
    hosts,
):
    a, b = hosts
    a.start()
    wait_for(lambda: a.serving)
    b.start()
    ended: list[float] = []

    async def endlessly() -> None:
        await asyncio.sleep(60)
        ended.append(time.monotonic())

    refused: list[Exception] = []

    def call() -> None:
        try:
            a.run(endlessly)
        except WorkUnknown as error:  # it began: whether it was done is not known
            refused.append(error)

    caller = threading.Thread(target=call)
    caller.start()
    wait_for(lambda: bool(a._calls))

    a.stop(timeout=LEASE / 2)

    caller.join(10)
    assert len(refused) == 1 and ended == []
    wait_for(lambda: b.serving)


def test_a_lost_lease_cancels_the_calls_in_flight_and_the_background_work(hosts):
    a, _ = hosts
    a.start()
    wait_for(lambda: a.serving)
    background: list[asyncio.Task[None]] = []

    async def spawn() -> None:  # as RunService and TaskOrder start their work
        background.append(asyncio.get_running_loop().create_task(asyncio.sleep(60)))

    a.run(spawn)
    refused: list[Exception] = []

    def call() -> None:
        try:
            a.run(lambda: asyncio.sleep(60))
        except WorkUnknown as error:
            refused.append(error)

    caller = threading.Thread(target=call)
    caller.start()
    wait_for(lambda: bool(a._calls))

    async def refuse() -> bool:  # another process took the lease
        a._lease.forget()
        return False

    a._lease.hold = refuse  # type: ignore[method-assign]

    wait_for(lambda: bool(refused))
    assert not a.serving
    wait_for(lambda: background[0].done())
    assert background[0].cancelled()
    assert a._workspaces == {}


def test_a_call_with_no_answer_in_time_is_not_known_and_not_retriable(
    document_root, object_storage
):
    a = new_host(document_root, object_storage, "a", call_seconds=LEASE / 2)
    try:
        a.start()
        wait_for(lambda: a.serving)
        with pytest.raises(WorkUnknown, match="may be done") as late:
            a.run(lambda: asyncio.sleep(60))
        assert late.value.retriable is False
        with pytest.raises(WorkUnavailable) as refused:
            WorkService(new_host(document_root, object_storage, "b")).list_projects(
                "ws-1"
            )
        assert refused.value.retriable is True
    finally:
        a.stop()

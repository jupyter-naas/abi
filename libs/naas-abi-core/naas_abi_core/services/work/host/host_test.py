"""Two work hosts on one database, as two engines in a handover: only the one that holds the work lease serves; when
it stops, the other takes the lease, adopts what it left, and serves. No run starts in both."""

import time
from collections.abc import Iterator

import pytest

from naas_abi_core.engine.call_context import as_service_account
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
)
from naas_abi_core.services.work.WorkService import WorkService

LEASE = 1.0


def wait_for(condition, seconds: float = 20.0) -> None:
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.02)


@pytest.fixture
def hosts(document_root, object_storage) -> Iterator[tuple[WorkHost, WorkHost]]:
    made = []
    for owner in ("a", "b"):
        store = WorkStore(document_root.for_namespace(NAMESPACE), OutboxChangeEvents())
        made.append(
            WorkHost(
                store,
                object_storage,
                sessions=InMemoryRuns(),
                owner=owner,
                lease_seconds=LEASE,
            )
        )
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

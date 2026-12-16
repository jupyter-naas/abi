"""The change events of schedule writes: each write puts one event in the outbox, in its batch, naming the workspace,
the project and the schedule's document with its new version, or `deleted`. A move to another project puts one event in
each project's partition. The due index (the platform's partition) puts none."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any, cast

import pytest

from naas_abi_core.services.document.DocumentPort import IDocumentOutbox
from naas_abi_core.services.work.host.history import InMemoryHistory
from naas_abi_core.services.work.host.host import WorkHost
from naas_abi_core.services.work.host.schedules_tick_test import wait_for
from naas_abi_core.services.work.store.change_events import EVENT_TYPE
from naas_abi_core.services.work.store.documents import NAMESPACE, Partition
from naas_abi_core.services.work.WorkPorts import (
    NewProject,
    NewSchedule,
    ScheduleChanges,
)
from naas_abi_core.services.work.WorkService import WorkService

WS = "ws-1"


@pytest.fixture
def served(work_store, object_storage) -> Iterator[tuple[WorkService, WorkHost]]:
    # One host: a short lease is lost on a loaded machine, and nothing here takes it over
    host = WorkHost(work_store, object_storage, lease_seconds=10.0, tick_seconds=None)
    service = WorkService(host, InMemoryHistory())
    host.start()
    wait_for(lambda: host.serving)
    try:
        yield service, host
    finally:
        host.stop()


def schedule_events(host: WorkHost, partition: Partition) -> list[dict]:
    """The events of the partition that name a schedule, each with only its schedules' documents; then the outbox
    of the partition is emptied."""
    adapter = host._store.documents.adapter
    assert isinstance(adapter, IDocumentOutbox)
    found = []
    for event in adapter.outbox_events(NAMESPACE, partition.value, 1000):
        assert (event.type, event.delivery) == (EVENT_TYPE, "publish")
        listed = cast(list[dict[str, Any]], event.payload["documents"])
        documents = [d for d in listed if d["collection"] == "schedules"]
        if documents:
            found.append({**event.payload, "documents": documents})
    adapter.delete_outbox_events(NAMESPACE, partition.value, 10**9)
    return found


def test_each_schedule_write_puts_its_event_and_a_move_one_in_each_project(served):
    service, host = served
    web = service.create_project(WS, NewProject("web"))
    api = service.create_project(WS, NewProject("api"))
    schedule_events(host, Partition.project(web.id))
    schedule_events(host, Partition.project(api.id))

    created = service.create_schedule(web.id, NewSchedule("Report", "0 * * * *", "UTC"))
    in_web = f"{web.id}:{created.id}"
    assert schedule_events(host, Partition.project(web.id)) == [
        {
            "workspace": WS,
            "project": web.id,
            "documents": [{"collection": "schedules", "id": in_web, "version": 1}],
        }
    ]

    service.pause_schedule(created.id)
    [paused] = schedule_events(host, Partition.project(web.id))
    assert paused["documents"] == [
        {"collection": "schedules", "id": in_web, "version": 2}
    ]

    service.update_schedule(created.id, ScheduleChanges(project_id=api.id))
    [left] = schedule_events(host, Partition.project(web.id))
    [arrived] = schedule_events(host, Partition.project(api.id))
    assert left == {
        "workspace": WS,
        "project": web.id,
        "documents": [{"collection": "schedules", "id": in_web, "deleted": True}],
    }
    assert arrived["project"] == api.id
    assert arrived["documents"][0]["id"] == f"{api.id}:{created.id}"
    assert "deleted" not in arrived["documents"][0]

    service.delete_schedule(created.id)
    [deleted] = schedule_events(host, Partition.project(api.id))
    assert deleted["documents"] == [
        {"collection": "schedules", "id": f"{api.id}:{created.id}", "deleted": True}
    ]
    # The due index lives in the platform's partition: its writes tell no board.
    adapter = host._store.documents.adapter
    assert isinstance(adapter, IDocumentOutbox)
    assert adapter.outbox_events(NAMESPACE, Partition.platform().value, 10) == []

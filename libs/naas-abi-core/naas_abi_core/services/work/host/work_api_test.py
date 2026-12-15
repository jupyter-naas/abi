"""The work API in process (`WorkApiDispatcher`) over a work host: the board and a task of the organisation's
workspaces, its open waits, a write as the approver, and nothing of another organisation, also when the body names
it."""

import asyncio
import time
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.host.host import WorkHost
from naas_abi_core.services.work.host.work_api import WorkApiDispatcher
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_runs import (
    InMemoryRuns,
)
from naas_abi_core.services.work.store.change_events import OutboxChangeEvents
from naas_abi_core.services.work.store.documents import NAMESPACE, WorkStore
from naas_abi_core.services.work.waits.domain.models import Wait, WaitKind
from naas_abi_core.services.work.WorkPorts import NewProject, NewTask
from naas_abi_core.services.work.WorkService import WorkService


@pytest.fixture
def work(document_root, object_storage) -> Iterator[WorkService]:
    store = WorkStore(document_root.for_namespace(NAMESPACE), OutboxChangeEvents())
    host = WorkHost(store, object_storage, sessions=InMemoryRuns(), lease_seconds=1.0)
    host.start()
    end = time.monotonic() + 20
    while not host.serving:
        assert time.monotonic() < end, "the work lease"
        time.sleep(0.02)
    try:
        yield WorkService(host)
    finally:
        host.stop()


def call(api: WorkApiDispatcher, *args, **kwargs):
    with as_service_account("engine"):
        return asyncio.run(api.call(*args, **kwargs))


def test_the_board_and_a_task_of_the_organisation(work):
    with as_service_account("engine"):
        web = work.create_project("ws-1", NewProject("web"))
        other = work.create_project("ws-2", NewProject("api"))
        task = work.create_task(web.id, NewTask("Fix the login"))
        elsewhere = work.create_task(other.id, NewTask("Not ours"))
    api = WorkApiDispatcher(work, "org-1", lambda: ["ws-1"])

    board = call(api, "GET", "/api/work/board")
    assert board.status == 200
    assert [t["id"] for t in board.body["tasks"]] == [task.id]
    assert board.body["projects"] == [
        {"id": web.id, "name": "web", "workspace_id": "ws-1"}
    ]
    assert call(api, "GET", "/api/work/projects").body["projects"][0]["id"] == web.id
    shown = call(api, "GET", f"/api/work/tasks/{task.id}")
    assert shown.status == 200 and shown.body["task"]["title"] == "Fix the login"
    # Another organisation's task is no task here.
    assert call(api, "GET", f"/api/work/tasks/{elsewhere.id}").status == 404
    assert call(api, "GET", "/api/work/nothing").status == 404


def test_a_write_runs_as_its_approver(work):
    with as_service_account("engine"):
        web = work.create_project("ws-1", NewProject("web"))
        task = work.create_task(web.id, NewTask("Fix the login"))
    api = WorkApiDispatcher(work, "org-1", lambda: ["ws-1"])

    noted = call(
        api,
        "POST",
        f"/api/work/tasks/{task.id}/notes",
        {"body": "Approved: go on."},
        as_actor=Actor("usr_ann", "Ann"),
    )
    assert noted.status == 200
    assert noted.body["by_id"] == "usr_ann"
    # The Master's own routes and the users' are never called.
    assert call(api, "GET", "/api/work/master/requests").status == 400


def test_a_task_of_another_organisation_named_in_the_body_is_no_task_here(work):
    with as_service_account("engine"):
        web = work.create_project("ws-1", NewProject("web"))
        other = work.create_project("ws-2", NewProject("api"))
        task = work.create_task(web.id, NewTask("Fix the login"))
        neighbour = work.create_task(web.id, NewTask("Then the logout"))
        elsewhere = work.create_task(other.id, NewTask("Not ours"))
    api = WorkApiDispatcher(work, "org-1", lambda: ["ws-1"])
    ann = Actor("usr_ann", "Ann")

    linked = call(
        api,
        "POST",
        f"/api/work/tasks/{task.id}/links",
        {"other_id": elsewhere.id},
        as_actor=ann,
    )
    assert linked.status == 404
    unlinked = call(
        api, "DELETE", f"/api/work/tasks/{task.id}/links/{elsewhere.id}", as_actor=ann
    )
    assert unlinked.status == 404
    moved = call(
        api,
        "POST",
        f"/api/work/tasks/{task.id}/move",
        {"stage": "ready", "before": elsewhere.id},
        as_actor=ann,
    )
    assert moved.status == 404
    with as_service_account("engine"):
        assert work.get_task(task.id).task.stage != "ready"
        assert not work.get_task(task.id).links
    # A task of the organisation is linked.
    assert (
        call(
            api,
            "POST",
            f"/api/work/tasks/{task.id}/links",
            {"other_id": neighbour.id},
        ).status
        == 200
    )


def test_the_board_shows_the_organisations_open_waits(work):
    since = datetime(2026, 12, 1, tzinfo=UTC)
    wait = Wait("task:7:held", WaitKind.HELD, 7, 3, "ws-1", since, person="usr_mia")
    api = WorkApiDispatcher(work, "org-1", lambda: ["ws-1"], lambda: [wait])

    (shown,) = call(api, "GET", "/api/work/board").body["waits"]
    assert shown["id"] == "task:7:held"
    assert shown["kind"] == "held"
    assert shown["since"] == since.isoformat()
    assert shown["person"] == "usr_mia"

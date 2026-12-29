"""The work API in process (`WorkApiDispatcher`) over a work host: the board and a task of the organisation's
workspaces, its open waits, a write as the approver, and nothing of another organisation, also when the body names
it."""

import asyncio
import dataclasses
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest

from naas_abi_core.engine.call_context import (
    as_service_account,
    current_call_context,
    service_account,
    use_call_context,
    user,
)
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

# A lease of 1 s.
pytestmark = pytest.mark.alone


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


def _for(person: str) -> Any:
    """A call of the work agent of `person`: its account, on their behalf."""
    return use_call_context(
        dataclasses.replace(
            current_call_context(),
            principal=service_account("work-agent-of-" + person),
            on_behalf_of=user(person),
        )
    )


def test_the_board_shows_the_open_waits_of_the_callers_person_alone(work):
    """Mia's Master reads the board: her own wait on a task of it, never Max's wait on a task she sees too, nor a
    wait on a task the board did not give."""
    with as_service_account("engine"):
        web = work.create_project("ws-1", NewProject("web"))
        hers = work.create_task(web.id, NewTask("Mia's task"))
        his = work.create_task(web.id, NewTask("Max's task"))
    since = datetime(2026, 12, 1, tzinfo=UTC)
    waits = [
        Wait(
            f"task:{hers.id}:held",
            WaitKind.HELD,
            hers.id,
            web.id,
            "ws-1",
            since,
            person="usr_mia",
        ),
        Wait(
            f"task:{his.id}:held",
            WaitKind.HELD,
            his.id,
            web.id,
            "ws-1",
            since,
            person="usr_max",
        ),
        Wait(
            "task:999:held", WaitKind.HELD, 999, web.id, "ws-1", since, person="usr_mia"
        ),
        Wait(f"task:{his.id}:ready", WaitKind.READY, his.id, web.id, "ws-1", since),
    ]
    api = WorkApiDispatcher(work, "org-1", lambda: ["ws-1"], lambda: waits)

    with _for("usr_mia"):
        board = asyncio.run(api.call("GET", "/api/work/board")).body
    assert {t["id"] for t in board["tasks"]} == {hers.id, his.id}
    (shown,) = board["waits"]
    assert shown["id"] == f"task:{hers.id}:held"
    assert shown["kind"] == "held"
    assert shown["since"] == since.isoformat()
    assert shown["person"] == "usr_mia"
    with _for("usr_max"):
        board = asyncio.run(api.call("GET", "/api/work/board")).body
    assert [w["id"] for w in board["waits"]] == [f"task:{his.id}:held"]


# The Master's routes


class Recording:
    """A `Work` that answers every operation, recording which ran: each route reaches its operation, or 404."""

    def __init__(self) -> None:
        self.ran: list[str] = []

    def get_task(self, task_id: int) -> Any:
        from types import SimpleNamespace

        return SimpleNamespace(task=SimpleNamespace(workspace_id="ws-1"))

    def get_project(self, project_id: int) -> Any:
        from types import SimpleNamespace

        return SimpleNamespace(workspace_id="ws-1")

    def board(self, workspace: str) -> Any:
        from types import SimpleNamespace

        self.ran.append("board")
        return SimpleNamespace(tasks=[], states=[])

    def list_projects(self, workspace: str) -> list[Any]:
        return []

    def __getattr__(self, name: str) -> Any:
        def operation(*args: Any, **kwargs: Any) -> dict[str, Any]:
            self.ran.append(name)
            return {}

        return operation


BODIES = {
    "/tasks": {"title": "A gap in the web app"},
    "/notes": {"body": "Seen."},
    "/move": {"stage": "qa"},
    "/runs": {"agent": "build"},
    "/links": {"other_id": 3},
}


def _routes_in(text: str) -> set[tuple[str, str]]:
    """Each route a brief names: `METHOD /api/work/...`, or `master_api(method=..., path=...)`."""
    import re

    named = {
        (m, p.rstrip(":.,`"))
        for m, p in re.findall(r"\b(GET|POST|PUT|PATCH|DELETE) (/api/work/\S+)", text)
    }
    named |= {
        (m, p)
        for m, p in re.findall(
            r'master_api\(method="(GET|POST|PUT|PATCH|DELETE)", path="(/api/work/[^"]+)"',
            text,
        )
    }
    return named


def _template(path: str) -> str:
    """A path with its ids as the table names them: `/api/work/tasks/44` is `/api/work/tasks/{task_id}`."""
    import re

    path = re.sub(r"/projects/(\d+|\{\w+\})", "/projects/{project_id}", path)
    path = re.sub(r"/tasks/(\d+|\{\w+\})", "/tasks/{task_id}", path)
    path = re.sub(r"/links/(\d+|\{\w+\})", "/links/{other_id}", path)
    return re.sub(r"/runs/([\w-]+|\{\w+\})/stop", "/runs/{run_id}/stop", path)


def _concrete(path: str) -> str:
    return (
        path.replace("{task_id}", "44")
        .replace("{project_id}", "4")
        .replace("{other_id}", "3")
        .replace("{run_id}", "run-1")
    )


def test_each_route_of_the_master_s_brief_is_one_the_dispatcher_serves():
    """The brief names the routes the Master needs (read, create a task, a note, a move, a run, a landing): each is in
    the work API's table, and the dispatcher serves it. A wrong route in the brief (a create at `/api/work/tasks`) fails
    here."""
    from naas_abi_core.services.work.api_routes import ROUTES
    from naas_abi_core.services.work.runs.domain.briefs import master_brief

    brief = master_brief(4, "web", "acme", ())
    named = {(m, _template(p)) for m, p in _routes_in(brief)}
    table = {(r.method, r.path) for r in ROUTES}
    assert named, "the brief names routes"
    assert named <= table, named - table
    for needed in (
        ("POST", "/api/work/projects/{project_id}/tasks"),
        ("POST", "/api/work/tasks/{task_id}/move"),
        ("POST", "/api/work/tasks/{task_id}/notes"),
        ("POST", "/api/work/tasks/{task_id}/runs"),
        ("POST", "/api/work/tasks/{task_id}/land"),
        ("GET", "/api/work/routes"),
    ):
        assert needed in named, needed

    for route in ROUTES:
        work = Recording()
        api = WorkApiDispatcher(work, "org-1", lambda: ["ws-1"])
        body = next((b for end, b in BODIES.items() if route.path.endswith(end)), {})
        reply = call(api, route.method, _concrete(route.path), body)
        assert reply.status in (200, 204), (route, reply)


def test_the_master_lists_the_routes_it_may_call():
    from naas_abi_core.services.work.api_routes import ROUTES

    api = WorkApiDispatcher(Recording(), "org-1", lambda: ["ws-1"])
    listed = call(api, "GET", "/api/work/routes")
    assert listed.status == 200
    assert [(r["method"], r["path"]) for r in listed.body["routes"]] == [
        (r.method, r.path) for r in ROUTES
    ]
    missing = call(api, "GET", "/api/work/openapi.json")
    assert missing.status == 404 and "/api/work/routes" in missing.body["detail"]


def test_a_patch_that_names_a_field_it_doesn_t_change_is_refused_with_the_right_route(
    work,
):
    """`PATCH /api/work/tasks/{id}` with `stage`: 422, naming the move route; the task is as it was (before, 200 with
    nothing changed)."""
    with as_service_account("engine"):
        web = work.create_project("ws-1", NewProject("web"))
        task = work.create_task(web.id, NewTask("Fix the login"))
    api = WorkApiDispatcher(work, "org-1", lambda: ["ws-1"])

    refused = call(
        api,
        "PATCH",
        f"/api/work/tasks/{task.id}",
        {"stage": "qa", "title": "Fixed"},
        as_actor=Actor("usr_ann", "Ann"),
    )

    assert refused.status == 422
    assert "`stage`" in refused.body["detail"]
    assert "POST /api/work/tasks/{task_id}/move" in refused.body["detail"]
    with as_service_account("engine"):
        kept = work.get_task(task.id).task
    assert (kept.title, kept.stage) == ("Fix the login", task.stage)

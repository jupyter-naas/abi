"""The work routes, through the real router, a real IAM and the core work service on
the document store (SQLite, and PostgreSQL with ``DOCUMENT_TEST_POSTGRES_DSN``).

The people and workspaces are those of ``services/work/testing.py``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from fastapi.routing import APIRoute
from naas_abi.apps.nexus.apps.api.app.services.iam import access_levels
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary import (
    work__primary_adapter__FastAPI as routes,
)
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary.work__primary_adapter__models import (  # noqa: E501
    ErrorResponse,
)
from naas_abi.apps.nexus.apps.api.app.services.work.testing import (
    WITHOUT_FEATURE,
    Clients,
    activity,
    build_app,
    document_root,
    grouped_iam,
    served_work,
    work_iam,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.adapters.secondary.iam_read_access import (  # noqa: E501
    IamReadAccess,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.port import (
    WORK_PROJECT,
    WORK_TASK,
    WORK_WORKFLOW,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.service import (
    WorkspaceActivityService,
)
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.work.board.domain.files import MAX_FILE_SIZE
from naas_abi_core.services.work.WorkPorts import (
    MAX_BOARD_TASK_IDS,
    WorkUnavailable,
    WorkUnknown,
)
from naas_abi_core.services.work.WorkService import WorkService


@dataclass
class World:
    nexus: NexusIam
    service: WorkService
    changes: WorkspaceActivityService
    as_: Clients


@pytest.fixture
def world(request, tmp_path) -> Iterator[World]:
    kind = getattr(request, "param", "sqlite")
    with (
        work_iam() as nexus,
        document_root(tmp_path, kind) as root,
        served_work(nexus, root, tmp_path) as service,
        activity() as changes,
    ):
        clients = Clients(build_app(nexus, service))
        try:
            yield World(nexus, service, changes, clients)
        finally:
            clients.close()


@dataclass
class Seeded:
    project: int
    task: int  # in QA: it waits for an approval
    other: int  # in the workflow's first column
    file: int
    workflow: int  # the workspace's default (Standard)
    definition: dict[str, Any]
    version: int


def seed(as_: Clients, workspace: str = "ws-1", admin: str = "ada") -> Seeded:
    who = as_(admin)
    project = who.post(f"/workspaces/{workspace}/projects", json={"name": "web"})
    assert project.status_code == 201, project.text
    pid = project.json()["id"]
    task = who.post(f"/projects/{pid}/tasks", json={"title": "Fix the login", "stage": "qa"})
    assert task.status_code == 201, task.text
    other = who.post(f"/projects/{pid}/tasks", json={"title": "Write the spec"})
    tid, oid = task.json()["id"], other.json()["id"]
    added = who.post(
        f"/tasks/{tid}/files",
        params={"name": "spec.md"},
        content=b"# Spec",
        headers={"Content-Type": "text/markdown"},
    )
    assert added.status_code == 201, added.text
    assert who.post(f"/tasks/{tid}/links", json={"other_id": oid}).status_code == 201
    standard = next(
        w for w in who.get(f"/workspaces/{workspace}/workflows").json()["items"] if w["default"]
    )
    return Seeded(
        pid,
        tid,
        oid,
        added.json()["id"],
        standard["id"],
        standard["definition"],
        standard["version"],
    )


# -- each operation ------------------------------------------------------------------


@pytest.mark.parametrize("world", ["sqlite", "postgresql"], indirect=True)
def test_projects_through_the_routes(world):
    ada, max_ = world.as_("ada"), world.as_("max")

    created = ada.post(
        "/workspaces/ws-1/projects", json={"name": "web", "instructions": "Use pytest."}
    )
    assert created.status_code == 201, created.text
    project = created.json()
    pid = project["id"]
    assert project["workspace_id"] == "ws-1" and project["workflow_id"] is not None
    assert [p["id"] for p in max_.get("/workspaces/ws-1/projects").json()["items"]] == [pid]
    assert max_.get(f"/projects/{pid}").json()["name"] == "web"

    renamed = ada.patch(f"/projects/{pid}", json={"name": "site"})
    assert renamed.status_code == 200, renamed.text
    assert (renamed.json()["name"], renamed.json()["instructions"]) == ("site", "Use pytest.")
    # The texts of its agents: changed, past their limit, and cleared.
    texts = {"instructions": "Use ruff.\n", "setup": "uv sync\nmake"}
    changed = ada.patch(f"/projects/{pid}", json=texts).json()
    assert {name: changed[name] for name in texts} == texts
    for name, limit in (("instructions", 20_000), ("setup", 4_000)):
        refused = ada.patch(f"/projects/{pid}", json={name: "x" * (limit + 1)})
        assert refused.status_code == 422 and str(limit) in refused.json()["detail"]["message"]
    cleared = ada.patch(f"/projects/{pid}", json={"instructions": "", "setup": ""}).json()
    assert (cleared["instructions"], cleared["setup"]) == ("", "")
    # A Member manages no project.
    assert max_.patch(f"/projects/{pid}", json={"name": "api"}).status_code == 403
    assert max_.patch(f"/projects/{pid}", json=texts).status_code == 403
    assert max_.delete(f"/projects/{pid}").status_code == 403
    assert max_.post("/workspaces/ws-1/projects", json={"name": "api"}).status_code == 403

    # A project with tasks is not deleted; once it has none, it is.
    task = max_.post(f"/projects/{pid}/tasks", json={"title": "Fix the login"}).json()
    refused = ada.delete(f"/projects/{pid}")
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "INVALID"
    assert ada.delete(f"/tasks/{task['id']}").status_code == 204
    assert ada.delete(f"/projects/{pid}").status_code == 204
    assert ada.get(f"/projects/{pid}").status_code == 404
    assert max_.get("/workspaces/ws-1/projects").json()["items"] == []


@pytest.mark.parametrize("world", ["sqlite", "postgresql"], indirect=True)
def test_the_board_and_the_task_panel_through_the_routes(world):
    ada, max_ = world.as_("ada"), world.as_("max")
    pid = ada.post("/workspaces/ws-1/projects", json={"name": "web"}).json()["id"]

    made = max_.post(f"/projects/{pid}/tasks", json={"title": "Fix the login", "stage": "qa"})
    assert made.status_code == 201, made.text
    task = made.json()
    tid = task["id"]
    assert (task["project_id"], task["workspace_id"], task["stage"]) == (pid, "ws-1", "qa")
    other = max_.post(f"/projects/{pid}/tasks", json={"title": "Write the spec"}).json()
    oid = other["id"]
    keyed = {"title": "Nightly", "idempotency_key": "k1"}
    first = max_.post(f"/projects/{pid}/tasks", json=keyed).json()
    assert max_.post(f"/projects/{pid}/tasks", json=keyed).json()["id"] == first["id"]

    # The board, of the workspace, of one project, of one stage, and its archive.
    tasks = max_.get("/workspaces/ws-1/board").json()["tasks"]
    assert {t["id"] for t in tasks} == {tid, oid, first["id"]}
    staged = max_.get("/workspaces/ws-1/board", params={"project_id": pid, "stage": "qa"})
    assert [t["id"] for t in staged.json()["tasks"]] == [tid]
    assert max_.get("/workspaces/ws-1/board", params={"archived": True}).json()["tasks"] == []
    # Each card's state, one per task in the same order.
    board = max_.get("/workspaces/ws-1/board").json()
    assert [s["task_id"] for s in board["states"]] == [t["id"] for t in board["tasks"]]
    state = next(s for s in board["states"] if s["task_id"] == tid)
    assert (state["held"], state["after"], state["after_hold"]) == (None, [], None)
    assert all(run["column"] == "qa" for run in state["runs"])
    # Only the tasks named (``task_id``, repeated), with their states: a task that does
    # not exist is left out; more than the limit, or an id that is not one, is refused.
    named = max_.get("/workspaces/ws-1/board", params={"task_id": [oid, tid, 999_999]})
    assert named.status_code == 200, named.text
    assert sorted(t["id"] for t in named.json()["tasks"]) == sorted([tid, oid])
    assert [s["task_id"] for s in named.json()["states"]] == [
        t["id"] for t in named.json()["tasks"]
    ]
    assert str(pid) in named.json()["allowed"]
    in_qa = max_.get("/workspaces/ws-1/board", params={"task_id": [oid, tid], "stage": "qa"})
    assert [t["id"] for t in in_qa.json()["tasks"]] == [tid]
    too_many = {"task_id": list(range(1, MAX_BOARD_TASK_IDS + 2))}
    assert max_.get("/workspaces/ws-1/board", params=too_many).status_code == 422
    assert max_.get("/workspaces/ws-1/board", params={"task_id": 0}).status_code == 422

    # The panel: edit, notes, files, links, history.
    detail = max_.get(f"/tasks/{tid}").json()
    assert detail["task"]["title"] == "Fix the login"
    read_at = {"title": detail["task"]["edits"].get("title", 0)}
    edited = max_.patch(f"/tasks/{tid}", json={"title": "Fix the login page", "versions": read_at})
    assert edited.status_code == 200, edited.text
    assert edited.json()["title"] == "Fix the login page"
    # Ada saves from the text Max read before his edit: refused, with what is stored.
    stale = ada.patch(f"/tasks/{tid}", json={"title": "Fix it", "versions": read_at})
    assert stale.status_code == 409, stale.text
    conflict = stale.json()["detail"]
    assert conflict["code"] == "CONFLICT"
    assert conflict["version"] == edited.json()["version"]
    assert conflict["edits"] == edited.json()["edits"]

    note = max_.post(f"/tasks/{tid}/notes", json={"body": "Check the redirect."})
    assert note.status_code == 201, note.text
    assert note.json()["body"] == "Check the redirect."
    notes = max_.get(f"/tasks/{tid}/notes").json()["items"]
    assert [n["id"] for n in notes] == [note.json()["id"]]

    added = max_.post(
        f"/tasks/{tid}/files",
        params={"name": "spec.md"},
        content=b"# Spec",
        headers={"Content-Type": "text/markdown; charset=utf-8"},
    )
    assert added.status_code == 201, added.text
    file = added.json()
    assert (file["name"], file["content_type"], file["size"]) == ("spec.md", "text/markdown", 6)
    assert [f["name"] for f in max_.get(f"/tasks/{tid}/files").json()["items"]] == ["spec.md"]
    read = max_.get(f"/tasks/{tid}/files/{file['id']}")
    assert read.status_code == 200
    assert read.content == b"# Spec"
    assert read.headers["content-type"].startswith("text/markdown")
    assert read.headers["content-security-policy"] == "sandbox"
    assert read.headers["x-content-type-options"] == "nosniff"
    assert read.headers["content-disposition"].startswith("inline")
    page = max_.post(
        f"/tasks/{tid}/files",
        params={"name": "page.html"},
        content=b"<script>alert(1)</script>",
        headers={"Content-Type": "text/html"},
    ).json()
    served = max_.get(f"/tasks/{tid}/files/{page['id']}")
    assert served.headers["content-disposition"].startswith("attachment")

    linked = max_.post(f"/tasks/{tid}/links", json={"other_id": oid})
    assert linked.status_code == 201, linked.text
    assert (linked.json()["other_id"], linked.json()["kind"]) == (oid, "starts")
    links = max_.get(f"/tasks/{tid}/links").json()["items"]
    assert [(lk["other_id"], lk["title"]) for lk in links] == [(oid, "Write the spec")]
    states = max_.get("/workspaces/ws-1/board").json()["states"]
    assert next(s for s in states if s["task_id"] == tid)["after"] == [oid]
    bad_kind = max_.post(f"/tasks/{tid}/links", json={"other_id": oid, "kind": "blocks"})
    assert bad_kind.status_code == 422
    assert max_.delete(f"/tasks/{tid}/links/{oid}").status_code == 204
    assert max_.get(f"/tasks/{tid}/links").json()["items"] == []
    assert "edited" in [e["kind"] for e in max_.get(f"/tasks/{tid}/history").json()["items"]]

    # Move, approve (a Workspace Admin's), archive.
    moved = max_.post(f"/tasks/{oid}/move", json={"stage": "ready"})
    assert moved.status_code == 200, moved.text
    assert moved.json()["stage"] == "ready"
    unknown = max_.post(f"/tasks/{oid}/move", json={"stage": "nowhere"})
    assert unknown.status_code == 422 and unknown.json()["detail"]["code"] == "INVALID"
    assert max_.post(f"/tasks/{tid}/approve").status_code == 403
    assert max_.post(f"/tasks/{tid}/move", json={"stage": "done"}).status_code == 403
    approved = ada.post(f"/tasks/{tid}/approve", json={"stage": "done"})
    assert approved.status_code == 200, approved.text
    assert approved.json()["stage"] == "done"
    nothing = ada.post(f"/tasks/{first['id']}/approve")  # its first column waits for no one
    assert nothing.status_code == 422 and "no approval" in nothing.json()["detail"]["message"]
    archived = max_.post(f"/tasks/{tid}/archive")
    assert archived.status_code == 200 and archived.json()["archived_at"] is not None
    board = max_.get("/workspaces/ws-1/board", params={"archived": True}).json()["tasks"]
    assert [t["id"] for t in board] == [tid]
    restored = max_.post(f"/tasks/{tid}/unarchive")
    assert restored.status_code == 200 and restored.json()["archived_at"] is None

    # Runs: refused here (this world has no agent sessions), and recorded as such.
    started = max_.post(f"/tasks/{oid}/runs", json={"agent": "build"})
    assert started.status_code == 201, started.text
    run = started.json()
    assert (run["task_id"], run["agent"]) == (oid, "build")
    assert run["id"] in [r["id"] for r in max_.get(f"/tasks/{oid}/runs").json()["items"]]
    assert max_.post(f"/tasks/{oid}/runs/no-such-run/stop").status_code == 404

    # Only an admin deletes a task.
    assert max_.delete(f"/tasks/{first['id']}").status_code == 403
    assert ada.delete(f"/tasks/{first['id']}").status_code == 204
    assert max_.get(f"/tasks/{first['id']}").status_code == 404


@pytest.mark.parametrize("world", ["sqlite", "postgresql"], indirect=True)
def test_workflows_through_the_routes(world):
    ada, max_ = world.as_("ada"), world.as_("max")
    ada.post("/workspaces/ws-1/projects", json={"name": "web"})  # seeds the workflows
    found = max_.get("/workspaces/ws-1/workflows").json()["items"]
    standard = next(w for w in found if w["default"])
    assert max_.get(f"/workspaces/ws-1/workflows/{standard['id']}").json() == standard

    # Only a Workspace Admin edits workflows.
    assert max_.post("/workspaces/ws-1/workflows", json={"name": "Light"}).status_code == 403
    made = ada.post("/workspaces/ws-1/workflows", json={"name": "Light", "copy_of": standard["id"]})
    assert made.status_code == 201, made.text
    copy = made.json()
    assert (copy["name"], copy["default"], copy["workspace_id"]) == ("Light", False, "ws-1")

    definition = {**copy["definition"], "name": "Lighter"}
    body = {"definition": definition, "version": copy["version"]}
    changed = ada.put(f"/workspaces/ws-1/workflows/{copy['id']}", json=body)
    assert changed.status_code == 200, changed.text
    assert changed.json()["name"] == "Lighter"
    stale = ada.put(f"/workspaces/ws-1/workflows/{copy['id']}", json=body)
    assert stale.status_code == 409, stale.text
    assert stale.json()["detail"]["version"] == changed.json()["version"]
    broken = ada.put(
        f"/workspaces/ws-1/workflows/{copy['id']}",
        json={"definition": {"columns": "none"}, "version": changed.json()["version"]},
    )
    assert broken.status_code == 422, broken.text

    chosen = ada.post(f"/workspaces/ws-1/workflows/{copy['id']}/default")
    assert chosen.status_code == 200 and chosen.json()["default"] is True
    ada.post(f"/workspaces/ws-1/workflows/{standard['id']}/default")
    assert ada.delete(f"/workspaces/ws-1/workflows/{copy['id']}").status_code == 204
    ids = [w["id"] for w in max_.get("/workspaces/ws-1/workflows").json()["items"]]
    assert copy["id"] not in ids
    assert max_.get(f"/workspaces/ws-1/workflows/{copy['id']}").status_code == 404


# -- the routes of each write, for the cap ---------------------------------------------

# (method, path, keyword arguments of the request), the ids in braces.
WRITES: list[tuple[str, str, dict[str, Any]]] = [
    ("POST", "/workspaces/{workspace_id}/projects", {"json": {"name": "api"}}),
    ("PATCH", "/projects/{project_id}", {"json": {"name": "site"}}),
    ("DELETE", "/projects/{project_id}", {}),
    ("POST", "/projects/{project_id}/tasks", {"json": {"title": "New"}}),
    ("PATCH", "/tasks/{task_id}", {"json": {"title": "Other"}}),
    ("DELETE", "/tasks/{task_id}", {}),
    ("POST", "/tasks/{task_id}/move", {"json": {"stage": "ready"}}),
    ("POST", "/tasks/{task_id}/approve", {}),
    ("POST", "/tasks/{task_id}/archive", {}),
    ("POST", "/tasks/{task_id}/unarchive", {}),
    ("POST", "/tasks/{task_id}/notes", {"json": {"body": "Seen."}}),
    ("POST", "/tasks/{task_id}/files", {"params": {"name": "b.txt"}, "content": b"b"}),
    ("POST", "/tasks/{task_id}/links", {"json": {"other_id": "{other_id}"}}),
    ("DELETE", "/tasks/{task_id}/links/{other_id}", {}),
    ("POST", "/tasks/{task_id}/runs", {"json": {"agent": "scoping"}}),
    ("POST", "/tasks/{task_id}/runs/{run_id}/stop", {}),
    ("POST", "/workspaces/{workspace_id}/workflows", {"json": {"name": "Light"}}),
    (
        "PUT",
        "/workspaces/{workspace_id}/workflows/{workflow_id}",
        {"json": {"definition": "{definition}", "version": "{version}"}},
    ),
    ("POST", "/workspaces/{workspace_id}/workflows/{workflow_id}/default", {}),
    ("DELETE", "/workspaces/{workspace_id}/workflows/{workflow_id}", {}),
    ("POST", "/tasks/{task_id}/land", {"json": {"reopen": False}}),
    ("POST", "/tasks/{task_id}/landing/discard", {}),
    ("POST", "/tasks/{task_id}/sandboxes/check", {}),
    ("POST", "/tasks/{task_id}/take-over", {}),
    ("POST", "/tasks/{task_id}/pull-request", {}),
    ("DELETE", "/tasks/{task_id}/files/{file_id}", {}),
]
READS: list[str] = [
    "/workspaces/{workspace_id}/projects",
    "/projects/{project_id}",
    "/workspaces/{workspace_id}/board",
    "/tasks/{task_id}",
    "/tasks/{task_id}/notes",
    "/tasks/{task_id}/files",
    "/tasks/{task_id}/files/{file_id}",
    "/tasks/{task_id}/links",
    "/tasks/{task_id}/history",
    "/tasks/{task_id}/runs",
    "/tasks/{task_id}/landing",
    "/workspaces/{workspace_id}/workflows",
    "/workspaces/{workspace_id}/workflows/{workflow_id}",
    "/workspaces/{workspace_id}/workflow-options",
]
# Reads that stream until the client goes away (``..._changes_test.py`` reads them
# with a real client; ``..._runs_test.py`` a run's events): here, their refusals only.
# A run's events are not found for a run with no session, as each run of these tests is.
STREAMS: list[str] = [
    "/workspaces/{workspace_id}/changes",
    "/tasks/{task_id}/runs/{run_id}/events",
]


def _ids(seeded: Seeded, workspace: str = "ws-1") -> dict[str, Any]:
    return {
        "workspace_id": workspace,
        "project_id": seeded.project,
        "task_id": seeded.task,
        "other_id": seeded.other,
        "file_id": seeded.file,
        "workflow_id": seeded.workflow,
        "run_id": "r1",
        "definition": seeded.definition,
        "version": seeded.version,
    }


def _fill(value: Any, ids: dict[str, Any]) -> Any:
    """``value`` with each ``{name}`` placeholder replaced by its id."""
    if isinstance(value, str):
        if value.startswith("{") and value.endswith("}") and value[1:-1] in ids:
            return ids[value[1:-1]]
        return value.format(**ids)
    if isinstance(value, dict):
        return {k: _fill(v, ids) for k, v in value.items()}
    return value


def _write(who: Any, write: tuple[str, str, dict[str, Any]], ids: dict[str, Any]) -> Any:
    method, path, kwargs = write
    return who.request(method, _fill(path, ids), **_fill(kwargs, ids))


def test_the_tables_name_every_work_route():
    """Every route of the router is a write or a read of the tables below."""
    found = {
        (method, route.path)
        for route in routes.router.routes
        if isinstance(route, APIRoute)
        for method in route.methods
    }
    listed = (
        {(m, p) for m, p, _ in WRITES} | {("GET", p) for p in READS} | {("GET", p) for p in STREAMS}
    )
    assert found == listed


def test_a_read_cap_on_access_services_refuses_every_write_and_allows_every_read(tmp_path):
    """``service:work`` at ``read`` in "<W> access", as Access › Services saves it: each
    write route is a 403 for everyone, its admin too; each read route is a 200."""
    with (
        grouped_iam() as grouped,
        document_root(tmp_path) as root,
        served_work(grouped.nexus, root, tmp_path) as service,
        activity(),
    ):
        nexus = grouped.nexus
        as_ = Clients(build_app(nexus, service))
        try:
            seeded = seed(as_)
            ids = _ids(seeded)
            with as_service_account("api"):
                access = nexus.iam.get_policy(grouped.access_policy_id)
                nexus.iam.update_policy(
                    access.id,
                    expected_revision=access.revision,
                    document=access_levels.with_levels(
                        access.document, "cap", {"service:work": "read"}
                    ),
                )
            for person in ("ada", "max", "vera"):
                who = as_(person)
                for write in WRITES:
                    answer = _write(who, write, ids)
                    assert answer.status_code == 403, (person, write[:2], answer.text)
                for path in READS:
                    answer = who.get(_fill(path, ids))
                    assert answer.status_code == 200, (person, path, answer.text)
        finally:
            as_.close()


def test_without_a_cap_the_admin_of_the_grouped_workspace_writes(tmp_path):
    """The cap test's world, without the cap: its writes are refused by the cap only."""
    with (
        grouped_iam() as grouped,
        document_root(tmp_path) as root,
        served_work(grouped.nexus, root, tmp_path) as service,
        activity(),
    ):
        as_ = Clients(build_app(grouped.nexus, service))
        try:
            seeded = seed(as_)
            ada = as_("ada")
            note = ada.post(f"/tasks/{seeded.task}/notes", json={"body": "Seen."})
            assert note.status_code == 201, note.text
            assert (
                as_("vera").post(f"/tasks/{seeded.task}/notes", json={"body": "Seen."}).status_code
                == 403
            )
        finally:
            as_.close()


# -- other workspaces, bodies and the feature ----------------------------------------------


def test_an_id_of_another_workspace_is_not_found_or_refused(world):
    ours = seed(world.as_)
    theirs = seed(world.as_, "ws-2", "carol")
    carol, max_ = world.as_("carol"), world.as_("max")

    # Carol, an admin of ws-2, reaches nothing of ws-1 by its ids.
    for path in READS + STREAMS:
        answer = carol.get(_fill(path, _ids(ours)))
        assert answer.status_code in (403, 404), (path, answer.text)
    for write in WRITES:
        answer = _write(carol, write, _ids(ours))
        assert answer.status_code in (403, 404), (write[:2], answer.text)
    # Nor does Max reach ws-2's.
    for path in READS + STREAMS:
        assert max_.get(_fill(path, _ids(theirs, "ws-2"))).status_code in (403, 404), path

    # A file of another task, read through a task of one's own, is not found.
    mixed = max_.get(f"/tasks/{ours.task}/files/{theirs.file}")
    assert mixed.status_code == 404
    # A link to a task of another workspace is not made.
    assert max_.post(f"/tasks/{ours.task}/links", json={"other_id": theirs.task}).status_code == 404
    assert (
        carol.post(f"/tasks/{theirs.task}/links", json={"other_id": ours.task}).status_code == 404
    )
    # A workflow id of ws-1 named in ws-2's path is ws-2's workflow, not ws-1's.
    seen = carol.get(f"/workspaces/ws-2/workflows/{theirs.workflow}").json()
    assert seen["workspace_id"] == "ws-2"
    # The workspace's data is unchanged.
    task = max_.get(f"/tasks/{ours.task}").json()["task"]
    assert (task["title"], task["archived_at"]) == ("Fix the login", None)


def test_a_board_read_of_named_tasks_gives_none_of_another_workspace(world):
    """Carol is in both workspaces: a task of ws-1 named in ws-2's board is not there."""
    ours = seed(world.as_)
    theirs = seed(world.as_, "ws-2", "carol")
    world.nexus.grant("carol", "member", world.nexus.workspace("org-1", "ws-1"))
    carol = world.as_("carol")

    elsewhere = carol.get("/workspaces/ws-2/board", params={"task_id": [ours.task]})
    assert elsewhere.status_code == 200, elsewhere.text
    assert (elsewhere.json()["tasks"], elsewhere.json()["states"]) == ([], [])
    assert str(ours.project) not in elsewhere.json()["allowed"]
    mixed = carol.get("/workspaces/ws-2/board", params={"task_id": [ours.task, theirs.task]})
    assert [t["id"] for t in mixed.json()["tasks"]] == [theirs.task]
    # In its own workspace, Carol reads it.
    own = carol.get("/workspaces/ws-1/board", params={"task_id": [ours.task]})
    assert [t["id"] for t in own.json()["tasks"]] == [ours.task]


def test_a_body_names_no_workspace_project_or_owner(world):
    seeded = seed(world.as_)
    max_, ada = world.as_("max"), world.as_("ada")
    forged = [
        ("/workspaces/ws-1/projects", ada, {"name": "api", "workspace_id": "ws-2"}),
        (f"/projects/{seeded.project}/tasks", max_, {"title": "New", "project_id": 1}),
        (f"/projects/{seeded.project}/tasks", max_, {"title": "New", "workspace_id": "ws-2"}),
        (f"/projects/{seeded.project}/tasks", max_, {"title": "New", "owner_id": "ada"}),
        (f"/tasks/{seeded.task}/notes", max_, {"body": "Hi", "author": "ada"}),
        ("/workspaces/ws-1/workflows", ada, {"name": "Light", "owner_id": "max"}),
    ]
    for path, who, body in forged:
        answer = who.post(path, json=body)
        assert answer.status_code == 422, (path, body, answer.text)
        # The model OpenAPI gives for a 422 reads FastAPI's own list of faults.
        assert isinstance(ErrorResponse.model_validate(answer.json()).detail, list)
    patched = max_.patch(f"/tasks/{seeded.task}", json={"project_id": seeded.project})
    assert patched.status_code == 422
    # The owner of a task is the caller.
    made = max_.post(f"/projects/{seeded.project}/tasks", json={"title": "Mine"}).json()
    assert made["owner_id"] not in (None, "ada")


def test_with_the_feature_off_every_route_is_not_found(world):
    seeded = seed(world.as_)
    dave = world.as_(WITHOUT_FEATURE)
    for path in READS + STREAMS:
        answer = dave.get(_fill(path, _ids(seeded)))
        assert answer.status_code == 404, (path, answer.text)
    for write in WRITES:
        answer = _write(dave, write, _ids(seeded))
        assert answer.status_code == 404, (write[:2], answer.text)
    # And for everyone when the engine has no work service.
    off = Clients(build_app(world.nexus, None))
    try:
        assert off("ada").get("/workspaces/ws-1/projects").status_code == 404
        assert off("ada").get(f"/tasks/{seeded.task}").status_code == 404
    finally:
        off.close()


def test_an_unknown_workspace_or_id_is_not_found(world):
    ada = world.as_("ada")
    assert ada.get("/workspaces/nowhere/projects").status_code == 404
    assert ada.get("/workspaces/nowhere/board").status_code == 404
    assert ada.get("/projects/999999").status_code == 404
    assert ada.get("/tasks/999999").status_code == 404
    assert ada.get("/tasks/abc").status_code == 422


# -- errors --------------------------------------------------------------------------


class _Refusing:
    """A ``Work`` whose reads raise ``error``."""

    def __init__(self, error: Exception) -> None:
        self.error = error

    def list_projects(self, workspace_id: str) -> Any:
        raise self.error


def test_an_unavailable_service_is_a_503_to_retry_and_an_unknown_result_a_504(world):
    unavailable = Clients(build_app(world.nexus, _Refusing(WorkUnavailable("not now"))))
    unknown = Clients(build_app(world.nexus, _Refusing(WorkUnknown("no answer in time"))))
    try:
        answer = unavailable("ada").get("/workspaces/ws-1/projects")
        assert answer.status_code == 503
        assert answer.headers["retry-after"] == str(routes.RETRY_AFTER_SECONDS)
        assert answer.json()["detail"]["code"] == "UNAVAILABLE"
        answer = unknown("ada").get("/workspaces/ws-1/projects")
        assert answer.status_code == 504
        assert answer.json()["detail"]["code"] == "UNKNOWN"
    finally:
        unavailable.close()
        unknown.close()


def test_a_caller_who_may_not_add_a_file_is_refused_before_the_upload_is_read(world):
    seeded = seed(world.as_)
    vera = world.as_("vera")  # a Viewer: GetTask, no AddFile
    assert vera.get(f"/tasks/{seeded.task}").status_code == 200
    answer = vera.post(
        f"/tasks/{seeded.task}/files",
        params={"name": "big.bin"},
        content=b"x" * (MAX_FILE_SIZE + 1),
    )
    assert answer.status_code == 403, answer.text


def test_a_member_removes_a_file_and_a_viewer_may_not(world):
    seeded = seed(world.as_)
    max_, vera = world.as_("max"), world.as_("vera")
    path = f"/tasks/{seeded.task}/files/{seeded.file}"

    # A Viewer reads the file and may not remove it.
    assert vera.get(path).status_code == 200
    assert vera.delete(path).status_code == 403

    removed = max_.delete(path)
    assert removed.status_code == 200, removed.text
    assert (removed.json()["id"], removed.json()["name"]) == (seeded.file, "spec.md")
    assert max_.get(f"/tasks/{seeded.task}/files").json()["items"] == []
    assert max_.get(path).status_code == 404
    # Removed already, or never there: not found.
    assert max_.delete(path).status_code == 404
    assert max_.delete(f"/tasks/{seeded.task}/files/999999").status_code == 404
    # A file of another task, named through this task, is not found and stays.
    kept = max_.post(
        f"/tasks/{seeded.other}/files",
        params={"name": "notes.txt"},
        content=b"kept",
        headers={"Content-Type": "text/plain"},
    ).json()
    assert max_.delete(f"/tasks/{seeded.task}/files/{kept['id']}").status_code == 404
    assert max_.get(f"/tasks/{seeded.other}/files/{kept['id']}").content == b"kept"


def test_a_member_s_create_past_a_gate_of_you_is_refused(world):
    """A task made in Done (past QA to Done, on Standard) is an approval, as a move there
    is: a Member's create is a 403 and makes nothing; an Admin's is made. Made in In
    progress, it approves nothing."""
    seeded = seed(world.as_)
    ada, max_ = world.as_("ada"), world.as_("max")
    tasks = f"/projects/{seeded.project}/tasks"

    def board() -> list[int]:
        return sorted(t["id"] for t in max_.get("/workspaces/ws-1/board").json()["tasks"])

    before = board()
    refused = max_.post(tasks, json={"title": "Ship it", "stage": "done"})
    assert refused.status_code == 403, refused.text
    assert board() == before
    started = max_.post(tasks, json={"title": "Build it", "stage": "in_progress"})
    assert started.status_code == 201 and started.json()["stage"] == "in_progress", started.text
    done = ada.post(tasks, json={"title": "Ship it", "stage": "done"})
    assert done.status_code == 201 and done.json()["stage"] == "done", done.text
    assert board() == sorted([*before, started.json()["id"], done.json()["id"]])


def test_a_repeated_keyed_create_records_one_change(world):
    seeded = seed(world.as_)
    max_ = world.as_("max")
    keyed = {"title": "Nightly", "idempotency_key": "k1"}
    first = max_.post(f"/projects/{seeded.project}/tasks", json=keyed).json()
    again = max_.post(f"/projects/{seeded.project}/tasks", json=keyed).json()
    assert again["id"] == first["id"]
    resource = f"{seeded.project}/{first['id']}"
    page = asyncio.run(
        world.changes.page("max", "ws-1", resource_type=WORK_TASK, resource_id=resource)
    )
    assert [e.action for e in page.entries] == ["created"]


def test_a_file_over_25_mb_is_refused_before_it_is_stored(world):
    seeded = seed(world.as_)
    max_ = world.as_("max")
    too_large = max_.post(
        f"/tasks/{seeded.task}/files",
        params={"name": "big.bin"},
        content=b"x" * (MAX_FILE_SIZE + 1),
    )
    assert too_large.status_code == 413
    assert too_large.json()["detail"]["code"] == "TOO_LARGE"

    def pieces() -> Iterator[bytes]:  # no Content-Length: the stream is cut while it is read
        for _ in range(26):
            yield b"x" * (1024 * 1024)

    streamed = max_.post(
        f"/tasks/{seeded.task}/files", params={"name": "big.bin"}, content=pieces()
    )
    assert streamed.status_code == 413
    exactly = max_.post(
        f"/tasks/{seeded.task}/files", params={"name": "max.bin"}, content=b"x" * MAX_FILE_SIZE
    )
    assert exactly.status_code == 201, exactly.text
    names = [f["name"] for f in max_.get(f"/tasks/{seeded.task}/files").json()["items"]]
    assert "big.bin" not in names and "max.bin" in names
    read = max_.get(f"/tasks/{seeded.task}/files/{exactly.json()['id']}")
    assert len(read.content) == MAX_FILE_SIZE


# -- workspace activity --------------------------------------------------------------


def test_each_write_route_records_one_change(world, monkeypatch):
    seeded = seed(world.as_)
    calls: list[tuple[Any, ...]] = []

    async def record(workspace_id, action, resource_type, resource_id, summary="", **kw):
        calls.append((workspace_id, action, resource_type, resource_id))

    monkeypatch.setattr(routes, "record_activity", record)
    ada = world.as_("ada")
    task = f"{seeded.project}/{seeded.task}"
    other = f"{seeded.project}/{seeded.other}"
    expected: list[tuple[tuple[str, str, dict[str, Any]], tuple[str, str, str]]] = [
        (WRITES[4], ("updated", WORK_TASK, task)),
        (WRITES[10], ("updated", WORK_TASK, task)),
        (WRITES[11], ("updated", WORK_TASK, task)),
        (WRITES[13], ("updated", WORK_TASK, task)),
        (WRITES[12], ("updated", WORK_TASK, task)),
        (WRITES[7], ("updated", WORK_TASK, task)),
        (WRITES[8], ("updated", WORK_TASK, task)),
        (WRITES[9], ("updated", WORK_TASK, task)),
        (
            ("POST", "/tasks/{other_id}/move", {"json": {"stage": "ready"}}),
            ("updated", WORK_TASK, other),
        ),
        (
            ("POST", "/tasks/{other_id}/runs", {"json": {"agent": "scoping"}}),
            ("run", WORK_TASK, other),
        ),
        (
            ("POST", "/tasks/{other_id}/move", {"json": {"stage": "qa"}}),
            ("updated", WORK_TASK, other),
        ),
        (WRITES[1], ("updated", WORK_PROJECT, str(seeded.project))),
        (WRITES[18], ("updated", WORK_WORKFLOW, str(seeded.workflow))),
        (WRITES[-1], ("updated", WORK_TASK, task)),  # removes the seeded file
        (WRITES[5], ("deleted", WORK_TASK, task)),
    ]
    ids = _ids(seeded)
    for write, change in expected:
        before = len(calls)
        answer = _write(ada, write, ids)
        assert answer.status_code < 300, (write[:2], answer.text)
        assert calls[before:] == [("ws-1", *change)], write[:2]

    made = _write(ada, WRITES[3], ids).json()
    assert calls[-1] == ("ws-1", "created", WORK_TASK, f"{seeded.project}/{made['id']}")
    project = _write(ada, WRITES[0], ids).json()
    assert calls[-1] == ("ws-1", "created", WORK_PROJECT, str(project["id"]))
    workflow = _write(ada, WRITES[16], ids).json()
    assert calls[-1] == ("ws-1", "created", WORK_WORKFLOW, str(workflow["id"]))
    deleted = ada.delete(f"/workspaces/ws-1/workflows/{workflow['id']}")
    assert deleted.status_code == 204
    assert calls[-1] == ("ws-1", "deleted", WORK_WORKFLOW, str(workflow["id"]))
    assert ada.delete(f"/projects/{project['id']}").status_code == 204
    assert calls[-1] == ("ws-1", "deleted", WORK_PROJECT, str(project["id"]))
    # A refused write records nothing.
    before = len(calls)
    assert world.as_("max").post(f"/tasks/{made['id']}/approve").status_code in (403, 422)
    assert len(calls) == before


def test_a_change_is_recorded_with_the_resources_name(world):
    seeded = seed(world.as_)
    page = asyncio.run(world.changes.page("ada", "ws-1", resource_type=WORK_TASK))
    created = [e for e in page.entries if e.action == "created"]
    assert {e.label for e in created} == {"Fix the login", "Write the spec"}
    assert {e.resource_id for e in created} == {
        f"{seeded.project}/{seeded.task}",
        f"{seeded.project}/{seeded.other}",
    }


def test_the_activity_shows_a_work_change_to_who_may_read_it(world):
    seeded = seed(world.as_)
    theirs = seed(world.as_, "ws-2", "carol")
    gone = world.as_("ada").post("/workspaces/ws-1/projects", json={"name": "old"}).json()["id"]
    assert world.as_("ada").delete(f"/projects/{gone}").status_code == 204
    access = IamReadAccess()

    def readable(user: str, resource_type: str, ids: set[str], workspace: str = "ws-1"):
        return asyncio.run(access.readable(user, workspace, resource_type, ids))

    projects = {str(seeded.project), str(gone), str(theirs.project), "abc", "*"}
    tasks = {
        f"{seeded.project}/{seeded.task}",
        f"{theirs.project}/{theirs.task}",
        f"{seeded.project}/x",
        str(seeded.task),
    }
    workflows = {str(seeded.workflow), "-"}
    for user in ("vera", "max", "ada"):
        # A project of ws-2 recorded in ws-1, or an id that is not one, gives nothing; a
        # deleted project's changes stay readable.
        assert readable(user, WORK_PROJECT, projects) == {str(seeded.project), str(gone)}
        assert readable(user, WORK_TASK, tasks) == {f"{seeded.project}/{seeded.task}"}
        assert readable(user, WORK_WORKFLOW, workflows) == {str(seeded.workflow)}
    # Without the feature, or in another workspace, nothing.
    for user in (WITHOUT_FEATURE, "carol"):
        assert readable(user, WORK_PROJECT, projects) == set()
        assert readable(user, WORK_TASK, tasks) == set()
        assert readable(user, WORK_WORKFLOW, workflows) == set()
    # Carol reads ws-2's.
    assert readable("carol", WORK_TASK, {f"{theirs.project}/{theirs.task}"}, "ws-2") == {
        f"{theirs.project}/{theirs.task}"
    }
    # A reader denied the board's list sees no task change, and still the project's.
    one = world.nexus.workspace("org-1", "ws-1")
    world.nexus.deny("mia", ["work:ListTasks"], ["${scope}/*"], one)
    assert readable("mia", WORK_TASK, tasks) == set()
    assert readable("mia", WORK_PROJECT, projects) == {str(seeded.project), str(gone)}


# -- OpenAPI -------------------------------------------------------------------------


def test_the_routes_have_typed_request_and_response_models(world):
    schema = build_app(world.nexus, world.service).openapi()
    paths = schema["paths"]

    def ref(node: dict[str, Any]) -> str:
        schema = node["content"]["application/json"]["schema"]
        # An optional body is "the model or null".
        found = schema.get("$ref") or next(s["$ref"] for s in schema["anyOf"] if "$ref" in s)
        return found.rsplit("/", 1)[-1]

    work = "/api/work"
    assert (
        ref(paths[f"{work}/tasks/{{task_id}}"]["get"]["responses"]["200"]) == "TaskDetailResponse"
    )
    assert ref(paths[f"{work}/tasks/{{task_id}}"]["patch"]["requestBody"]) == "TaskChangesRequest"
    assert ref(paths[f"{work}/tasks/{{task_id}}/move"]["post"]["requestBody"]) == "MoveRequest"
    assert ref(paths[f"{work}/workspaces/{{workspace_id}}/board"]["get"]["responses"]["200"]) == (
        "BoardResponse"
    )
    created = paths[f"{work}/projects/{{project_id}}/tasks"]["post"]
    assert ref(created["requestBody"]) == "NewTaskRequest"
    assert ref(created["responses"]["201"]) == "TaskResponse"
    upload = paths[f"{work}/tasks/{{task_id}}/files"]["post"]
    assert "application/octet-stream" in upload["requestBody"]["content"]
    assert ref(upload["responses"]["201"]) == "FileResponse"
    assert ref(upload["responses"]["413"]) == "ErrorResponse"
    removal = paths[f"{work}/tasks/{{task_id}}/files/{{file_id}}"]["delete"]
    assert ref(removal["responses"]["200"]) == "FileResponse"
    workflow = paths[f"{work}/workspaces/{{workspace_id}}/workflows/{{workflow_id}}"]
    assert ref(workflow["put"]["requestBody"]) == "WorkflowChangesRequest"
    assert ref(workflow["put"]["responses"]["409"]) == "ErrorResponse"
    task_changes = paths[f"{work}/tasks/{{task_id}}/changes"]["get"]
    assert ref(task_changes["responses"]["200"]) == "ChangesResponse"
    assert ref(paths[f"{work}/tasks/{{task_id}}/rounds"]["get"]["responses"]["200"]) == "RoundList"
    sent_back = paths[f"{work}/tasks/{{task_id}}/send-back"]["post"]
    assert ref(sent_back["requestBody"]) == "SendBackRequest"
    assert ref(sent_back["responses"]["200"]) == "SentBackResponse"
    # A 422 is the work service's (an object) or FastAPI's own (a list of faults).
    assert ref(created["responses"]["422"]) == "ErrorResponse"
    detail = schema["components"]["schemas"]["ErrorResponse"]["properties"]["detail"]["anyOf"]
    lists = [d for d in detail if d.get("type") == "array"]
    assert lists and lists[0]["items"]["$ref"].endswith("/ValidationIssue")
    assert {"$ref": "#/components/schemas/ErrorDetail"} in detail
    # Every answer with a body has a model, but the file's bytes and a run's events;
    # every body a model or bytes.
    events = paths[f"{work}/tasks/{{task_id}}/runs/{{run_id}}/events"]["get"]
    assert "text/event-stream" in events["responses"]["200"]["content"]
    for path, operations in paths.items():
        for method, operation in operations.items():
            ok = next(code for code in operation["responses"] if code.startswith("2"))
            # The board's live changes are a stream; a task's changes (its diff) are a model.
            if path.endswith("/events") or path == f"{work}/workspaces/{{workspace_id}}/changes":
                assert list(operation["responses"][ok]["content"]) == ["text/event-stream"]
            elif ok != "204" and not path.endswith("/files/{file_id}"):
                assert ref(operation["responses"][ok]), (method, path)
            body = operation.get("requestBody")
            if body is not None and not path.endswith("/files"):
                assert ref(body), (method, path)

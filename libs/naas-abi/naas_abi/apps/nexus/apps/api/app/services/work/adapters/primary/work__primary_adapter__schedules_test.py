"""The schedule routes, through the real router, a real IAM and the core work service on
the document store (SQLite, and PostgreSQL with ``DOCUMENT_TEST_POSTGRES_DSN``).

The people and workspaces are those of ``services/work/testing.py``: in ``ws-1``,
``vera`` a Viewer, ``max`` and ``mia`` Members, ``ada`` an admin, ``dave`` without the
feature ``work``; ``carol`` an admin of ``ws-2``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any, get_args

import pytest
from fastapi.routing import APIRoute
from naas_abi.apps.nexus.apps.api.app.services.iam import access_levels
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary import (
    work__primary_adapter__schedules as schedule_routes,
)
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary.work__primary_adapter__models import (  # noqa: E501
    ClearableField,
)
from naas_abi.apps.nexus.apps.api.app.services.work.handlers import router as work_router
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
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.port import WORK_SCHEDULE
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.service import (
    WorkspaceActivityService,
)
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.object_storage.adapters.secondary.ObjectStorageSecondaryAdapterFS import (  # noqa: E501
    ObjectStorageSecondaryAdapterFS,
)
from naas_abi_core.services.object_storage.ObjectStorageService import ObjectStorageService
from naas_abi_core.services.work.board.domain.files import MAX_FILE_SIZE
from naas_abi_core.services.work.WorkPorts import (
    CLEARABLE_SCHEDULE_FIELDS,
    WorkUnavailable,
)
from naas_abi_core.services.work.WorkService import MAX_PREVIEW, WorkService

NIGHTLY = {"title": "Nightly checks", "cron": "0 3 * * *", "timezone": "Europe/Paris"}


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
    other_project: int  # of the same workspace
    schedule: int
    file: int
    version: int
    owner: str  # its owner: the admin who made it


def seed(as_: Clients, workspace: str = "ws-1", admin: str = "ada") -> Seeded:
    who = as_(admin)
    project = who.post(f"/workspaces/{workspace}/projects", json={"name": "web"})
    assert project.status_code == 201, project.text
    other = who.post(f"/workspaces/{workspace}/projects", json={"name": "api"})
    pid, oid = project.json()["id"], other.json()["id"]
    made = who.post(f"/projects/{pid}/schedules", json=NIGHTLY)
    assert made.status_code == 201, made.text
    sid = made.json()["id"]
    added = who.post(
        f"/schedules/{sid}/files",
        params={"name": "brief.md"},
        content=b"# Brief",
        headers={"Content-Type": "text/markdown"},
    )
    assert added.status_code == 201, added.text
    schedule = who.get(f"/schedules/{sid}").json()
    return Seeded(pid, oid, sid, added.json()["id"], schedule["version"], schedule["owner_id"])


# Every route, as a write (method, path, request) or a read (path).
WRITES: list[tuple[str, str, dict[str, Any]]] = [
    ("POST", "/projects/{project_id}/schedules", {"json": NIGHTLY}),
    ("PATCH", "/schedules/{schedule_id}", {"json": {"description": "Each night."}}),
    ("POST", "/schedules/{schedule_id}/pause", {}),
    ("POST", "/schedules/{schedule_id}/resume", {}),
    ("POST", "/schedules/{schedule_id}/run", {}),
    ("POST", "/schedules/{schedule_id}/owner", {"json": {"owner_id": "{owner}"}}),
    (
        "POST",
        "/schedules/{schedule_id}/files",
        {"params": {"name": "notes.md"}, "content": b"# Notes"},
    ),
    ("DELETE", "/schedules/{schedule_id}/files/{file_id}", {}),
    ("DELETE", "/schedules/{schedule_id}", {}),
]
READS: list[str] = [
    "/workspaces/{workspace_id}/schedules",
    "/workspaces/{workspace_id}/schedules/preview",
    "/projects/{project_id}/schedules",
    "/schedules/{schedule_id}",
    "/schedules/{schedule_id}/files/{file_id}",
]
PREVIEW = {"cron": "0 3 * * 1-5", "timezone": "Europe/Paris"}


def _ids(seeded: Seeded, workspace: str = "ws-1") -> dict[str, Any]:
    return {
        "workspace_id": workspace,
        "project_id": seeded.project,
        "schedule_id": seeded.schedule,
        "file_id": seeded.file,
        "owner": seeded.owner,
    }


def _fill(value: Any, ids: dict[str, Any]) -> Any:
    if isinstance(value, str):
        return value.format(**ids)
    if isinstance(value, dict):
        return {k: _fill(v, ids) for k, v in value.items()}
    return value


def _write(who: Any, write: tuple[str, str, dict[str, Any]], ids: dict[str, Any]) -> Any:
    method, path, kwargs = write
    return who.request(method, _fill(path, ids), **_fill(kwargs, ids))


def _read(who: Any, path: str, ids: dict[str, Any]) -> Any:
    params = PREVIEW if path.endswith("/preview") else None
    return who.get(_fill(path, ids), params=params)


def test_the_tables_name_every_schedule_route():
    found = {
        (method, route.path)
        for route in schedule_routes.router.routes
        if isinstance(route, APIRoute)
        for method in route.methods
    }
    assert found == {(m, p) for m, p, _ in WRITES} | {("GET", p) for p in READS}


def test_the_work_routes_include_the_schedules():
    paths = {route.path for route in work_router.routes if isinstance(route, APIRoute)}
    assert {p for _, p, _ in WRITES} | set(READS) <= paths
    assert "/tasks/{task_id}" in paths


def test_the_route_limits_are_the_services():
    assert set(get_args(ClearableField)) == set(CLEARABLE_SCHEDULE_FIELDS)
    assert schedule_routes.MAX_PREVIEW == MAX_PREVIEW


# -- each operation ------------------------------------------------------------------


@pytest.mark.parametrize("world", ["sqlite", "postgresql"], indirect=True)
def test_schedules_through_the_routes(world):
    ada, vera = world.as_("ada"), world.as_("vera")
    pid = ada.post("/workspaces/ws-1/projects", json={"name": "web"}).json()["id"]

    made = ada.post(
        f"/projects/{pid}/schedules",
        json={**NIGHTLY, "description": "Run the checks.", "links": ["https://example.com/a"]},
    )
    assert made.status_code == 201, made.text
    schedule = made.json()
    sid = schedule["id"]
    assert (schedule["project_id"], schedule["workspace_id"]) == (pid, "ws-1")
    assert schedule["owner_id"] == world.nexus.principal("ada")
    assert schedule["paused"] is False and schedule["next_run"] is not None
    assert schedule["last_run"] is None and schedule["files"] == []

    # A Viewer lists them, of the workspace and of the project, and reads one.
    assert [s["id"] for s in vera.get("/workspaces/ws-1/schedules").json()["items"]] == [sid]
    assert [s["id"] for s in vera.get(f"/projects/{pid}/schedules").json()["items"]] == [sid]
    assert vera.get(f"/schedules/{sid}").json()["title"] == "Nightly checks"

    # A preview: the next due times, oldest first.
    preview = vera.get("/workspaces/ws-1/schedules/preview", params={**PREVIEW, "count": 5})
    assert preview.status_code == 200, preview.text
    due = [datetime.fromisoformat(d) for d in preview.json()["due"]]
    assert len(due) == 5 and due == sorted(due)
    assert all(d.weekday() < 5 for d in due)

    # A change, then one from a stale version: refused, with the stored version.
    edited = ada.patch(
        f"/schedules/{sid}",
        json={"title": "Weekday checks", "cron": "0 3 * * 1-5", "version": schedule["version"]},
    )
    assert edited.status_code == 200, edited.text
    assert (edited.json()["title"], edited.json()["cron"]) == ("Weekday checks", "0 3 * * 1-5")
    stale = ada.patch(f"/schedules/{sid}", json={"title": "Old", "version": schedule["version"]})
    assert stale.status_code == 409, stale.text
    assert stale.json()["detail"]["code"] == "CONFLICT"
    assert stale.json()["detail"]["version"] == edited.json()["version"]
    with_stage = ada.patch(f"/schedules/{sid}", json={"stage": "ready"})
    assert with_stage.status_code == 200 and with_stage.json()["stage"] == "ready"
    # An empty stage is the workflow's first column, as at the create.
    cleared = ada.patch(f"/schedules/{sid}", json={"clear": ["stage"]})
    assert cleared.status_code == 200 and cleared.json()["stage"] == schedule["stage"]

    # Pause and resume.
    paused = ada.post(f"/schedules/{sid}/pause")
    assert paused.status_code == 200, paused.text
    assert paused.json()["paused"] is True and paused.json()["next_run"] is None
    resumed = ada.post(f"/schedules/{sid}/resume")
    assert resumed.status_code == 200 and resumed.json()["paused"] is False

    # Run now: a task of its owner on the board; again while it is open, busy.
    ran = ada.post(f"/schedules/{sid}/run")
    assert ran.status_code == 200, ran.text
    task_id = ran.json()["latest_task"]
    assert task_id is not None and ran.json()["last_run"]["task_id"] == task_id
    task = vera.get(f"/tasks/{task_id}").json()["task"]
    assert task["project_id"] == pid and task["title"].startswith("Weekday checks")
    assert task["owner_id"] == world.nexus.principal("ada")
    busy = ada.post(f"/schedules/{sid}/run")
    assert busy.status_code == 409, busy.text
    assert busy.json()["detail"]["code"] == "BUSY"
    assert busy.json()["detail"]["task_id"] == task_id

    # Files: add, read (as a Viewer), remove.
    added = ada.post(
        f"/schedules/{sid}/files",
        params={"name": "brief.md"},
        content=b"# Brief",
        headers={"Content-Type": "text/markdown; charset=utf-8"},
    )
    assert added.status_code == 201, added.text
    file = added.json()
    assert (file["name"], file["content_type"], file["size"]) == ("brief.md", "text/markdown", 7)
    assert [f["id"] for f in ada.get(f"/schedules/{sid}").json()["files"]] == [file["id"]]
    read = vera.get(f"/schedules/{sid}/files/{file['id']}")
    assert read.status_code == 200 and read.content == b"# Brief"
    assert read.headers["content-length"] == "7"
    assert ada.delete(f"/schedules/{sid}/files/{file['id']}").status_code == 204
    assert ada.get(f"/schedules/{sid}").json()["files"] == []
    assert vera.get(f"/schedules/{sid}/files/{file['id']}").status_code == 404

    # A hand over to a Member, who works on the project; not to a Viewer.
    handed = ada.post(f"/schedules/{sid}/owner", json={"owner_id": world.nexus.principal("max")})
    assert handed.status_code == 200, handed.text
    assert handed.json()["owner_id"] == world.nexus.principal("max")
    refused = ada.post(f"/schedules/{sid}/owner", json={"owner_id": world.nexus.principal("vera")})
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "INVALID"

    # Delete: it is gone, the task it made stays.
    assert ada.delete(f"/schedules/{sid}").status_code == 204
    assert ada.get(f"/schedules/{sid}").status_code == 404
    assert vera.get("/workspaces/ws-1/schedules").json()["items"] == []
    assert vera.get(f"/tasks/{task_id}").status_code == 200


def test_a_move_to_another_project_of_the_workspace(world):
    seeded = seed(world.as_)
    ada = world.as_("ada")
    moved = ada.patch(f"/schedules/{seeded.schedule}", json={"project_id": seeded.other_project})
    assert moved.status_code == 200, moved.text
    assert moved.json()["project_id"] == seeded.other_project
    listed = ada.get(f"/projects/{seeded.other_project}/schedules").json()["items"]
    assert [s["id"] for s in listed] == [seeded.schedule]
    assert ada.get(f"/projects/{seeded.project}/schedules").json()["items"] == []


def test_a_move_to_a_project_where_the_caller_may_not_create_a_schedule_is_refused(world):
    seeded = seed(world.as_)
    one = world.nexus.workspace("org-1", "ws-1")
    world.nexus.deny(
        "ada",
        ["work:CreateSchedule"],
        [f"${{scope}}/work:project/{seeded.other_project}/*"],
        one,
    )
    ada = world.as_("ada")
    refused = ada.patch(f"/schedules/{seeded.schedule}", json={"project_id": seeded.other_project})
    assert refused.status_code == 403, refused.text
    assert ada.get(f"/schedules/{seeded.schedule}").json()["project_id"] == seeded.project
    # A create there is refused too; in its own project, a change is still made.
    made = ada.post(f"/projects/{seeded.other_project}/schedules", json=NIGHTLY)
    assert made.status_code == 403
    assert ada.patch(f"/schedules/{seeded.schedule}", json={"title": "Kept"}).status_code == 200


# -- who may do what -----------------------------------------------------------------


def test_a_viewer_and_a_member_list_and_read_and_may_not_write(world):
    seeded = seed(world.as_)
    ids = _ids(seeded)
    for person in ("vera", "max"):
        who = world.as_(person)
        for path in READS:
            answer = _read(who, path, ids)
            assert answer.status_code == 200, (person, path, answer.text)
        for write in WRITES:
            answer = _write(who, write, ids)
            assert answer.status_code == 403, (person, write[:2], answer.text)
    # Nothing changed.
    stored = world.as_("ada").get(f"/schedules/{seeded.schedule}").json()
    assert (stored["version"], len(stored["files"])) == (seeded.version, 1)


def test_a_read_cap_on_access_services_refuses_every_write_and_allows_every_read(tmp_path):
    """``service:work`` at ``read`` in "<W> access", as Access › Services saves it: each
    schedule write is a 403 for everyone, its admin too; each read is a 200."""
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
            # Without the cap, the admin writes.
            assert as_("ada").post(f"/schedules/{seeded.schedule}/pause").status_code == 200
            assert as_("ada").post(f"/schedules/{seeded.schedule}/resume").status_code == 200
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
                    answer = _read(who, path, ids)
                    assert answer.status_code == 200, (person, path, answer.text)
        finally:
            as_.close()


def test_an_id_of_another_workspace_is_not_found_or_refused(world):
    ours = seed(world.as_)
    theirs = seed(world.as_, "ws-2", "carol")
    carol, ada = world.as_("carol"), world.as_("ada")

    # Carol, an admin of ws-2, reaches nothing of ws-1 by its ids.
    for path in READS:
        answer = _read(carol, path, _ids(ours))
        assert answer.status_code in (403, 404), (path, answer.text)
    for write in WRITES:
        answer = _write(carol, write, _ids(ours))
        assert answer.status_code in (403, 404), (write[:2], answer.text)
    # Nor does Ada, an admin of ws-1, reach ws-2's.
    for path in READS:
        assert _read(ada, path, _ids(theirs, "ws-2")).status_code in (403, 404), path
    for write in WRITES:
        answer = _write(ada, write, _ids(theirs, "ws-2"))
        assert answer.status_code in (403, 404), (write[:2], answer.text)

    # A file of another workspace's schedule, through a schedule of one's own: not found.
    assert ada.get(f"/schedules/{ours.schedule}/files/{theirs.file}").status_code == 404
    assert ada.delete(f"/schedules/{ours.schedule}/files/{theirs.file}").status_code == 404
    # A move to a project of another workspace is not found, both ways, as a project that
    # does not exist: it tells nothing of the other workspace.
    to_theirs = ada.patch(f"/schedules/{ours.schedule}", json={"project_id": theirs.project})
    assert to_theirs.status_code == 404, to_theirs.text
    to_ours = carol.patch(f"/schedules/{theirs.schedule}", json={"project_id": ours.project})
    assert to_ours.status_code == 404, to_ours.text
    to_none = ada.patch(f"/schedules/{ours.schedule}", json={"project_id": 999_999})
    assert to_none.status_code == 404, to_none.text
    assert to_theirs.json() == to_none.json()
    # Nor does a preview for a project of another workspace tell anything.
    for project in (theirs.project, 999_999):
        preview = ada.get(
            "/workspaces/ws-1/schedules/preview", params={**PREVIEW, "project_id": project}
        )
        assert preview.status_code == 404, preview.text
    # A hand over to someone of another workspace is refused.
    away = ada.post(
        f"/schedules/{ours.schedule}/owner", json={"owner_id": world.nexus.principal("carol")}
    )
    assert away.status_code == 422, away.text
    # The data of both is unchanged.
    for who, seeded in ((ada, ours), (carol, theirs)):
        stored = who.get(f"/schedules/{seeded.schedule}").json()
        assert (stored["project_id"], stored["owner_id"], stored["version"]) == (
            seeded.project,
            seeded.owner,
            seeded.version,
        )
        assert [f["id"] for f in stored["files"]] == [seeded.file]


def test_a_body_names_no_workspace_or_owner(world):
    seeded = seed(world.as_)
    ada = world.as_("ada")
    forged = [
        ("POST", f"/projects/{seeded.project}/schedules", {**NIGHTLY, "owner_id": "max"}),
        ("POST", f"/projects/{seeded.project}/schedules", {**NIGHTLY, "workspace_id": "ws-2"}),
        ("POST", f"/projects/{seeded.project}/schedules", {**NIGHTLY, "project_id": 1}),
        ("PATCH", f"/schedules/{seeded.schedule}", {"owner_id": "max"}),
        ("PATCH", f"/schedules/{seeded.schedule}", {"workspace_id": "ws-2"}),
        ("POST", f"/schedules/{seeded.schedule}/owner", {"owner_id": "x", "project_id": 1}),
    ]
    for method, path, body in forged:
        answer = ada.request(method, path, json=body)
        assert answer.status_code == 422, (path, body, answer.text)
        assert isinstance(answer.json()["detail"], list)
    # The owner of a new schedule is the caller.
    made = ada.post(f"/projects/{seeded.project}/schedules", json=NIGHTLY).json()
    assert made["owner_id"] == world.nexus.principal("ada")


def test_with_the_feature_off_every_route_is_not_found(world):
    seeded = seed(world.as_)
    dave = world.as_(WITHOUT_FEATURE)
    for path in READS:
        answer = _read(dave, path, _ids(seeded))
        assert answer.status_code == 404, (path, answer.text)
    for write in WRITES:
        answer = _write(dave, write, _ids(seeded))
        assert answer.status_code == 404, (write[:2], answer.text)
    # And for everyone when the engine has no work service, or one without schedules.
    for service in (None, _Refusing(WorkUnavailable("not now"), schedules=False)):
        off = Clients(build_app(world.nexus, service))
        try:
            assert off("ada").get("/workspaces/ws-1/schedules").status_code == 404
            assert off("ada").get(f"/schedules/{seeded.schedule}").status_code == 404
            assert off("ada").post(f"/schedules/{seeded.schedule}/run").status_code == 404
        finally:
            off.close()


def test_an_unknown_id_is_not_found(world):
    seed(world.as_)
    ada = world.as_("ada")
    assert ada.get("/workspaces/nowhere/schedules").status_code == 404
    assert ada.get("/projects/999999/schedules").status_code == 404
    assert ada.post("/projects/999999/schedules", json=NIGHTLY).status_code == 404
    assert ada.get("/schedules/999999").status_code == 404
    assert ada.post("/schedules/999999/run").status_code == 404
    assert ada.get("/schedules/abc").status_code == 422


# -- errors --------------------------------------------------------------------------


class _Refusing:
    """A ``Work`` whose schedules' list raises ``error``; with ``schedules=False``, a
    ``Work`` without the schedules' operations (a client of an older service)."""

    def __init__(self, error: Exception, *, schedules: bool = True) -> None:
        self.error = error
        if schedules:
            self.list_schedules = self._refuse

    def _refuse(self, *args: Any) -> Any:
        raise self.error


def test_an_unavailable_service_is_a_503_to_retry(world):
    unavailable = Clients(build_app(world.nexus, _Refusing(WorkUnavailable("not now"))))
    try:
        answer = unavailable("ada").get("/workspaces/ws-1/schedules")
        assert answer.status_code == 503
        assert answer.headers["retry-after"] == "1"
        assert answer.json()["detail"]["code"] == "UNAVAILABLE"
    finally:
        unavailable.close()


def test_a_bad_cron_zone_or_title_is_a_422_on_its_field(world):
    seeded = seed(world.as_)
    ada = world.as_("ada")
    bad = [
        ({**NIGHTLY, "cron": "0 3 * *"}, "cron"),
        ({**NIGHTLY, "cron": "61 3 * * *"}, "cron"),
        ({**NIGHTLY, "cron": "0 0 30 2 *"}, "cron"),  # never due
        ({**NIGHTLY, "timezone": "Mars/Olympus"}, "timezone"),
        ({**NIGHTLY, "title": "   "}, "title"),
    ]
    for body, field in bad:
        made = ada.post(f"/projects/{seeded.project}/schedules", json=body)
        assert made.status_code == 422, (body, made.text)
        detail = made.json()["detail"]
        assert (detail["code"], detail["field"]) == ("INVALID", field), detail
        assert detail["message"]
        changed = ada.patch(f"/schedules/{seeded.schedule}", json={field: body[field]})
        assert changed.status_code == 422, (field, changed.text)
        assert changed.json()["detail"]["field"] == field
    for params, field in (
        ({**PREVIEW, "cron": "every day"}, "cron"),
        ({**PREVIEW, "timezone": "Nowhere"}, "timezone"),
    ):
        preview = world.as_("vera").get("/workspaces/ws-1/schedules/preview", params=params)
        assert preview.status_code == 422, preview.text
        assert preview.json()["detail"]["field"] == field
    # A count past the limit is FastAPI's own 422; the rules the route does not read are
    # the service's, with no field.
    too_many = ada.get(
        "/workspaces/ws-1/schedules/preview",
        params={**PREVIEW, "count": schedule_routes.MAX_PREVIEW + 1},
    )
    assert too_many.status_code == 422 and isinstance(too_many.json()["detail"], list)
    named = ada.post(
        f"/projects/{seeded.project}/schedules",
        json={**NIGHTLY, "new_branch": True, "target": "main"},
    )
    assert named.status_code == 422, named.text
    assert named.json()["detail"]["code"] == "INVALID"
    assert "field" not in named.json()["detail"]
    # Nothing was made or changed.
    assert len(ada.get("/workspaces/ws-1/schedules").json()["items"]) == 1
    assert ada.get(f"/schedules/{seeded.schedule}").json()["version"] == seeded.version


def test_a_caller_who_may_not_add_a_file_is_refused_before_the_upload_is_read(world):
    seeded = seed(world.as_)
    vera = world.as_("vera")
    answer = vera.post(
        f"/schedules/{seeded.schedule}/files",
        params={"name": "big.bin"},
        content=b"x" * (MAX_FILE_SIZE + 1),
    )
    assert answer.status_code == 403, answer.text


def test_a_file_over_25_mb_is_refused_before_it_is_stored(world):
    seeded = seed(world.as_)
    ada = world.as_("ada")
    files = f"/schedules/{seeded.schedule}/files"
    too_large = ada.post(files, params={"name": "big.bin"}, content=b"x" * (MAX_FILE_SIZE + 1))
    assert too_large.status_code == 413
    assert too_large.json()["detail"]["code"] == "TOO_LARGE"

    def pieces() -> Iterator[bytes]:  # no Content-Length: the stream is cut while it is read
        for _ in range(26):
            yield b"x" * (1024 * 1024)

    assert ada.post(files, params={"name": "big.bin"}, content=pieces()).status_code == 413
    exactly = ada.post(files, params={"name": "max.bin"}, content=b"x" * MAX_FILE_SIZE)
    assert exactly.status_code == 201, exactly.text
    names = [f["name"] for f in ada.get(f"/schedules/{seeded.schedule}").json()["files"]]
    assert "big.bin" not in names and "max.bin" in names
    read = ada.get(f"{files}/{exactly.json()['id']}")
    assert len(read.content) == MAX_FILE_SIZE
    assert read.headers["content-type"] == "application/octet-stream"


# -- workspace activity --------------------------------------------------------------


def test_each_write_route_records_one_change(world, monkeypatch):
    seeded = seed(world.as_)
    calls: list[tuple[Any, ...]] = []

    async def record(workspace_id, action, resource_type, resource_id, summary="", **kw):
        calls.append((workspace_id, action, resource_type, resource_id, summary))

    monkeypatch.setattr(schedule_routes, "record_activity", record)
    ada = world.as_("ada")
    ids = _ids(seeded)
    here = f"{seeded.project}/{seeded.schedule}"
    expected: list[tuple[tuple[str, str, dict[str, Any]], tuple[str, str, str]]] = [
        (WRITES[1], ("updated", WORK_SCHEDULE, here)),
        (WRITES[2], ("paused", WORK_SCHEDULE, here)),
        (WRITES[3], ("resumed", WORK_SCHEDULE, here)),
        (WRITES[4], ("run", WORK_SCHEDULE, here)),
        (WRITES[5], ("updated", WORK_SCHEDULE, here)),
        (WRITES[6], ("updated", WORK_SCHEDULE, here)),
        (WRITES[7], ("updated", WORK_SCHEDULE, here)),
        (
            ("PATCH", "/schedules/{schedule_id}", {"json": {"project_id": seeded.other_project}}),
            ("updated", WORK_SCHEDULE, f"{seeded.other_project}/{seeded.schedule}"),
        ),
        (WRITES[8], ("deleted", WORK_SCHEDULE, f"{seeded.other_project}/{seeded.schedule}")),
    ]
    for write, change in expected:
        before = len(calls)
        answer = _write(ada, write, ids)
        assert answer.status_code < 300, (write[:2], answer.text)
        assert [c[:4] for c in calls[before:]] == [("ws-1", *change)], write[:2]
    summaries = [c[4] for c in calls]
    assert summaries[3].startswith("Ran now: created #")
    assert summaries[5] == "Added the file notes.md"
    assert summaries[6] == "Removed the file brief.md"
    assert summaries[7] == "Moved to another project"

    made = _write(ada, WRITES[0], ids).json()
    assert calls[-1][:4] == ("ws-1", "created", WORK_SCHEDULE, f"{seeded.project}/{made['id']}")
    # A refused write records nothing.
    before = len(calls)
    assert world.as_("max").post(f"/schedules/{made['id']}/pause").status_code == 403
    assert ada.post(f"/schedules/{made['id']}/run").status_code == 200
    assert ada.post(f"/schedules/{made['id']}/run").status_code == 409
    assert len(calls) == before + 1


def test_a_change_is_recorded_with_the_schedules_title(world):
    seeded = seed(world.as_)
    page = asyncio.run(world.changes.page("ada", "ws-1", resource_type=WORK_SCHEDULE))
    created = [e for e in page.entries if e.action == "created"]
    assert [(e.resource_id, e.label) for e in created] == [
        (f"{seeded.project}/{seeded.schedule}", "Nightly checks")
    ]


def test_the_activity_shows_a_schedule_change_to_who_may_read_it(world):
    seeded = seed(world.as_)
    theirs = seed(world.as_, "ws-2", "carol")
    access = IamReadAccess()

    def readable(user: str, ids: set[str], workspace: str = "ws-1") -> set[str]:
        return asyncio.run(access.readable(user, workspace, WORK_SCHEDULE, ids))

    ours = f"{seeded.project}/{seeded.schedule}"
    schedules = {
        ours,
        f"{theirs.project}/{theirs.schedule}",
        f"{seeded.project}/x",
        str(seeded.schedule),
    }
    for user in ("vera", "max", "ada"):
        # A schedule of ws-2 recorded in ws-1, or an id that is not one, gives nothing.
        assert readable(user, schedules) == {ours}
    for user in (WITHOUT_FEATURE, "carol"):
        assert readable(user, schedules) == set()
    assert readable("carol", {f"{theirs.project}/{theirs.schedule}"}, "ws-2") == {
        f"{theirs.project}/{theirs.schedule}"
    }
    # A reader denied the schedule's read sees none of its changes.
    one = world.nexus.workspace("org-1", "ws-1")
    world.nexus.deny("mia", ["work:GetSchedule"], ["${scope}/*"], one)
    assert readable("mia", schedules) == set()
    assert readable("max", schedules) == {ours}


# -- OpenAPI -------------------------------------------------------------------------


def test_the_routes_have_typed_request_and_response_models(world):
    schema = build_app(world.nexus, world.service).openapi()
    paths = schema["paths"]

    def ref(node: dict[str, Any]) -> str:
        found = node["content"]["application/json"]["schema"]["$ref"]
        return found.rsplit("/", 1)[-1]

    work = "/api/work"
    one = paths[f"{work}/schedules/{{schedule_id}}"]
    assert ref(one["get"]["responses"]["200"]) == "ScheduleResponse"
    assert ref(one["patch"]["requestBody"]) == "ScheduleChangesRequest"
    assert ref(one["patch"]["responses"]["409"]) == "ErrorResponse"
    created = paths[f"{work}/projects/{{project_id}}/schedules"]["post"]
    assert ref(created["requestBody"]) == "NewScheduleRequest"
    assert ref(created["responses"]["201"]) == "ScheduleResponse"
    assert ref(created["responses"]["422"]) == "ErrorResponse"
    listed = paths[f"{work}/workspaces/{{workspace_id}}/schedules"]["get"]
    assert ref(listed["responses"]["200"]) == "ScheduleList"
    preview = paths[f"{work}/workspaces/{{workspace_id}}/schedules/preview"]["get"]
    assert ref(preview["responses"]["200"]) == "SchedulePreviewResponse"
    assert {p["name"] for p in preview["parameters"]} >= {"cron", "timezone", "count"}
    owner = paths[f"{work}/schedules/{{schedule_id}}/owner"]["post"]
    assert ref(owner["requestBody"]) == "HandOverRequest"
    run = paths[f"{work}/schedules/{{schedule_id}}/run"]["post"]
    assert ref(run["responses"]["409"]) == "ErrorResponse"
    upload = paths[f"{work}/schedules/{{schedule_id}}/files"]["post"]
    assert "application/octet-stream" in upload["requestBody"]["content"]
    assert ref(upload["responses"]["201"]) == "ScheduleFileResponse"
    assert ref(upload["responses"]["413"]) == "ErrorResponse"
    detail = schema["components"]["schemas"]["ErrorDetail"]["properties"]
    assert {"task_id", "field", "version"} <= set(detail)


# -- a project with schedules, a refused run now, a preview of a project --------------


def test_a_project_with_schedules_is_not_deleted_paused_ones_included(world):
    seeded = seed(world.as_)
    ada = world.as_("ada")
    assert ada.post(f"/schedules/{seeded.schedule}/pause").status_code == 200
    refused = ada.delete(f"/projects/{seeded.project}")
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["code"] == "INVALID"
    assert "schedules" in refused.json()["detail"]["message"]
    stored = ada.get(f"/schedules/{seeded.schedule}")
    assert stored.status_code == 200 and stored.json()["project_id"] == seeded.project
    assert ada.delete(f"/schedules/{seeded.schedule}").status_code == 204
    assert ada.delete(f"/projects/{seeded.project}").status_code == 204
    assert ada.get(f"/projects/{seeded.project}").status_code == 404


def test_a_run_now_the_board_refuses_is_recorded_before_its_422(world, tmp_path, monkeypatch):
    seeded = seed(world.as_)
    calls: list[tuple[Any, ...]] = []

    async def record(workspace_id, action, resource_type, resource_id, summary="", **kw):
        calls.append((workspace_id, action, resource_type, resource_id, summary))

    monkeypatch.setattr(schedule_routes, "record_activity", record)
    # The bytes of its file are gone: the board refuses the run's task.
    objects = ObjectStorageService(ObjectStorageSecondaryAdapterFS(str(tmp_path / "objects")))
    with as_service_account("engine"):
        objects.delete_object(f"work/schedules/{seeded.schedule}", str(seeded.file))
    ada = world.as_("ada")

    refused = ada.post(f"/schedules/{seeded.schedule}/run")

    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["message"] == "brief.md can't be read."
    last_run = ada.get(f"/schedules/{seeded.schedule}").json()["last_run"]
    assert last_run["task_id"] is None
    assert last_run["outcome"] == "failed: brief.md can't be read."
    assert calls == [
        (
            "ws-1",
            "run",
            WORK_SCHEDULE,
            f"{seeded.project}/{seeded.schedule}",
            "Ran now: failed: brief.md can't be read.",
        )
    ]
    # A 422 that made no run (an owner who no longer works on the project) records nothing.
    world.nexus.deny(
        "ada",
        ["work:CreateTask"],
        [f"${{scope}}/work:project/{seeded.project}/*"],
        world.nexus.workspace("org-1", "ws-1"),
    )
    not_theirs = ada.post(f"/schedules/{seeded.schedule}/run")
    assert not_theirs.status_code == 422, not_theirs.text
    assert len(calls) == 1


def test_a_preview_with_a_project_is_checked_on_that_project(world):
    """A person who may list the schedules of a project, and not those of the workspace
    (here: denied on the workspace's own schedules), gets the preview of that project."""
    seeded = seed(world.as_)
    one = world.nexus.workspace("org-1", "ws-1")
    world.nexus.deny("vera", ["work:ListSchedules"], ["${scope}/work:schedule/*"], one)
    vera = world.as_("vera")
    on_workspace = vera.get("/workspaces/ws-1/schedules/preview", params=PREVIEW)
    assert on_workspace.status_code == 403, on_workspace.text
    on_project = vera.get(
        "/workspaces/ws-1/schedules/preview",
        params={**PREVIEW, "project_id": seeded.project, "count": 2},
    )
    assert on_project.status_code == 200, on_project.text
    assert len(on_project.json()["due"]) == 2
    # Denied on the project too: refused there as well.
    world.nexus.deny(
        "vera",
        ["work:ListSchedules"],
        [f"${{scope}}/work:project/{seeded.project}/*"],
        one,
    )
    again = vera.get(
        "/workspaces/ws-1/schedules/preview", params={**PREVIEW, "project_id": seeded.project}
    )
    assert again.status_code == 403, again.text

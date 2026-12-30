"""``allowed``: the caller's ``work:`` actions with each read of a project, a task, a
workflow and a schedule, through the real routes, a real IAM and the core work service (the people
of ``services/work/testing.py``: ``vera`` a viewer, ``max`` a member, ``ada`` an
admin of ``ws-1``).
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from naas_abi.apps.nexus.apps.api.app.services.iam import access_levels
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary import (
    work__primary_adapter__allowed as may,
)
from naas_abi.apps.nexus.apps.api.app.services.work.testing import (
    Clients,
    activity,
    build_app,
    document_root,
    grouped_iam,
    served_work,
    work_iam,
)
from naas_abi_core.engine.call_context import as_service_account

READ_TASK = ["GetTask"]
MEMBER_TASK = [
    "GetTask",
    "UpdateTask",
    "MoveTask",
    "ArchiveTask",
    "AddNote",
    "AddFile",
    "LinkTasks",
    "StartRun",
    "StopRun",
]
ADMIN_TASK = list(may.TASK_ACTIONS)


@dataclass
class Seeded:
    project: int
    task: int
    workflow: int


def seed(as_: Clients) -> Seeded:
    ada = as_("ada")
    made = ada.post("/workspaces/ws-1/projects", json={"name": "web"})
    assert made.status_code == 201, made.text
    pid = made.json()["id"]
    task = ada.post(f"/projects/{pid}/tasks", json={"title": "Fix the login"})
    assert task.status_code == 201, task.text
    standard = next(
        w for w in ada.get("/workspaces/ws-1/workflows").json()["items"] if w["default"]
    )
    return Seeded(pid, task.json()["id"], standard["id"])


@pytest.fixture
def as_(tmp_path) -> Iterator[Clients]:
    with (
        work_iam() as nexus,
        document_root(tmp_path) as root,
        served_work(nexus, root, tmp_path) as service,
        activity(),
    ):
        clients = Clients(build_app(nexus, service))
        try:
            yield clients
        finally:
            clients.close()


def reads(who: Any, seeded: Seeded) -> dict[str, Any]:
    """Every ``allowed`` the reads give ``who``."""
    projects = who.get("/workspaces/ws-1/projects").json()
    project = who.get(f"/projects/{seeded.project}").json()
    board = who.get("/workspaces/ws-1/board").json()
    task = who.get(f"/tasks/{seeded.task}").json()["task"]
    workflows = who.get("/workspaces/ws-1/workflows").json()
    workflow = who.get(f"/workspaces/ws-1/workflows/{seeded.workflow}").json()
    listed = next(w for w in workflows["items"] if w["id"] == seeded.workflow)
    on_board = next(t for t in board["tasks"] if t["id"] == seeded.task)
    assert projects["items"][0]["allowed"] == project["allowed"]
    # The board gives them by project: what the roles give on each of its tasks.
    assert on_board["allowed"] is None
    assert board["allowed"] == {str(seeded.project): task["allowed"]}
    assert listed["allowed"] == workflow["allowed"]
    return {
        "new project": projects["allowed"],
        "project": project["allowed"],
        "task": task["allowed"],
        "new workflow": workflows["allowed"],
        "workflow": workflow["allowed"],
    }


def test_a_viewer_reads_and_may_do_nothing_else(as_):
    seeded = seed(as_)
    assert reads(as_("vera"), seeded) == {
        "new project": [],
        "project": ["GetProject"],
        "task": READ_TASK,
        "new workflow": [],
        "workflow": ["GetWorkflow"],
    }


def test_a_member_makes_and_moves_tasks_and_manages_no_project_or_workflow(as_):
    seeded = seed(as_)
    assert reads(as_("max"), seeded) == {
        "new project": [],
        "project": ["GetProject", "CreateTask"],
        "task": MEMBER_TASK,
        "new workflow": [],
        "workflow": ["GetWorkflow"],
    }


def test_an_admin_may_do_everything(as_):
    seeded = seed(as_)
    assert reads(as_("ada"), seeded) == {
        "new project": ["CreateProject"],
        "project": ["GetProject", "UpdateProject", "DeleteProject", "CreateTask", "CreateSchedule"],
        "task": ADMIN_TASK,
        "new workflow": ["CreateWorkflow"],
        "workflow": ["GetWorkflow", "UpdateWorkflow", "DeleteWorkflow"],
    }


def test_allowed_says_what_the_writes_do(as_):
    """A write that ``allowed`` names succeeds; one it does not name is refused."""
    seeded = seed(as_)
    for person in ("vera", "max", "ada"):
        who = as_(person)
        project = who.get(f"/projects/{seeded.project}").json()["allowed"]
        renamed = who.patch(f"/projects/{seeded.project}", json={"name": f"web {person}"})
        assert (renamed.status_code == 200) == ("UpdateProject" in project), person
        made = who.post(f"/projects/{seeded.project}/tasks", json={"title": person})
        assert (made.status_code == 201) == ("CreateTask" in project), person
        task = who.get(f"/tasks/{seeded.task}").json()["task"]["allowed"]
        noted = who.post(f"/tasks/{seeded.task}/notes", json={"body": "Seen."})
        assert (noted.status_code == 201) == ("AddNote" in task), person
        workflows = who.get("/workspaces/ws-1/workflows").json()["allowed"]
        copied = who.post("/workspaces/ws-1/workflows", json={"name": f"Copy {person}"})
        assert (copied.status_code == 201) == ("CreateWorkflow" in workflows), person


def test_the_board_of_one_project_gives_its_task_actions_with_no_task(as_):
    seeded = seed(as_)
    ada = as_("ada")
    empty = ada.post("/workspaces/ws-1/projects", json={"name": "api"}).json()["id"]
    board = as_("max").get("/workspaces/ws-1/board", params={"project_id": empty}).json()
    assert board["tasks"] == []
    assert board["allowed"] == {str(empty): MEMBER_TASK}
    assert seeded.project != empty


def test_the_answers_of_writes_give_a_task_s_as_null_and_a_project_s_and_a_workflow_s(as_):
    seeded = seed(as_)
    ada = as_("ada")
    made = ada.post(f"/projects/{seeded.project}/tasks", json={"title": "Write the spec"})
    assert made.json()["allowed"] is None
    moved = ada.post(f"/tasks/{seeded.task}/move", json={"stage": "ready"})
    assert moved.status_code == 200, moved.text
    assert moved.json()["allowed"] is None
    renamed = ada.patch(f"/projects/{seeded.project}", json={"name": "site"})
    assert "UpdateProject" in renamed.json()["allowed"]
    created = ada.post("/workspaces/ws-1/workflows", json={"name": "Light"})
    assert created.json()["allowed"] == ["GetWorkflow", "UpdateWorkflow", "DeleteWorkflow"]


def test_a_write_that_is_done_answers_2xx_when_its_allowed_fails(as_, monkeypatch):
    """IAM fails after the write committed: the answer is the write's, with
    ``allowed: []``, never a 5xx that would make the client write it again."""
    seeded = seed(as_)
    ada = as_("ada")

    async def broken(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("IAM is down")

    monkeypatch.setattr(may, "for_projects", broken)
    monkeypatch.setattr(may, "for_workflows", broken)
    made = ada.post("/workspaces/ws-1/projects", json={"name": "api"})
    assert made.status_code == 201, made.text
    assert made.json()["allowed"] == []
    renamed = ada.patch(f"/projects/{seeded.project}", json={"name": "site"})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["allowed"] == []
    created = ada.post("/workspaces/ws-1/workflows", json={"name": "Light"})
    assert created.status_code == 201, created.text
    assert created.json()["allowed"] == []
    wid = created.json()["id"]
    changed = ada.put(
        f"/workspaces/ws-1/workflows/{wid}",
        json={"definition": created.json()["definition"], "version": created.json()["version"]},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["allowed"] == []
    chosen = ada.post(f"/workspaces/ws-1/workflows/{wid}/default")
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["allowed"] == []

    monkeypatch.undo()
    names = [p["name"] for p in ada.get("/workspaces/ws-1/projects").json()["items"]]
    # One project made, not two.
    assert sorted(names) == ["api", "site"]


def test_a_read_cap_on_work_leaves_only_the_reads(tmp_path):
    """``service:work`` at ``read`` in "<W> access": no write action is allowed, its
    admin's neither."""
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
            assert "UpdateProject" in reads(as_("ada"), seeded)["project"]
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
                assert reads(as_(person), seeded) == {
                    "new project": [],
                    "project": ["GetProject"],
                    "task": READ_TASK,
                    "new workflow": [],
                    "workflow": ["GetWorkflow"],
                }, person
        finally:
            as_.close()


@dataclass
class Denied:
    allowed: list[str]


class CountingIam:
    def __init__(self, allowed: set[tuple[str, str]]) -> None:
        self.allowed = allowed
        self.calls: list[tuple[str, int]] = []

    def filter(self, action: str, names: list[str]) -> Any:
        self.calls.append((action, len(names)))

        @dataclass
        class Found:
            allowed: list[str]

        return Found([n for n in names if (action, n) in self.allowed])


def test_one_filter_for_each_action_whatever_the_number_of_items(monkeypatch):
    iam = CountingIam({("work:MoveTask", "t2"), ("work:GetTask", "t1"), ("work:GetTask", "t2")})
    monkeypatch.setattr(may, "_iam", lambda: iam)
    asks = [may.Ask(may.TASK_ACTIONS, f"t{i}") for i in range(1, 1001)]
    found = may.decide(asks)
    assert len(iam.calls) == len(may.TASK_ACTIONS)
    assert all(count == 1000 for _, count in iam.calls)
    assert found[0] == ["GetTask"] and found[1] == ["GetTask", "MoveTask"]
    assert found[2] == []


def test_start_run_needs_the_session_start_too(as_, monkeypatch):
    """``WorkService.start_run`` also needs ``agent_session:StartSession`` under the
    project: without it, no ``StartRun`` on the task nor on the board."""
    seeded = seed(as_)
    max_ = as_("max")
    assert "StartRun" in max_.get(f"/tasks/{seeded.task}").json()["task"]["allowed"]

    real = may._iam

    class NoSessions:
        def __init__(self, iam: Any) -> None:
            self.iam = iam

        def filter(self, action: str, names: list[str]) -> Any:
            if action == "agent_session:StartSession":
                return Denied([])
            return self.iam.filter(action, names)

        def __getattr__(self, name: str) -> Any:
            return getattr(self.iam, name)

    monkeypatch.setattr(may, "_iam", lambda: NoSessions(real()))
    task = max_.get(f"/tasks/{seeded.task}").json()["task"]["allowed"]
    board = max_.get("/workspaces/ws-1/board").json()["allowed"][str(seeded.project)]
    assert task == [a for a in MEMBER_TASK if a != "StartRun"]
    assert board == task


def test_land_needs_the_right_to_merge_or_to_approve_where_nothing_merges(monkeypatch):
    """As the service checks it: in a project with a repository the merge there, not the
    approval; in one without, the approval."""
    merge = "source_control:Merge"
    held = {("work:LandTask", f"p{p}/t") for p in (1, 2, 3)}
    held |= {(merge, "abi:source_control:proposal/acme%2Fweb/-"), ("work:ApproveStage", "p2/t")}
    iam = CountingIam(held)
    iam.catalogs = {"source_control": object()}  # type: ignore[attr-defined]
    monkeypatch.setattr(may, "_iam", lambda: iam)
    monkeypatch.setattr(may.Names, "task", lambda self, project, task: f"p{project}/t")
    monkeypatch.setattr(may.Names, "new_session", lambda self, project: f"p{project}/s")
    monkeypatch.setattr(
        may.ServiceGuard,
        "name",
        lambda self, type, parts: f"abi:source_control:{type}/{parts[0].replace('/', '%2F')}/-",
    )

    def lands(repository: str | None) -> dict[int, bool]:
        names = may.Names("ws", {1: repository, 2: repository, 3: repository})
        found = {}
        for project in (1, 2, 3):
            actions = may._task_actions(*may.decide(names.task_asks(project, None)))
            found[project] = "LandTask" in actions
        return found

    assert lands("acme/web") == {1: True, 2: True, 3: True}
    assert lands("acme/api") == {1: False, 2: False, 3: False}
    assert lands(None) == {1: False, 2: True, 3: False}


def schedule_reads(who: Any, project: int, schedule: int) -> list[str]:
    """The schedule's ``allowed``, the same in each read of it."""
    one = who.get(f"/schedules/{schedule}").json()
    listed = who.get("/workspaces/ws-1/schedules").json()["items"]
    of_project = who.get(f"/projects/{project}/schedules").json()["items"]
    assert [s["allowed"] for s in listed] == [one["allowed"]]
    assert [s["allowed"] for s in of_project] == [one["allowed"]]
    return one["allowed"]


@pytest.mark.parametrize(
    ("person", "expected"),
    [
        ("vera", ["GetSchedule"]),
        ("max", ["GetSchedule"]),
        ("ada", list(may.SCHEDULE_ACTIONS)),
    ],
)
def test_a_schedule_gives_its_actions_and_only_an_admin_changes_it(as_, person, expected):
    seeded = seed(as_)
    made = as_("ada").post(
        f"/projects/{seeded.project}/schedules",
        json={"title": "Nightly", "cron": "0 3 * * *", "timezone": "UTC"},
    )
    assert made.status_code == 201, made.text
    assert made.json()["allowed"] == list(may.SCHEDULE_ACTIONS)
    sid = made.json()["id"]
    who = as_(person)
    allowed = schedule_reads(who, seeded.project, sid)
    assert allowed == expected
    project = who.get(f"/projects/{seeded.project}").json()["allowed"]
    assert ("CreateSchedule" in project) == (person == "ada")
    # What ``allowed`` names works; what it does not name is refused.
    paused = who.post(f"/schedules/{sid}/pause")
    assert (paused.status_code == 200) == ("UpdateSchedule" in allowed), paused.text
    if paused.status_code == 200:
        assert paused.json()["allowed"] == expected
    made_too = who.post(
        f"/projects/{seeded.project}/schedules",
        json={"title": person, "cron": "0 4 * * *", "timezone": "UTC"},
    )
    assert (made_too.status_code == 201) == ("CreateSchedule" in project), made_too.text


def test_a_schedule_names_its_owner_for_who_may_list_the_members(as_):
    seeded = seed(as_)
    made = as_("ada").post(
        f"/projects/{seeded.project}/schedules",
        json={"title": "Nightly", "cron": "0 3 * * *", "timezone": "UTC"},
    )
    assert made.status_code == 201, made.text
    mine = made.json()
    assert mine["owner_is_you"] is True
    theirs = as_("vera").get(f"/schedules/{mine['id']}").json()
    assert theirs["owner_is_you"] is False
    assert theirs["owner_id"] == mine["owner_id"]

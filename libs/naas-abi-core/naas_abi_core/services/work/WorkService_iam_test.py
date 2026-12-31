"""The work service's IAM checks, with the built-in roles of a workspace: a Viewer reads the board, a Member creates and
moves tasks and starts runs, a Workspace Admin edits workflows, approves stages and manages projects. A project is an
IAM container of its workspace while it exists. A caller of another workspace sees nothing."""

import time
from collections.abc import Iterator

import pytest

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import IAMStoreMemory
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness
from naas_abi_core.services.work.host.history import InMemoryHistory
from naas_abi_core.services.work.host.host import WorkHost
from naas_abi_core.services.work.iam_catalog import CATALOG
from naas_abi_core.services.work.projects.domain.catalog import ProjectCatalog
from naas_abi_core.services.work.WorkPorts import (
    NewProject,
    NewTask,
    ProjectChanges,
    WorkNotFound,
)
from naas_abi_core.services.work.WorkService import WorkService

WS = "ws-1"


def wait_for(condition, seconds: float = 20.0) -> None:
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.02)


@pytest.fixture
def h() -> IAMHarness:
    iam = IAMService(IAMStoreMemory())
    iam.bootstrap()
    iam._register_catalog(NEXUS)
    iam._register_catalog(CATALOG)
    return IAMHarness(iam)


@pytest.fixture
def work(h, work_store, object_storage) -> Iterator[WorkService]:
    # One host: a short lease is lost on a loaded machine, and nothing here takes it over
    host = WorkHost(work_store, object_storage, lease_seconds=10.0)
    service = WorkService(host, InMemoryHistory())
    service.set_services(IEngine.Services(iam=h.iam))
    host.start()
    wait_for(lambda: host.serving)
    try:
        yield service
    finally:
        host.stop()


@pytest.fixture
def people(h):
    workspace = h.register(WS)
    found = {}
    for role in ("viewer", "member", "admin"):
        found[role] = h.user(role)
        h.attach(f"builtin.{role}", found[role].id, workspace)
    other = h.register("ws-2")
    found["stranger"] = h.user("stranger")
    h.attach("builtin.admin", found["stranger"].id, other)
    return found


def test_a_project_is_a_container_of_its_workspace_while_it_exists(h, work, people):
    with h.as_(people["admin"]):
        project = work.create_project(WS, NewProject("web"))
        name = h.iam.container("work", "project", str(project.id))
        assert name is not None and name.endswith(
            f"/nexus:workspace/{WS}/work:project/{project.id}"
        )
        work.delete_project(project.id)
    assert h.iam.container("work", "project", str(project.id)) is None


def test_a_failed_container_is_the_caller_s_error_even_when_its_undo_fails(
    h, work, people, monkeypatch
):
    def refused(*args, **kwargs):
        raise RuntimeError("the IAM store is down")

    async def not_deleted(self, project_id):
        raise RuntimeError("the document store is down")

    monkeypatch.setattr(h.iam, "register_container", refused)
    monkeypatch.setattr(ProjectCatalog, "delete_project", not_deleted)
    with h.as_(people["admin"]), pytest.raises(RuntimeError, match="IAM store"):
        work.create_project(WS, NewProject("web"))


def test_a_member_creates_no_project_and_a_stranger_sees_none(h, work, people):
    with h.as_(people["admin"]):
        project = work.create_project(WS, NewProject("web"))
    with h.as_(people["member"]):
        with pytest.raises(PermissionDeniedError):
            work.create_project(WS, NewProject("api"))
        with pytest.raises(PermissionDeniedError):
            work.update_project(project.id, ProjectChanges(name="site"))
        assert [p.id for p in work.list_projects(WS)] == [project.id]
    with h.as_(people["stranger"]):
        assert work.list_projects(WS) == []
        with pytest.raises(WorkNotFound):
            work.get_project(project.id)


def test_the_levels_of_a_workspace_on_its_board(h, work, people):
    with h.as_(people["admin"]):
        project = work.create_project(WS, NewProject("web"))
        task = work.create_task(project.id, NewTask("Fix the login", stage="qa"))
        standard = next(w for w in work.list_workflows(WS) if w.default)

    with h.as_(people["viewer"]):
        assert [t.id for t in work.board(WS).tasks] == [task.id]
        assert work.get_task(task.id).task.id == task.id
        assert work.get_workflow(WS, standard.id).id == standard.id
        with pytest.raises(PermissionDeniedError):
            work.create_task(project.id, NewTask("Write the spec"))
        with pytest.raises(PermissionDeniedError):
            work.add_note(task.id, "Seen.")

    with h.as_(people["member"]):
        mine = work.create_task(project.id, NewTask("Write the spec", stage="ready"))
        # Ready to In progress starts the work: no approval.
        assert work.move_task(mine.id, "in_progress").stage == "in_progress"
        work.start_run(mine.id, "review")
        # QA to Done waits for an approver.
        with pytest.raises(PermissionDeniedError):
            work.move_task(task.id, "done")
        with pytest.raises(PermissionDeniedError):
            work.approve_stage(task.id)
        with pytest.raises(PermissionDeniedError):
            work.update_workflow(WS, standard.id, standard.definition, standard.version)
        with pytest.raises(PermissionDeniedError):
            work.delete_task(mine.id)

    with h.as_(people["admin"]):
        assert work.approve_stage(task.id).stage == "done"
        assert (
            work.update_workflow(
                WS, standard.id, standard.definition, standard.version
            ).id
            == standard.id
        )

    with h.as_(people["stranger"]):
        with pytest.raises(WorkNotFound):
            work.get_task(task.id)
        assert work.board(WS).tasks == ()
        with pytest.raises(WorkNotFound):
            work.link_tasks(task.id, mine.id)


def test_a_create_past_a_gate_of_you_needs_approve_stage(h, work, people):
    """A task made in Done (past QA to Done, on Standard) is an approval, as a move there is: a Member makes none, an
    Admin does. Made in In progress, it approves nothing (Ready to In progress starts the work)."""
    with h.as_(people["admin"]):
        project = work.create_project(WS, NewProject("web"))
        standard = next(w for w in work.list_workflows(WS) if w.default)
        # A copy of Standard whose agents take QA to Done: no gate of you.
        light = work.create_workflow(WS, "Light", copy_of=standard.id)
        edges = [
            {**edge, "by": "agents"}
            if (edge["from"], edge["to"]) == ("qa", "done")
            else edge
            for edge in light.definition["edges"]
        ]
        assert edges != light.definition["edges"]
        light = work.update_workflow(
            WS, light.id, {**light.definition, "edges": edges}, light.version
        )
    with h.as_(people["member"]):
        with pytest.raises(PermissionDeniedError):
            work.create_task(project.id, NewTask("Ship it", stage="done"))
        with pytest.raises(PermissionDeniedError):
            work.create_task(
                project.id, NewTask("Ship it", stage="done", idempotency_key="k1")
            )
        assert work.board(WS).tasks == ()
        started = work.create_task(project.id, NewTask("Build it", stage="in_progress"))
        assert started.stage == "in_progress"
        # On Light no gate of a person leads to Done: a task made there went through nothing all the same.
        with pytest.raises(PermissionDeniedError):
            work.create_task(
                project.id, NewTask("Ship it", stage="done", workflow_id=light.id)
            )
        in_qa = work.create_task(
            project.id, NewTask("Check it", stage="qa", workflow_id=light.id)
        )
    with h.as_(people["admin"]):
        light_done = work.create_task(
            project.id, NewTask("Ship it", stage="done", workflow_id=light.id)
        )
        assert light_done.stage == "done"
        done = work.create_task(
            project.id, NewTask("Ship it", stage="done", idempotency_key="k1")
        )
        assert done.stage == "done"
    with h.as_(people["member"]):
        # The repeat of the admin's keyed create is an approval too: the member gets nothing.
        with pytest.raises(PermissionDeniedError):
            work.create_task(
                project.id, NewTask("Ship it", stage="done", idempotency_key="k1")
            )
        assert sorted(t.id for t in work.board(WS).tasks) == sorted(
            [started.id, in_qa.id, light_done.id, done.id]
        )


def test_a_link_to_a_task_the_caller_may_not_read_has_no_title(h, work, people):
    other_admin = h.user("other-admin")
    h.attach("builtin.admin", other_admin.id, h.register("ws-2"))
    with h.as_(other_admin):
        hidden = work.create_task(
            work.create_project("ws-2", NewProject("api")).id, NewTask("Secret")
        )
    with h.as_(people["admin"]):
        task = work.create_task(
            work.create_project(WS, NewProject("web")).id, NewTask("Fix the login")
        )
        with pytest.raises(WorkNotFound):
            work.link_tasks(task.id, hidden.id)
    # A link made by someone who reads both, as the engine does.
    with as_service_account("engine"):
        host = work.host
        host.run(lambda: _link(host, task.id, hidden.id))
    with h.as_(people["admin"]):
        [link] = work.get_task(task.id).links
    assert (link.other_id, link.title, link.project) == (hidden.id, None, None)


async def _link(host: WorkHost, task_id: int, other_id: int) -> None:
    work = await host.workspace(WS)
    await work.order.link(task_id, other_id)


def test_a_board_read_of_named_tasks_gives_none_of_another_workspace(h, work, people):
    """A caller of both workspaces names a task of ws-1 in ws-2's board: no task and no state."""
    both = h.user("both")
    h.attach("builtin.admin", both.id, h.register(WS))
    h.attach("builtin.admin", both.id, h.register("ws-2"))
    with h.as_(both):
        ours = work.create_task(
            work.create_project(WS, NewProject("web")).id, NewTask("Fix the login")
        )
        theirs = work.create_task(
            work.create_project("ws-2", NewProject("api")).id, NewTask("Write the spec")
        )

        elsewhere = work.board("ws-2", task_ids=[ours.id])
        assert (elsewhere.tasks, elsewhere.states) == ((), ())
        mixed = work.board("ws-2", task_ids=[ours.id, theirs.id])
        assert [t.id for t in mixed.tasks] == [theirs.id]
        assert [s.task_id for s in mixed.states] == [theirs.id]
        # In its own workspace, the same read gives it.
        assert [t.id for t in work.board(WS, task_ids=[ours.id]).tasks] == [ours.id]

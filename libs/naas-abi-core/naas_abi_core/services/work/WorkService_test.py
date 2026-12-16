"""The work service's operations on the document adapters (SQLite and PostgreSQL), without IAM: projects, the board,
runs and workflows, as the NATS adapter and the routes call them. The IAM checks are in `WorkService_iam_test.py`."""

import asyncio
import dataclasses
import threading
import time
from collections.abc import Iterator

import pytest

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.document.DocumentPort import IDocumentOutbox
from naas_abi_core.services.work.board.adapters.secondary.document_task_repository import (
    DocumentTaskRepository,
)
from naas_abi_core.services.work.board.domain.board import TaskBoard
from naas_abi_core.services.work.host.history import InMemoryHistory
from naas_abi_core.services.work.host.host import WorkHost
from naas_abi_core.services.work.runs.adapters.secondary.refusing_runs import (
    NOT_AVAILABLE,
)
from naas_abi_core.services.work.store.change_events import EVENT_TYPE
from naas_abi_core.services.work.store.documents import NAMESPACE, Partition
from naas_abi_core.services.work.WorkPorts import (
    MAX_BOARD_TASK_IDS,
    NewProject,
    NewTask,
    ProjectChanges,
    TaskChanges,
    WorkConflict,
    WorkInvalid,
    WorkNotFound,
    WorkUnavailable,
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
def host(work_store, object_storage) -> Iterator[WorkHost]:
    # One host: a short lease is lost on a loaded machine, and nothing here takes it over
    host = WorkHost(work_store, object_storage, lease_seconds=10.0)
    host.start()
    wait_for(lambda: host.serving)
    try:
        yield host
    finally:
        host.stop()


@pytest.fixture
def history() -> InMemoryHistory:
    return InMemoryHistory()


@pytest.fixture
def work(host, history) -> WorkService:
    return WorkService(host, history)


@pytest.fixture
def project(work):
    with as_service_account("engine"):
        return work.create_project(WS, NewProject("web"))


def test_a_project_is_created_read_listed_changed_and_deleted(work, history):
    with as_service_account("engine"):
        web = work.create_project(WS, NewProject("web", instructions="Use pytest."))
        assert work.get_project(web.id) == web
        assert [p.name for p in work.list_projects(WS)] == ["web"]
        assert work.list_projects("ws-2") == []
        # A seeded Standard workflow is the default of new projects.
        assert web.workflow_id is not None

        renamed = work.update_project(web.id, ProjectChanges(name="site"))
        assert (renamed.name, renamed.instructions) == ("site", "Use pytest.")

        work.delete_project(web.id)
        with pytest.raises(WorkNotFound):
            work.get_project(web.id)
    assert [action for _, action, _ in history.records] == [
        "create_project",
        "update_project",
        "delete_project",
    ]
    assert history.records[0][0] == "engine"


def test_a_project_with_tasks_is_not_deleted(work, project):
    with as_service_account("engine"):
        work.create_task(project.id, NewTask("Fix the login"))
        with pytest.raises(WorkInvalid, match="has tasks"):
            work.delete_project(project.id)


def test_no_task_is_added_to_a_project_between_its_check_and_its_delete(
    work, host, project, monkeypatch
):
    checked = threading.Event()
    of_project = DocumentTaskRepository.of_project

    async def slowly(self, project_id):  # the delete finds no task, then waits
        found = await of_project(self, project_id)
        checked.set()
        await asyncio.sleep(0.5)
        return found

    monkeypatch.setattr(DocumentTaskRepository, "of_project", slowly)

    def delete() -> None:
        with as_service_account("engine"):
            work.delete_project(project.id)

    deleting = threading.Thread(target=delete)
    deleting.start()
    assert checked.wait(10)
    with as_service_account("engine"), pytest.raises(WorkNotFound):
        work.create_task(project.id, NewTask("Late"))
    deleting.join(10)

    with as_service_account("engine"), pytest.raises(WorkNotFound):
        work.get_project(project.id)


def test_the_board_of_a_task_s_life(work, project):
    with as_service_account("engine"):
        task = work.create_task(
            project.id, NewTask("Fix the login", "It fails.", stage="ready")
        )
        assert (task.workspace_id, task.stage) == (WS, "ready")
        other = work.create_task(project.id, NewTask("Write the spec"))

        assert [t.id for t in work.board(WS).tasks] == [other.id, task.id]
        assert [t.id for t in work.board(WS, stage="ready").tasks] == [task.id]
        assert [t.id for t in work.board(WS, project_id=project.id).tasks] == [
            other.id,
            task.id,
        ]
        with pytest.raises(WorkNotFound):
            work.board("ws-2", project_id=project.id)

        edited = work.update_task(
            task.id,
            TaskChanges(title="Fix the login page", versions=dict(task.edits)),
        )
        assert edited.title == "Fix the login page"
        note = work.add_note(task.id, "Check the redirect.")
        added = work.add_file(task.id, "spec.md", "text/markdown", b"# Spec")
        assert work.read_file(task.id, added.id).data == b"# Spec"
        link = work.link_tasks(task.id, other.id)
        assert (link.other_id, link.kind, link.landed) == (other.id, "starts", False)

        detail = work.get_task(task.id)
        assert detail.task.title == "Fix the login page"
        assert [n.id for n in detail.notes] == [note.id]
        assert [f.name for f in detail.files] == ["spec.md"]
        assert [lk.other_id for lk in detail.links] == [other.id]
        assert [e.kind for e in detail.history] == ["edited"]

        work.unlink_tasks(task.id, other.id)
        assert work.get_task(task.id).links == ()

        done = work.move_task(task.id, "done")
        assert done.stage == "done"
        archived = work.archive_task(task.id)
        assert archived.archived_at is not None
        assert [t.id for t in work.board(WS, archived=True).tasks] == [task.id]
        assert work.unarchive_task(task.id).archived_at is None

        work.delete_task(other.id)
        with pytest.raises(WorkNotFound):
            work.get_task(other.id)


def test_the_board_says_why_a_task_is_held(work, host, project):
    with as_service_account("engine"):
        task = work.create_task(project.id, NewTask("Fix the login", stage="ready"))
        assert work.board(WS).states[0].held is None

    # Agents sent it back as often as Standard allows.
    async def sent_back_often() -> None:
        board = (await host.workspace(WS)).board
        card = await board.task(task.id)
        await board._tasks.save_many([dataclasses.replace(card, send_backs=99)])

    host.run(sent_back_often)
    with as_service_account("engine"):
        held = work.board(WS).states[0].held
    assert held is not None and held.startswith("Sent back")
    assert "stopped starting agents on it" in held

    # A read of the task alone, as the board does after a change, says the same; a move by
    # hand lifts the hold, and the next read of the task alone says so.
    with as_service_account("engine"):
        assert work.board(WS, task_ids=[task.id]).states[0].held == held
        work.move_task(task.id, "in_progress")
        after = work.board(WS, task_ids=[task.id])
    assert [t.stage for t in after.tasks] == ["in_progress"]
    assert after.states[0].held is None


def test_a_board_read_names_at_most_the_limit_of_tasks(work, project):
    with as_service_account("engine"), pytest.raises(WorkInvalid):
        work.board(WS, task_ids=range(1, MAX_BOARD_TASK_IDS + 2))


def test_a_board_read_of_named_tasks_gives_none_of_another_workspace(work, project):
    """With no IAM, too: a task of ws-1 named in ws-2's board is left out."""
    with as_service_account("engine"):
        task = work.create_task(project.id, NewTask("Fix the login"))
        other = work.create_project("ws-2", NewProject("api"))
        theirs = work.create_task(other.id, NewTask("Write the spec"))

        assert work.board("ws-2", task_ids=[task.id]).tasks == ()
        assert [
            t.id for t in work.board("ws-2", task_ids=[task.id, theirs.id]).tasks
        ] == [theirs.id]
        assert [t.id for t in work.board(WS, task_ids=[task.id]).tasks] == [task.id]


def test_a_repeat_of_an_idempotency_key_finds_its_task_in_its_project_only(
    work, project
):
    with as_service_account("engine"):
        api = work.create_project(WS, NewProject("api"))
        first = work.create_task(project.id, NewTask("Nightly", idempotency_key="k1"))
        again = work.create_task(project.id, NewTask("Nightly", idempotency_key="k1"))
        elsewhere = work.create_task(api.id, NewTask("Nightly", idempotency_key="k1"))

    assert again.id == first.id
    assert elsewhere.id != first.id and elsewhere.project_id == api.id
    assert first.idempotency_key == f"project/{project.id}/k1"


def test_a_stage_that_waits_for_you_is_approved(work, project):
    with as_service_account("engine"):
        task = work.create_task(project.id, NewTask("Fix the login", stage="qa"))
        with pytest.raises(WorkInvalid, match="no approval"):
            work.approve_stage(work.create_task(project.id, NewTask("Other")).id)

        approved = work.approve_stage(task.id)

    assert approved.stage == "done"


def test_a_run_is_refused_until_agent_sessions_are_bound(work, host, project):
    with as_service_account("engine"):
        task = work.create_task(project.id, NewTask("Fix the login", stage="ready"))
        run = work.start_run(task.id, "build")
        host.run_settled()

        # The move into In progress may start the build once more after the first start failed: each one fails.
        failed = work.get_task(task.id).runs
        assert run.id in [r.id for r in failed]
        assert all(NOT_AVAILABLE in (r.error or "") for r in failed)
        with pytest.raises(WorkNotFound):
            work.stop_run(task.id, "no-such-run")


def test_a_run_does_not_start_from_a_stage_other_than_the_one_checked(
    work, host, project, monkeypatch
):
    with as_service_account("engine"):
        task = work.create_task(project.id, NewTask("Fix the login", stage="ready"))
    workflow_of = TaskBoard.workflow_of
    moved: list[str] = []

    async def then_moved(self, read):  # the task moves after the check read it
        if read.id == task.id and not moved:
            moved.append(read.stage)
            await self.move(task.id, "scoping", None, expect=read.stage)
        return await workflow_of(self, read)

    monkeypatch.setattr(TaskBoard, "workflow_of", then_moved)
    with (
        as_service_account("engine"),
        pytest.raises(WorkConflict, match="read it again"),
    ):
        work.start_run(task.id, "build")

    host.run_settled()
    with as_service_account("engine"):
        detail = work.get_task(task.id)
    assert moved == ["ready"]
    # The move into Scoping starts its own agent; no build started.
    assert detail.task.stage == "scoping"
    assert "build" not in [r.agent for r in detail.runs]


def test_a_refused_project_change_does_not_assign_its_workflow(work, project):
    with as_service_account("engine"):
        work.create_project(WS, NewProject("api"))
        standard = next(w for w in work.list_workflows(WS) if w.default)
        light = work.create_workflow(WS, "Light", copy_of=standard.id)

        with pytest.raises((WorkConflict, WorkInvalid)):
            work.update_project(
                project.id, ProjectChanges(name="api", workflow_id=light.id)
            )
        assert work.get_project(project.id).workflow_id == standard.id
        with pytest.raises(WorkInvalid, match="no workflow"):
            work.update_project(project.id, ProjectChanges(workflow_id=999_999))

        changed = work.update_project(project.id, ProjectChanges(workflow_id=light.id))
    assert changed.workflow_id == light.id


def test_workflows_are_listed_copied_changed_made_default_and_deleted(work):
    with as_service_account("engine"):
        work.create_project(WS, NewProject("web"))  # seeds the workspace's workflows
        standard = next(w for w in work.list_workflows(WS) if w.default)
        assert work.get_workflow(WS, standard.id) == standard

        copy = work.create_workflow(WS, "Light", copy_of=standard.id)
        assert (copy.name, copy.default) == ("Light", False)
        definition = {**copy.definition, "name": "Lighter"}
        changed = work.update_workflow(WS, copy.id, definition, copy.version)
        assert changed.name == "Lighter"
        with pytest.raises(WorkConflict):
            work.update_workflow(WS, copy.id, definition, copy.version)

        # What an update gives back is what is stored: its version is the next update's.
        assert changed == work.get_workflow(WS, copy.id)
        again = work.update_workflow(
            WS, copy.id, {**definition, "name": "Lightest"}, changed.version
        )
        assert again.version > changed.version

        chosen = work.set_default_workflow(WS, copy.id)
        assert chosen.default is True and chosen == work.get_workflow(WS, copy.id)
        work.set_default_workflow(WS, standard.id)
        work.delete_workflow(WS, copy.id)
        assert copy.id not in [w.id for w in work.list_workflows(WS)]


def test_a_board_write_through_the_service_puts_its_change_event(
    work, project, work_store
):
    with as_service_account("engine"):
        task = work.create_task(project.id, NewTask("Fix the login"))

    adapter = work_store.documents.adapter
    assert isinstance(adapter, IDocumentOutbox)
    events = adapter.outbox_events(NAMESPACE, Partition.project(project.id).value, 1000)
    created = [e.payload for e in events if e.type == EVENT_TYPE]
    assert created and created[-1]["workspace"] == WS
    assert {"collection": "task_cards", "id": str(task.id), "version": 1} in [
        d for p in created for d in p["documents"]
    ]


def test_a_host_that_does_not_serve_answers_unavailable(work_store, object_storage):
    host = WorkHost(work_store, object_storage)
    with pytest.raises(WorkUnavailable) as raised:
        WorkService(host).list_projects(WS)
    assert raised.value.retriable is True


@pytest.mark.parametrize("fault", [WorkNotFound("gone"), RuntimeError("store down")])
def test_a_conflict_stands_when_its_stored_version_cannot_be_read(work, fault):
    """The call did nothing: whatever the read of the stored version gives, the caller gets the conflict."""

    def change():
        raise WorkConflict("changed since")

    def version():
        raise fault

    with pytest.raises(WorkConflict, match="changed since") as conflict:
        work._stored(change, version)
    assert conflict.value.version is None

    with pytest.raises(WorkConflict) as conflict:
        work._stored(change, lambda: 7)
    assert conflict.value.version == 7

"""Each write and admin operation of the work service records its audit event (`WorkEventOntology`), named by its
operation, with ids only: never a title, a description, a note's text or a file's content. A refused call records
nothing."""

from collections.abc import Iterator
from typing import Any

import pytest

from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.work.host.history import InMemoryHistory
from naas_abi_core.services.work.host.host import WorkHost
from naas_abi_core.services.work.ontologies.modules.WorkEventOntology import (
    WorkNoteAdded,
    WorkProjectCreated,
    WorkProjectDeleted,
    WorkProjectUpdated,
    WorkRunStarted,
    WorkStageApproved,
    WorkTaskArchived,
    WorkTaskCreated,
    WorkTaskDeleted,
    WorkTaskFileChanged,
    WorkTaskMoved,
    WorkTasksLinked,
    WorkTaskUpdated,
    WorkWorkflowCreated,
    WorkWorkflowDeleted,
    WorkWorkflowUpdated,
)
from naas_abi_core.services.work.WorkPorts import (
    NewProject,
    NewTask,
    ProjectChanges,
    TaskChanges,
)
from naas_abi_core.services.work.WorkService import WorkService
from naas_abi_core.services.work.WorkService_iam_test import (  # noqa: F401 - fixtures
    WS,
    h,
    people,
    wait_for,
)


class Events:
    def __init__(self) -> None:
        self.emitted: list[Any] = []

    def emit(self, event: Any) -> None:
        self.emitted.append(event)

    def of(self, cls: type) -> list[Any]:
        return [e for e in self.emitted if type(e) is cls]


@pytest.fixture
def events() -> Events:
    return Events()


@pytest.fixture
def work(h, work_store, object_storage, events) -> Iterator[WorkService]:  # noqa: F811
    host = WorkHost(work_store, object_storage, lease_seconds=10.0)
    service = WorkService(host, InMemoryHistory())
    service.set_services(IEngine.Services(iam=h.iam, events=events))
    host.start()
    wait_for(lambda: host.serving)
    try:
        yield service
    finally:
        host.stop()


def test_each_operation_records_its_event_by_ids_only(h, work, people, events):  # noqa: F811
    admin, member = people["admin"], people["member"]
    with h.as_(admin):
        project = work.create_project(WS, NewProject("secret-web"))
        work.update_project(project.id, ProjectChanges(instructions="Secret rules"))
        task = work.create_task(project.id, NewTask("Secret title", stage="qa"))
        work.approve_stage(task.id)
        standard = next(w for w in work.list_workflows(WS) if w.default)
        light = work.create_workflow(WS, "Light", copy_of=standard.id)
        work.update_workflow(WS, light.id, light.definition, light.version)
    with h.as_(member):
        mine = work.create_task(
            project.id, NewTask("Secret spec", description="Secret text", stage="ready")
        )
        work.update_task(mine.id, TaskChanges(description="More secret text"))
        work.move_task(mine.id, "in_progress")
        note = work.add_note(mine.id, "A secret note")
        added = work.add_file(mine.id, "secret.txt", "text/plain", b"secret bytes")
        work.remove_file(mine.id, added.id)
        work.link_tasks(mine.id, task.id)
        work.unlink_tasks(mine.id, task.id)
        work.start_run(mine.id, "review")
    with h.as_(admin):
        work.archive_task(task.id)  # in Done
        work.unarchive_task(task.id)
        work.delete_task(mine.id)
        work.delete_task(task.id)
        work.delete_workflow(WS, light.id)
        work.delete_project(project.id)

    def ops(cls: type) -> list[tuple[str | None, str | None]]:
        return [(e.operation, e.user) for e in events.of(cls)]

    (created,) = events.of(WorkProjectCreated)
    assert (created.user, created.workspace_id, created.project_id) == (
        admin.id,
        WS,
        str(project.id),
    )
    assert ops(WorkProjectUpdated) == [("update_project", admin.id)]
    assert ops(WorkTaskCreated) == [
        ("create_task", admin.id),
        ("create_task", member.id),
    ]
    assert ops(WorkStageApproved) == [("approve_stage", admin.id)]
    assert ops(WorkTaskUpdated) == [("update_task", member.id)]
    assert [
        (e.operation, e.task_id, e.source, e.target) for e in events.of(WorkTaskMoved)
    ] == [
        ("approve_stage", str(task.id), "qa", "done"),
        ("move_task", str(mine.id), "ready", "in_progress"),
    ]
    (approved,) = events.of(WorkStageApproved)
    assert (approved.task_id, approved.source, approved.target) == (
        str(task.id),
        "qa",
        "done",
    )
    (noted,) = events.of(WorkNoteAdded)
    assert (noted.task_id, noted.note_id) == (str(mine.id), str(note.id))
    assert [(e.operation, e.file_id) for e in events.of(WorkTaskFileChanged)] == [
        ("add_file", str(added.id)),
        ("remove_file", str(added.id)),
    ]
    assert [(e.operation, e.other_task_id) for e in events.of(WorkTasksLinked)] == [
        ("link_tasks", str(task.id)),
        ("unlink_tasks", str(task.id)),
    ]
    # This host runs no agents: the start failed, so nothing started. Starts and stops: `tests/work_audit_records_test.py`
    # and `tests/work_audit_catalog_test.py`, where agents run.
    assert events.of(WorkRunStarted) == []
    assert ops(WorkTaskArchived) == [
        ("archive_task", admin.id),
        ("unarchive_task", admin.id),
    ]
    assert ops(WorkTaskDeleted) == [("delete_task", admin.id)] * 2
    assert ops(WorkWorkflowCreated) == [("create_workflow", admin.id)]
    assert ops(WorkWorkflowUpdated) == [("update_workflow", admin.id)]
    assert ops(WorkWorkflowDeleted) == [("delete_workflow", admin.id)]
    assert ops(WorkProjectDeleted) == [("delete_project", admin.id)]
    recorded = repr(events.emitted).lower()
    assert "secret" not in recorded


def test_the_host_that_an_engine_makes_records_the_starts_of_runs(
    h,  # noqa: F811
    document_root,
    object_storage,
    events,
):
    """The service makes its host at its start, on the engine's services: it is bound as a host that is given."""
    service = WorkService()
    service.set_services(
        IEngine.Services(
            iam=h.iam,
            events=events,
            document=document_root,
            object_storage=object_storage,
        )
    )
    host = service._build_host("engine-1")
    assert host._audit is not None
    host._audit("start_run", {"workspace": WS, "task": 1, "run": "1:a"})
    [event] = events.of(WorkRunStarted)
    assert (event.operation, event.run_id) == ("start_run", "1:a")


def test_a_refused_operation_records_nothing(h, work, people, events):  # noqa: F811
    with h.as_(people["admin"]):
        project = work.create_project(WS, NewProject("web"))
        task = work.create_task(project.id, NewTask("Fix the login", stage="qa"))
    before = len(events.emitted)
    with h.as_(people["viewer"]):
        with pytest.raises(PermissionDeniedError):
            work.add_note(task.id, "Seen.")
        with pytest.raises(PermissionDeniedError):
            work.create_task(project.id, NewTask("Write the spec"))
    with h.as_(people["member"]), pytest.raises(PermissionDeniedError):
        work.approve_stage(task.id)
    assert len(events.emitted) == before


def test_each_recorded_operation_has_the_event_of_its_action():
    """Each operation `WorkService` records names an event type, and that type is its action's event in the catalog.
    `scan_branch` (a landing's secret scan, by the engine) authorizes no work action, and records none."""
    import re
    from pathlib import Path

    from naas_abi_core.services.work.iam_catalog import EVENTS_OF
    from naas_abi_core.services.work.ontologies.modules.WorkEventOntology import (
        OPERATION_EVENTS,
    )

    here = Path(__file__).parent
    source = "".join(
        (here / name).read_text()
        for name in ("WorkService.py", "WorkCoordinatorsService.py")
    )
    recorded = set(re.findall(r'_(?:record|remember)\(\s*"([a-z_]+)"', source))
    for pair in re.findall(r'"([a-z_]+)" if approve else "([a-z_]+)"', source):
        recorded |= set(pair)
    recorded |= set(re.findall(r'_archive\(task_id, "([a-z_]+)"', source))
    recorded |= set(
        re.findall(r'_change_schedule\(\s*schedule_id, "([a-z_]+)"', source)
    )
    recorded |= set(re.findall(r'_master_life\(workspace_id, "([a-z_]+)"\)', source))
    assert {
        "archive_task",
        "pause_schedule",
        "start_master",
        "deny_master_request",
        "decline_coordinator_request",
    } <= recorded
    assert recorded - set(OPERATION_EVENTS) == {"scan_branch"}
    named = {event for events in EVENTS_OF.values() for event in events}
    assert {cls.__name__ for cls in OPERATION_EVENTS.values()} <= named
    # A run's agent's writes on its own task (`agent_task`): the event of the action that guards each.
    from naas_abi_core.services.work.WorkService import (
        AGENT_TASK_ACTIONS,
        AGENT_TASK_READS,
        AGENT_TASK_STAGED,
    )

    for op, action in AGENT_TASK_ACTIONS.items():
        if op in AGENT_TASK_READS or op in AGENT_TASK_STAGED:
            continue
        guard = "UpdateTask" if op == "workflow" else action
        assert OPERATION_EVENTS[f"agent_{op}"].__name__ in EVENTS_OF[guard], op

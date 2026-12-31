"""Each action of the catalog that promises an audit event records it (`iam_catalog.EVENTS_OF`): every one is done here,
on real services, and the event is looked for. An action added to the catalog with an event has no step here, so
`test_each_promised_event_has_a_step` fails until it gets one.

Three worlds: the coordinators' (`work_coordinators_test.py`), a repository on the forge (`landing_world.py`), and a
person who left (`work_closing_test.py`)."""

# ruff: noqa: F811 - the fixture of `work_coordinators_test.py`

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from naas_abi_core.services.work.iam_catalog import CATALOG, EVENTS_OF
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_source_control import (
    SourceControlWorld,
)
from naas_abi_core.services.work.tests import landing_world as landings
from naas_abi_core.services.work.tests import work_closing_test as closing
from naas_abi_core.services.work.tests.work_agent_tools_test import _coordinator, _tool
from naas_abi_core.services.work.tests.work_coordinator_resume_test import _idle_agent
from naas_abi_core.services.work.tests.work_coordinators_test import (  # noqa: F401 - the fixture
    ORG,
    WS,
    World,
    wait_for,
    world,
)
from naas_abi_core.services.work.WorkPorts import (
    NewProject,
    NewSchedule,
    NewTask,
    ProjectChanges,
    ScheduleChanges,
    TaskChanges,
)

# The coordinators and the tasks' agents echo their briefs: each ends its turn at once.
QUIET_WORK_AGENTS = QUIET_RUNS = True
# Its operation is not served yet: it records its event when it is.
NOT_SERVED = {("ImportProject", "WorkProjectImported")}
WITH_A_COORDINATOR = {
    ("ApproveRequest", "WorkRequestAnswered"),
    ("ConfigureCoordinator", "WorkCoordinatorConfigured"),
    ("CreateTask", "WorkTaskProposed"),
    ("StartRun", "WorkRunReminded"),
    ("TalkToCoordinator", "WorkCoordinatorTalk"),
    ("UpdateCoordinatorSettings", "WorkCoordinatorSettingsUpdated"),
}
ON_A_FORGE = {("LandTask", "WorkLandingChanged")}
OF_A_PERSON_WHO_LEFT = {("TakeOverWork", "WorkTaskTakenOver")}
ON_THE_BOARD = {
    ("AddFile", "WorkTaskFileChanged"),
    ("AddNote", "WorkNoteAdded"),
    ("ApproveStage", "WorkStageApproved"),
    ("ArchiveTask", "WorkTaskArchived"),
    ("CreateProject", "WorkProjectCreated"),
    ("CreateSchedule", "WorkScheduleCreated"),
    ("CreateTask", "WorkTaskCreated"),
    ("CreateWorkflow", "WorkWorkflowCreated"),
    ("DeleteProject", "WorkProjectDeleted"),
    ("DeleteSchedule", "WorkScheduleDeleted"),
    ("DeleteTask", "WorkTaskDeleted"),
    ("DeleteWorkflow", "WorkWorkflowDeleted"),
    ("LinkTasks", "WorkTasksLinked"),
    ("MoveTask", "WorkTaskMoved"),
    ("StartRun", "WorkRunStarted"),
    ("StopRun", "WorkRunStopped"),
    ("UpdateProject", "WorkProjectUpdated"),
    ("UpdateSchedule", "WorkScheduleUpdated"),
    ("UpdateTask", "WorkTaskUpdated"),
    ("UpdateWorkflow", "WorkWorkflowUpdated"),
}


class Steps:
    """Each step is one operation: the event it promises is new, once, and is the caller's."""

    def __init__(self, seen: Callable[[], list[Any]], settle: Callable[[], None]):
        self._seen = seen
        self._settle = settle
        self.done: set[tuple[str, str]] = set()

    def __call__(
        self, action: str, event: str, person: str, operation: Callable[[], Any]
    ) -> Any:
        assert event in EVENTS_OF[action]
        self._settle()
        before = len(self._seen())
        answer = operation()
        self._settle()
        new = [e for e in self._seen()[before:] if type(e).__name__ == event]
        assert [e.user for e in new] == [person], (action, event)
        self.done.add((action, event))
        return answer


def test_each_promised_event_has_a_step():
    promised = {
        (action, event) for action, names in EVENTS_OF.items() for event in names
    }
    steps = ON_THE_BOARD | WITH_A_COORDINATOR | ON_A_FORGE | OF_A_PERSON_WHO_LEFT
    assert steps | NOT_SERVED == promised
    # Each action that changes something promises an event.
    changes = {a.name for a in CATALOG.actions if a.level in ("write", "admin")}
    assert changes == set(EVENTS_OF)


def test_each_operation_on_the_board_records_what_its_action_promises(world):
    work, ada = world.work, world.people["ada"].id
    step = Steps(lambda: list(world.audit), world.host.run_settled)

    def task(project_id: int, stage: str) -> int:
        return work.create_task(project_id, NewTask("One", stage=stage)).id

    with world.as_("ada"):
        project = step(
            "CreateProject",
            "WorkProjectCreated",
            ada,
            lambda: work.create_project(WS, NewProject("web")),
        ).id
        step(
            "UpdateProject",
            "WorkProjectUpdated",
            ada,
            lambda: work.update_project(project, ProjectChanges(instructions="Rules")),
        )
        one = step("CreateTask", "WorkTaskCreated", ada, lambda: task(project, "ready"))
        done = task(project, "qa")
        step(
            "UpdateTask",
            "WorkTaskUpdated",
            ada,
            lambda: work.update_task(one, TaskChanges(description="Text")),
        )
        step("AddNote", "WorkNoteAdded", ada, lambda: work.add_note(one, "A note"))
        step(
            "AddFile",
            "WorkTaskFileChanged",
            ada,
            lambda: work.add_file(one, "a.txt", "text/plain", b"a"),
        )
        step("LinkTasks", "WorkTasksLinked", ada, lambda: work.link_tasks(one, done))
        work.unlink_tasks(one, done)
        step(
            "ApproveStage",
            "WorkStageApproved",
            ada,
            lambda: work.move_task(done, "done"),
        )
        step("ArchiveTask", "WorkTaskArchived", ada, lambda: work.archive_task(done))
        step("MoveTask", "WorkTaskMoved", ada, lambda: work.move_task(one, "review"))
        run, _ = _idle_agent(world, one, "review")
        step("StopRun", "WorkRunStopped", ada, lambda: work.stop_run(one, run.id))
        step("StartRun", "WorkRunStarted", ada, lambda: work.start_run(one, "review"))
        step("DeleteTask", "WorkTaskDeleted", ada, lambda: work.delete_task(one))
        standard = next(w for w in work.list_workflows(WS) if w.default)
        light = step(
            "CreateWorkflow",
            "WorkWorkflowCreated",
            ada,
            lambda: work.create_workflow(WS, "Light", copy_of=standard.id),
        )
        step(
            "UpdateWorkflow",
            "WorkWorkflowUpdated",
            ada,
            lambda: work.update_workflow(WS, light.id, light.definition, light.version),
        )
        step(
            "DeleteWorkflow",
            "WorkWorkflowDeleted",
            ada,
            lambda: work.delete_workflow(WS, light.id),
        )
        schedule = step(
            "CreateSchedule",
            "WorkScheduleCreated",
            ada,
            lambda: work.create_schedule(
                project, NewSchedule("Report", "0 3 1 1 *", "UTC", paused=True)
            ),
        )
        step(
            "UpdateSchedule",
            "WorkScheduleUpdated",
            ada,
            lambda: work.update_schedule(schedule.id, ScheduleChanges(title="Sum")),
        )
        step(
            "DeleteSchedule",
            "WorkScheduleDeleted",
            ada,
            lambda: work.delete_schedule(schedule.id),
        )
        work.delete_task(done)
        step(
            "DeleteProject",
            "WorkProjectDeleted",
            ada,
            lambda: work.delete_project(project),
        )
    assert step.done == ON_THE_BOARD


def test_each_operation_of_a_coordinator_records_what_its_action_promises(world):
    work, ada, mia = world.work, world.people["ada"].id, world.people["mia"].id
    step = Steps(lambda: list(world.audit), world.host.run_settled)
    organisation = world.h.iam.container("nexus", "organization", ORG)
    world.h.attach("builtin.admin", ada, organisation)
    # What a run's agent may do needs its owner's `work` feature.
    world.h.iam._register_catalog(landings.FEATURES)
    landings.uses_the_features(
        world.h, mia, world.h.iam.container("nexus", "workspace", WS)
    )
    with world.as_("ada"):
        project = work.create_project(WS, NewProject("web"))
        settings = work.get_coordinator_settings(WS)
        step(
            "UpdateCoordinatorSettings",
            "WorkCoordinatorSettingsUpdated",
            ada,
            lambda: work.update_coordinator_settings(
                WS,
                dataclasses.replace(settings, quiet_minutes=settings.quiet_minutes + 5),
            ),
        )
    with world.as_("mia"):
        step(
            "ConfigureCoordinator",
            "WorkCoordinatorConfigured",
            mia,
            lambda: work.configure_coordinator(f"project:{project.id}", True),
        )
        task = work.create_task(project.id, NewTask("One", stage="ready"))
        work.move_task(task.id, "review")
    _, reviewer = _idle_agent(world, task.id, "review")
    _, _, coordinator = _coordinator(world, project=project)
    step(
        "StartRun",
        "WorkRunReminded",
        mia,
        lambda: _tool(world, "mia", coordinator, "coordinator_remind", task=task.id),
    )
    with world.as_("mia"):
        container = work._project_container(WS, project.id)
        step(
            "CreateTask",
            "WorkTaskProposed",
            mia,
            lambda: work.agent_task(
                reviewer, container, "create_task", {"title": "Two"}
            ),
        )
        step(
            "TalkToCoordinator",
            "WorkCoordinatorTalk",
            mia,
            lambda: work.talk_to_coordinator(f"project:{project.id}", "What is left?"),
        )
    asked = _tool(
        world,
        "mia",
        coordinator,
        "coordinator_ask",
        task=task.id,
        steps=["move:security"],
        reason="It is ready.",
    )["request"]["id"]
    with world.as_("mia"):
        step(
            "ApproveRequest",
            "WorkRequestAnswered",
            mia,
            lambda: work.approve_coordinator_request(WS, asked),
        )
    assert step.done == WITH_A_COORDINATOR


class _Events:
    def __init__(self) -> None:
        self.events: list[Any] = []

    def emit(self, event: Any) -> None:
        self.events.append(event)


@pytest.fixture
def on_a_forge(work_store, object_storage, tmp_path) -> Iterator[Any]:
    forges, events = SourceControlWorld(), _Events()
    with landings.landing_world(
        work_store,
        object_storage,
        tmp_path,
        forges.source_control,
        landings.InMemoryForge(forges),
        events=events,
    ) as made:
        yield made, events


def test_a_landing_records_what_its_action_promises(on_a_forge):
    world, recorded = on_a_forge
    project = landings.project_on(world, "acme/web")
    task_id, _, _ = landings.built(world, project, "acme/web")
    step = Steps(lambda: list(recorded.events), world.host.run_settled)
    landings.in_qa(world, task_id)
    with world.as_ada():
        step(
            "LandTask",
            "WorkLandingChanged",
            world.people["ada"].id,
            lambda: world.work.open_pull_request(task_id),
        )
    assert step.done == ON_A_FORGE


@pytest.fixture
def left(work_store, object_storage, tmp_path) -> Iterator[Any]:
    yield from closing.world.__wrapped__(work_store, object_storage, tmp_path)


def test_a_take_over_records_what_its_action_promises(left):
    project = closing.project.__wrapped__(left)
    task_id, _ = closing._left_behind(left, project)
    step = Steps(lambda: list(left.audit), left.work.host.run_settled)
    with left.as_("ada"):
        step(
            "TakeOverWork",
            "WorkTaskTakenOver",
            left.people["ada"].id,
            lambda: left.work.take_over_work(task_id),
        )
    assert step.done == OF_A_PERSON_WHO_LEFT

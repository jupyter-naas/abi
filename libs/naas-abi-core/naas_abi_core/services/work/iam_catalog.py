"""The ``work`` action catalog.

A project is a container in a workspace: ``.../nexus:workspace/W/work:project/P``. The work service registers it
when it creates the project and deletes it with the project. A task is placed in its project
(``.../work:project/P/work:task/T``): its notes, files, links and runs are reached through it. A workflow is placed
in its workspace (``.../nexus:workspace/W/work:workflow/<id>``). A schedule is placed in its project; a coordinator
in its project, its workspace or its organisation.

The service never takes a project or a workspace from a request: it names a task by the project of its stored card,
and a project by the workspace of its stored document (``WorkService``).

Each action names the NATS subjects of its operations (``abi.svc.work.v1.<operation>``). A file's bytes travel on the
transfer stream ``abi.svc.work.v1.transfer`` (operations ``add_file`` and ``read_file``): ``AddFile`` names its
subjects with the upload's ``write``, ``GetTask`` without it. A run's events travel on the transfer stream
``abi.svc.work.v1.events`` (operation ``run_events``), which ``GetTask`` names too. The schedules' subjects name the
operations of ``WorkPorts.WorkSchedules``; ``UpdateSchedule`` covers a hand over and a run now (its task is the
schedule owner's, not the caller's). A schedule's file bytes travel on the transfer stream too (operations
``add_schedule_file`` and ``read_schedule_file``): ``UpdateSchedule`` names its subjects with the upload's ``write``,
``GetSchedule`` without it. ``GetTask`` names a task's landing read (``get_landing``) too; ``LandTask`` names its
landing writes (land, retry, reopen and retry, discard, open the pull request again). The coordinators and import
subjects are named now; their operations come with the tasks that serve them.
"""

from __future__ import annotations

from naas_abi_core.services.iam.catalog import (
    ActionCatalog,
    ActionSpec,
    ResourceType,
    stream_subjects,
)

SERVICE = "work"
SUBJECT_PREFIX = "abi.svc.work.v1"
# The transfer/v1 stream of a file's bytes: an upload (add_file) or a read (read_file).
TRANSFER_PREFIX = f"{SUBJECT_PREFIX}.transfer"
UPLOAD = stream_subjects(TRANSFER_PREFIX)
DOWNLOAD = tuple(subject for subject in UPLOAD if not subject.endswith(".write"))
# The transfer/v1 stream of a run's events (run_events): long reads, with limits of their own.
EVENTS_PREFIX = f"{SUBJECT_PREFIX}.events"
EVENTS = tuple(
    subject
    for subject in stream_subjects(EVENTS_PREFIX)
    if not subject.endswith(".write")
)

PROJECT = "project"
TASK = "task"
WORKFLOW = "workflow"
SCHEDULE = "schedule"
COORDINATOR = "coordinator"


def _action(
    name: str,
    level: str,
    resource_type: str,
    *operations: str,
    creates: bool = False,
    deletes: bool = False,
    streams: tuple[str, ...] = (),
    description: str = "",
) -> ActionSpec:
    return ActionSpec(
        name=name,
        level=level,  # type: ignore[arg-type]
        resource_types=(resource_type,),
        creates=creates,
        deletes=deletes,
        subjects=(
            *(f"{SUBJECT_PREFIX}.{operation}" for operation in operations),
            *streams,
        ),
        description=description,
    )


CATALOG = ActionCatalog(
    service=SERVICE,
    version=1,
    resource_types=(
        ResourceType(
            PROJECT,
            container=True,
            parents=("nexus:workspace",),
            # The workspace's roles count in its projects: a Viewer of the workspace reads the board.
            parent_roles=True,
            description="project/<id>: a project of a workspace, the container of its tasks and schedules.",
        ),
        ResourceType(
            TASK,
            description="task/<id>: a task of a project, with its notes, files, links, history and runs.",
        ),
        ResourceType(WORKFLOW, description="workflow/<id>: a workflow of a workspace."),
        ResourceType(SCHEDULE, description="schedule/<id>: a schedule of a project."),
        ResourceType(
            COORDINATOR,
            description="coordinator/<key>: the coordinator of a project, a workspace or an organisation.",
        ),
    ),
    actions=(
        # Projects.
        _action("ListProjects", "list", PROJECT, "list_projects"),
        _action("GetProject", "read", PROJECT, "get_project"),
        _action("CreateProject", "admin", PROJECT, "create_project", creates=True),
        _action("UpdateProject", "admin", PROJECT, "update_project"),
        _action(
            "DeleteProject",
            "admin",
            PROJECT,
            "delete_project",
            deletes=True,
            description="Delete a project with no task, and its container.",
        ),
        _action(
            "ImportProject",
            "admin",
            PROJECT,
            "import_project",
            description="Import a project with its tasks from an export.",
        ),
        # Tasks.
        _action("ListTasks", "list", TASK, "board"),
        _action(
            "GetTask",
            "read",
            TASK,
            "get_task",
            "get_landing",
            "get_changes",
            "list_rounds",
            streams=(*DOWNLOAD, *EVENTS),
            description="Read a task with its notes, files, links, history and runs, the events of its runs, its "
            "landing and pull request, its changes and its review rounds.",
        ),
        _action("CreateTask", "write", TASK, "create_task", creates=True),
        _action("UpdateTask", "write", TASK, "update_task"),
        _action(
            "MoveTask",
            "write",
            TASK,
            "move_task",
            "send_back",
            description="Move a task to another column, or send it back with a note (send_back, which needs "
            "AddNote too).",
        ),
        _action("ArchiveTask", "write", TASK, "archive_task", "unarchive_task"),
        _action("AddNote", "write", TASK, "add_note"),
        _action("AddFile", "write", TASK, "remove_file", streams=UPLOAD),
        _action("LinkTasks", "write", TASK, "link_tasks", "unlink_tasks"),
        _action("StartRun", "write", TASK, "start_run"),
        _action("StopRun", "write", TASK, "stop_run"),
        _action("DeleteTask", "admin", TASK, "delete_task"),
        _action(
            "ApproveStage",
            "admin",
            TASK,
            "approve_stage",
            description="Approve a task's stage, which moves it on.",
        ),
        _action(
            "LandTask",
            "admin",
            TASK,
            "land_task",
            "discard_landing",
            "open_pull_request",
            description="Land a task's work, or retry or discard its landing, or open its pull request again.",
        ),
        # Workflows.
        _action("ListWorkflows", "list", WORKFLOW, "list_workflows"),
        _action("GetWorkflow", "read", WORKFLOW, "get_workflow"),
        _action("CreateWorkflow", "admin", WORKFLOW, "create_workflow", creates=True),
        _action(
            "UpdateWorkflow",
            "admin",
            WORKFLOW,
            "update_workflow",
            "set_default_workflow",
        ),
        _action("DeleteWorkflow", "admin", WORKFLOW, "delete_workflow"),
        # Schedules.
        _action(
            "ListSchedules", "list", SCHEDULE, "list_schedules", "preview_schedule"
        ),
        _action(
            "GetSchedule",
            "read",
            SCHEDULE,
            "get_schedule",
            streams=DOWNLOAD,
            description="Read a schedule, and its files' bytes (read_schedule_file).",
        ),
        _action("CreateSchedule", "admin", SCHEDULE, "create_schedule", creates=True),
        _action(
            "UpdateSchedule",
            "admin",
            SCHEDULE,
            "update_schedule",
            "pause_schedule",
            "resume_schedule",
            "run_schedule",
            "hand_over_schedule",
            "remove_schedule_file",
            streams=UPLOAD,
            description="Edit, move, pause, resume, run now or hand over a schedule, or add (add_schedule_file) or "
            "remove its files.",
        ),
        _action("DeleteSchedule", "admin", SCHEDULE, "delete_schedule"),
        # Coordinators.
        _action("GetCoordinator", "read", COORDINATOR, "get_coordinator"),
        _action("TalkToCoordinator", "write", COORDINATOR, "talk_to_coordinator"),
        _action("ConfigureCoordinator", "admin", COORDINATOR, "configure_coordinator"),
        _action(
            "ApproveRequest",
            "admin",
            COORDINATOR,
            "approve_request",
            "deny_request",
            description="Answer a coordinator's request: steps, a Master's write, a secret.",
        ),
    ),
)

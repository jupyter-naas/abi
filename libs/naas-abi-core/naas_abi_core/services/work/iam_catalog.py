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
landing writes (land, retry, reopen and retry, discard, open the pull request again). ``LandTask`` alone lands
nothing: the right to merge into the task's repository (``source_control:Merge``) is the right to land there, and the
service asks for both. The coordinators' and Masters'
subjects name the operations of
``WorkPorts.WorkCoordinators``: ``GetCoordinator`` its reads (the lists of requests too, whose items the service
keeps to the caller's own and to those that name the caller as an approver), ``TalkToCoordinator`` a message, a read
mark, a wake, a thread opened or closed, and a Master's Start, New and Stop. The import subjects are named now;
their operations come with the tasks that serve them.

A coordinator is personal, as an agent session is: ``coordinator/<person>/<key>``, placed in its project, its
workspace or its organisation; a person's Master is ``master/<person>``, placed in its organisation. The person of the
call is its owner, never a request field. A person holds the actions on their own coordinators and Master (their role
reaches ``${principal.id}``; their organisation coordinator and Master through ``builtin.self``, which the service
keeps to the people of the organisation), and nobody else reads them. ``ConfigureCoordinator`` (write) is a person's switch of
their own coordinator. ``ApproveRequest`` (admin) answers a request: on a person's own coordinator and Master through
``builtin.self`` (``roles.PERSONAL_PLACED``), and on a project for the people who answer the requests a person may not
(Workspace Admins by default). ``UpdateCoordinatorSettings`` (admin) is Settings > Coordinators of an organisation,
on ``<organisation>/work:coordinator_settings/-``.
"""

from __future__ import annotations

from naas_abi_core.services.iam.catalog import (
    ActionCatalog,
    ActionSpec,
    ResourceType,
    event_types,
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
MASTER = "master"
COORDINATOR_SETTINGS = "coordinator_settings"
# The audit events (``ontologies/modules/WorkEventOntology``): each write and admin action names the one its
# operations record, and that event type names the action back (``abi:realizesAction``).
EVENTS_NAMESPACE = "http://ontology.naas.ai/abi/work/"
EVENTS_OF: dict[str, tuple[str, ...]] = {
    "CreateProject": ("WorkProjectCreated",),
    "UpdateProject": ("WorkProjectUpdated",),
    "DeleteProject": ("WorkProjectDeleted",),
    "ImportProject": ("WorkProjectImported",),
    "CreateTask": ("WorkTaskCreated", "WorkTaskProposed"),
    "UpdateTask": ("WorkTaskUpdated",),
    "MoveTask": ("WorkTaskMoved",),
    "ApproveStage": ("WorkStageApproved",),
    "ArchiveTask": ("WorkTaskArchived",),
    "DeleteTask": ("WorkTaskDeleted",),
    "AddNote": ("WorkNoteAdded",),
    "AddFile": ("WorkTaskFileChanged",),
    "LinkTasks": ("WorkTasksLinked",),
    "LandTask": ("WorkLandingChanged",),
    "TakeOverWork": ("WorkTaskTakenOver",),
    "StartRun": ("WorkRunStarted", "WorkRunReminded"),
    "StopRun": ("WorkRunStopped",),
    "CreateWorkflow": ("WorkWorkflowCreated",),
    "UpdateWorkflow": ("WorkWorkflowUpdated",),
    "DeleteWorkflow": ("WorkWorkflowDeleted",),
    "CreateSchedule": ("WorkScheduleCreated",),
    "UpdateSchedule": ("WorkScheduleUpdated",),
    "DeleteSchedule": ("WorkScheduleDeleted",),
    "ConfigureCoordinator": ("WorkCoordinatorConfigured",),
    "TalkToCoordinator": ("WorkCoordinatorTalk",),
    "ApproveRequest": ("WorkRequestAnswered",),
    "UpdateCoordinatorSettings": ("WorkCoordinatorSettingsUpdated",),
}


def _action(
    name: str,
    level: str,
    resource_type: str | tuple[str, ...],
    *operations: str,
    creates: bool = False,
    deletes: bool = False,
    streams: tuple[str, ...] = (),
    description: str = "",
) -> ActionSpec:
    return ActionSpec(
        name=name,
        level=level,  # type: ignore[arg-type]
        resource_types=(
            (resource_type,) if isinstance(resource_type, str) else resource_type
        ),
        creates=creates,
        deletes=deletes,
        subjects=(
            *(f"{SUBJECT_PREFIX}.{operation}" for operation in operations),
            *streams,
        ),
        description=description,
        events=event_types(EVENTS_NAMESPACE, *EVENTS_OF.get(name, ())),
    )


CATALOG = ActionCatalog(
    service=SERVICE,
    # 2: a coordinator is personal (``coordinator/<person>/<key>``), a person's Master (``master``), Settings >
    # Coordinators (``coordinator_settings``, UpdateCoordinatorSettings); ConfigureCoordinator is a person's write.
    # 3: the subjects of each coordinator's and Master's operation.
    # 4: each write and admin action names its audit event (``ActionSpec.events``).
    # 5: ``CreateTask`` also names ``WorkTaskProposed`` (a run's agent's task, a proposal to the coordinator).
    # 6: ``LandTask`` is a write: the right to merge into the task's repository (``source_control:Merge``) decides.
    # 7: ``TakeOverWork``.
    # 8: ``StartRun`` also names ``WorkRunReminded``: a reminder starts nothing.
    version=8,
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
            id="path",
            personal=True,
            description="coordinator/<person>/<key>: a person's coordinator of a project, a workspace or an "
            "organisation, placed there.",
        ),
        ResourceType(
            MASTER,
            id="opaque",
            personal=True,
            description="master/<person>: a person's Master, placed in its organisation.",
        ),
        ResourceType(
            COORDINATOR_SETTINGS,
            id="singleton",
            description="coordinator_settings/-: Settings > Coordinators of an organisation (recipes, limits, home "
            "project).",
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
        _action(
            "ArchiveTask",
            "write",
            TASK,
            "archive_task",
            "unarchive_task",
            "check_sandboxes",
            description="Archive a task, or take it back; look into its sandboxes before (check_sandboxes), for work "
            "that goes with them.",
        ),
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
            "write",
            TASK,
            "land_task",
            "discard_landing",
            "open_pull_request",
            description="Land a task's work, or retry or discard its landing, or open its pull request again. It "
            "needs source_control:Merge on the task's repository too (with no repository: ApproveStage).",
        ),
        _action(
            "TakeOverWork",
            "admin",
            TASK,
            "take_over_work",
            description="Take over the work of a person who left the workspace: from their sandbox to the task's branch "
            "or files. Never their session, their chat or their logins.",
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
        # Coordinators and Masters: each person's own.
        _action(
            "GetCoordinator",
            "read",
            (COORDINATOR, MASTER),
            "list_coordinators",
            "get_coordinator",
            "read_coordinator_log",
            "list_coordinator_threads",
            "list_coordinator_proposals",
            "list_coordinator_requests",
            "get_master",
            "list_master_requests",
            "read_master_output",
            description="Read one's own coordinator or Master: its state, its conversation, its threads, proposals and "
            "requests.",
        ),
        _action(
            "TalkToCoordinator",
            "write",
            (COORDINATOR, MASTER),
            "talk_to_coordinator",
            "mark_coordinator_read",
            "wake_coordinator",
            "open_coordinator_thread",
            "close_coordinator_thread",
            "start_master",
            "new_master",
            "stop_master",
            "agent_tools",
            "agent_operation",
            description="Talk to one's own coordinator or Master: a message, the read mark, a wake, a thread; start, "
            "renew or stop one's Master. Its agent session's tools over MCP (agent_tools, agent_operation) are its "
            "person's call too: each runs as the agent's account.",
        ),
        _action(
            "ConfigureCoordinator",
            "write",
            COORDINATOR,
            "configure_coordinator",
            description="Switch one's own coordinator on (the consent that its account acts for one) or off, and "
            "set its profile.",
        ),
        _action(
            "ApproveRequest",
            "admin",
            (COORDINATOR, MASTER, PROJECT),
            "approve_coordinator_request",
            "decline_coordinator_request",
            "approve_master_request",
            "deny_master_request",
            description="Answer a coordinator's or a Master's request: steps, a Master's write, a secret. A person "
            "on their own (builtin.self); on a project, for the requests its people may not do themselves.",
        ),
        _action(
            "UpdateCoordinatorSettings",
            "admin",
            COORDINATOR_SETTINGS,
            "get_coordinator_settings",
            "update_coordinator_settings",
            description="Settings > Coordinators of an organisation: recipes, limits and the home project.",
        ),
    ),
)

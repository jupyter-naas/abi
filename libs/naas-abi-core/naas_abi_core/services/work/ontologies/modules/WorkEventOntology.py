"""The audit events of ``work`` (``EventService.emit``): one event type for
each write and admin action, emitted by the operations that action
authorizes, the operation named in ``operation``. A person's own operations
record it through ``WorkService._record``; a coordinator's writes for its
person (``CheckedTaskAgents``) record it as ``coordinator_<write>``, and a
run's agent's writes on its own task (``WorkService.agent_task``) as
``agent_<operation>``. A coordinator's settled proposal's writes record it as
``proposal_<write>`` (``OrganisationProposalTasks``).

Ids only: no event holds a title, a description, a note's or a message's
text, a file's content, a tool's arguments or a secret."""

from __future__ import annotations

import datetime
from typing import Annotated, Any, ClassVar

from pydantic import Field

from naas_abi_core.services.event.ontologies.modules.EventOntology import (
    LogProcess,
    RDFEntity,
)

_NS = "http://ontology.naas.ai/abi/work/"

# A recorded attribute (``WorkService._record``) -> the event's field and its
# property. An attribute not named here is not recorded.
_FIELDS: dict[str, tuple[str, str]] = {
    "workspace": ("workspace_id", "workspaceId"),
    "project": ("project_id", "projectId"),
    "task": ("task_id", "taskId"),
    "run": ("run_id", "runId"),
    "workflow": ("workflow_id", "workflowId"),
    "schedule": ("schedule_id", "scheduleId"),
    "note": ("note_id", "noteId"),
    "file": ("file_id", "fileId"),
    "other": ("other_task_id", "otherTaskId"),
    "kind": ("link_kind", "linkKind"),
    "source": ("source", "source"),
    "target": ("target", "target"),
    "reopen": ("reopen", "reopen"),
    "coordinator": ("coordinator", "coordinator"),
    "person": ("person", "person"),
    "thread": ("thread_id", "threadId"),
    "entry": ("entry_id", "entryId"),
    "request": ("request_number", "requestNumber"),
    "state": ("state", "state"),
    "enabled": ("enabled", "enabled"),
    "owner": ("owner", "owner"),
    "organisation": ("organisation", "organisation"),
    "home_project": ("home_project", "homeProject"),
    "session": ("session_id", "sessionId"),
    "tool": ("tool", "tool"),
    "made": ("made", "made"),
    "proposal": ("proposal_id", "proposalId"),
}
_BOOLEANS = frozenset({"reopen", "enabled"})


class _WorkEvent(LogProcess, RDFEntity):
    _property_uris: ClassVar[dict] = {
        "created": "http://purl.org/dc/terms/created",
        "created_at": "http://ontology.naas.ai/abi/createdAt",
        "creator": "http://purl.org/dc/terms/creator",
        "label": "http://www.w3.org/2000/01/rdf-schema#label",
        "user": f"{_NS}user",
        "operation": f"{_NS}operation",
        **{name: f"{_NS}{uri}" for name, uri in _FIELDS.values()},
    }
    _object_properties: ClassVar[set[str]] = set()

    created_at: (
        Annotated[datetime.datetime, Field(description="When the event occurred.")]
        | None
    ) = None
    label: Annotated[str, Field(description="Label of the resource.")] | None = None
    created: (
        Annotated[
            datetime.datetime, Field(description="Date of creation of the resource.")
        ]
        | None
    ) = None
    creator: (
        Annotated[
            Any, Field(description="An entity responsible for making the resource.")
        ]
        | None
    ) = None
    user: Annotated[str, Field(description="The principal whose act it is.")] | None = (
        None
    )
    operation: (
        Annotated[str, Field(description="The operation that recorded it.")] | None
    ) = None
    workspace_id: Annotated[str, Field(description="The workspace.")] | None = None
    project_id: Annotated[str, Field(description="The project.")] | None = None
    task_id: Annotated[str, Field(description="The task.")] | None = None
    run_id: Annotated[str, Field(description="The run.")] | None = None
    workflow_id: Annotated[str, Field(description="The workflow.")] | None = None
    schedule_id: Annotated[str, Field(description="The schedule.")] | None = None
    note_id: Annotated[str, Field(description="The note (never its text).")] | None = (
        None
    )
    file_id: (
        Annotated[str, Field(description="The file (never its content).")] | None
    ) = None
    other_task_id: (
        Annotated[
            str, Field(description="The other task of a link, or a subtask's parent.")
        ]
        | None
    ) = None
    link_kind: Annotated[str, Field(description="The kind of a link.")] | None = None
    source: (
        Annotated[
            str,
            Field(description="Where it came from: a stage, or a schedule's project."),
        ]
        | None
    ) = None
    target: (
        Annotated[
            str, Field(description="The stage it went to, or the task a note went to.")
        ]
        | None
    ) = None
    reopen: (
        Annotated[bool, Field(description="Whether a landing reopened the task.")]
        | None
    ) = None
    coordinator: Annotated[str, Field(description="The coordinator's key.")] | None = (
        None
    )
    person: (
        Annotated[
            str, Field(description="The person whose coordinator or Master it is.")
        ]
        | None
    ) = None
    thread_id: Annotated[str, Field(description="The conversation thread.")] | None = (
        None
    )
    entry_id: (
        Annotated[str, Field(description="The conversation entry (never its text).")]
        | None
    ) = None
    request_number: Annotated[str, Field(description="The request.")] | None = None
    state: (
        Annotated[str, Field(description="The request's state after the answer.")]
        | None
    ) = None
    enabled: (
        Annotated[bool, Field(description="Whether the coordinator is on.")] | None
    ) = None
    owner: Annotated[str, Field(description="The schedule's new owner.")] | None = None
    organisation: Annotated[str, Field(description="The organisation.")] | None = None
    home_project: (
        Annotated[str, Field(description="The organisation's home project.")] | None
    ) = None
    session_id: Annotated[str, Field(description="The agent session.")] | None = None
    tool: (
        Annotated[
            str, Field(description="The name of the tool called (never its arguments).")
        ]
        | None
    ) = None
    made: (
        Annotated[str, Field(description="The tasks it made, comma-separated.")] | None
    ) = None
    proposal_id: Annotated[str, Field(description="The proposal it made.")] | None = (
        None
    )


class WorkProjectCreated(_WorkEvent):
    """A person created a project in a workspace. (``CreateProject``)"""

    _class_uri: ClassVar[str] = f"{_NS}WorkProjectCreated"
    _name: ClassVar[str] = "WorkProjectCreated"


class WorkProjectUpdated(_WorkEvent):
    """A person changed a project. (``UpdateProject``)"""

    _class_uri: ClassVar[str] = f"{_NS}WorkProjectUpdated"
    _name: ClassVar[str] = "WorkProjectUpdated"


class WorkProjectDeleted(_WorkEvent):
    """A person deleted a project with its tasks. (``DeleteProject``)"""

    _class_uri: ClassVar[str] = f"{_NS}WorkProjectDeleted"
    _name: ClassVar[str] = "WorkProjectDeleted"


class WorkProjectImported(_WorkEvent):
    """A person imported a project from another tracker. Its operation is not served yet: the import records this event when it is. (``ImportProject``)"""

    _class_uri: ClassVar[str] = f"{_NS}WorkProjectImported"
    _name: ClassVar[str] = "WorkProjectImported"


class WorkTaskCreated(_WorkEvent):
    """A person, or a coordinator for its person, made a task or a subtask. (``CreateTask``)"""

    _class_uri: ClassVar[str] = f"{_NS}WorkTaskCreated"
    _name: ClassVar[str] = "WorkTaskCreated"


class WorkTaskProposed(_WorkEvent):
    """A run's agent, for its owner, proposed a task in a project whose
    coordinator is on: a proposal (``proposal_id``) and no task yet, until the
    coordinator settles it (``proposal_file``). (``CreateTask``)"""

    _class_uri: ClassVar[str] = f"{_NS}WorkTaskProposed"
    _name: ClassVar[str] = "WorkTaskProposed"


class WorkTaskUpdated(_WorkEvent):
    """A person changed a task's fields. (``UpdateTask``)"""

    _class_uri: ClassVar[str] = f"{_NS}WorkTaskUpdated"
    _name: ClassVar[str] = "WorkTaskUpdated"


class WorkTaskMoved(_WorkEvent):
    """A person, or a coordinator for its person, moved a task to another stage, or sent it back with a note. (``MoveTask``)"""

    _class_uri: ClassVar[str] = f"{_NS}WorkTaskMoved"
    _name: ClassVar[str] = "WorkTaskMoved"


class WorkStageApproved(_WorkEvent):
    """A person approved the stage of a task that needs an approval. (``ApproveStage``)"""

    _class_uri: ClassVar[str] = f"{_NS}WorkStageApproved"
    _name: ClassVar[str] = "WorkStageApproved"


class WorkTaskArchived(_WorkEvent):
    """A person archived a task, or took it out of the archive. (``ArchiveTask``)"""

    _class_uri: ClassVar[str] = f"{_NS}WorkTaskArchived"
    _name: ClassVar[str] = "WorkTaskArchived"


class WorkTaskDeleted(_WorkEvent):
    """A person deleted a task. (``DeleteTask``)"""

    _class_uri: ClassVar[str] = f"{_NS}WorkTaskDeleted"
    _name: ClassVar[str] = "WorkTaskDeleted"


class WorkNoteAdded(_WorkEvent):
    """A person, or a coordinator for its person, added a note to a task: its id, never its text. (``AddNote``)"""

    _class_uri: ClassVar[str] = f"{_NS}WorkNoteAdded"
    _name: ClassVar[str] = "WorkNoteAdded"


class WorkTaskFileChanged(_WorkEvent):
    """A person added a file to a task, or removed one: its id, never its content. (``AddFile``)"""

    _class_uri: ClassVar[str] = f"{_NS}WorkTaskFileChanged"
    _name: ClassVar[str] = "WorkTaskFileChanged"


class WorkTasksLinked(_WorkEvent):
    """A person, or a coordinator for its person, linked two tasks, or removed their link. (``LinkTasks``)"""

    _class_uri: ClassVar[str] = f"{_NS}WorkTasksLinked"
    _name: ClassVar[str] = "WorkTasksLinked"


class WorkLandingChanged(_WorkEvent):
    """A person, or a coordinator for its person, landed a task's branch, retried or discarded its landing, or opened its pull request again. (``LandTask``)"""

    _class_uri: ClassVar[str] = f"{_NS}WorkLandingChanged"
    _name: ClassVar[str] = "WorkLandingChanged"


class WorkTaskTakenOver(_WorkEvent):
    """An administrator took over the work of a person who left the workspace: the task is theirs now. (``TakeOverWork``)"""

    _class_uri: ClassVar[str] = f"{_NS}WorkTaskTakenOver"
    _name: ClassVar[str] = "WorkTaskTakenOver"


class WorkRunStarted(_WorkEvent):
    """An agent started on a task, or went on with its session: started by a person or by a coordinator for its person, or by a move of the task that one of them made. (``StartRun``)"""

    _class_uri: ClassVar[str] = f"{_NS}WorkRunStarted"
    _name: ClassVar[str] = "WorkRunStarted"


class WorkRunReminded(_WorkEvent):
    """A coordinator, for its person, reminded an agent that works on a task. (``StartRun``)"""

    _class_uri: ClassVar[str] = f"{_NS}WorkRunReminded"
    _name: ClassVar[str] = "WorkRunReminded"


class WorkRunStopped(_WorkEvent):
    """A person stopped a run of a task. (``StopRun``)"""

    _class_uri: ClassVar[str] = f"{_NS}WorkRunStopped"
    _name: ClassVar[str] = "WorkRunStopped"


class WorkWorkflowCreated(_WorkEvent):
    """A person created a workflow in a workspace. (``CreateWorkflow``)"""

    _class_uri: ClassVar[str] = f"{_NS}WorkWorkflowCreated"
    _name: ClassVar[str] = "WorkWorkflowCreated"


class WorkWorkflowUpdated(_WorkEvent):
    """A person changed a workflow, or made it the workspace's default. (``UpdateWorkflow``)"""

    _class_uri: ClassVar[str] = f"{_NS}WorkWorkflowUpdated"
    _name: ClassVar[str] = "WorkWorkflowUpdated"


class WorkWorkflowDeleted(_WorkEvent):
    """A person deleted a workflow. (``DeleteWorkflow``)"""

    _class_uri: ClassVar[str] = f"{_NS}WorkWorkflowDeleted"
    _name: ClassVar[str] = "WorkWorkflowDeleted"


class WorkScheduleCreated(_WorkEvent):
    """A person created a schedule in a project. (``CreateSchedule``)"""

    _class_uri: ClassVar[str] = f"{_NS}WorkScheduleCreated"
    _name: ClassVar[str] = "WorkScheduleCreated"


class WorkScheduleUpdated(_WorkEvent):
    """A person changed, paused, resumed, ran now or handed over a schedule, or added or removed one of its files. (``UpdateSchedule``)"""

    _class_uri: ClassVar[str] = f"{_NS}WorkScheduleUpdated"
    _name: ClassVar[str] = "WorkScheduleUpdated"


class WorkScheduleDeleted(_WorkEvent):
    """A person deleted a schedule. (``DeleteSchedule``)"""

    _class_uri: ClassVar[str] = f"{_NS}WorkScheduleDeleted"
    _name: ClassVar[str] = "WorkScheduleDeleted"


class WorkCoordinatorConfigured(_WorkEvent):
    """A person switched their own coordinator on or off. (``ConfigureCoordinator``)"""

    _class_uri: ClassVar[str] = f"{_NS}WorkCoordinatorConfigured"
    _name: ClassVar[str] = "WorkCoordinatorConfigured"


class WorkCoordinatorTalk(_WorkEvent):
    """A person, or a session of their coordinator or Master, acted on that agent: a message, a wake, a thread opened or closed, a Master started, renewed or stopped, or a tool called. Ids and the tool's name, never a message's text or a tool's arguments. (``TalkToCoordinator``)"""

    _class_uri: ClassVar[str] = f"{_NS}WorkCoordinatorTalk"
    _name: ClassVar[str] = "WorkCoordinatorTalk"


class WorkRequestAnswered(_WorkEvent):
    """A person approved or declined a request of a coordinator or a Master. (``ApproveRequest``)"""

    _class_uri: ClassVar[str] = f"{_NS}WorkRequestAnswered"
    _name: ClassVar[str] = "WorkRequestAnswered"


class WorkCoordinatorSettingsUpdated(_WorkEvent):
    """An organisation's admin changed Settings > Coordinators. (``UpdateCoordinatorSettings``)"""

    _class_uri: ClassVar[str] = f"{_NS}WorkCoordinatorSettingsUpdated"
    _name: ClassVar[str] = "WorkCoordinatorSettingsUpdated"


# Each operation -> its event type. An operation not named here records none.
OPERATION_EVENTS: dict[str, type[_WorkEvent]] = {
    "create_project": WorkProjectCreated,
    "update_project": WorkProjectUpdated,
    "delete_project": WorkProjectDeleted,
    "create_task": WorkTaskCreated,
    "coordinator_new_task": WorkTaskCreated,
    "coordinator_subtask": WorkTaskCreated,
    "agent_create_task": WorkTaskCreated,
    "proposal_file": WorkTaskCreated,
    "proposal_subtask": WorkTaskCreated,
    "agent_add_subtask": WorkTaskCreated,
    "agent_split": WorkTaskCreated,
    "update_task": WorkTaskUpdated,
    "agent_describe": WorkTaskUpdated,
    "agent_summary": WorkTaskUpdated,
    "agent_workflow": WorkTaskUpdated,
    "request_choose_landing": WorkTaskUpdated,
    "request_lift_hold": WorkTaskUpdated,
    "move_task": WorkTaskMoved,
    "send_back": WorkTaskMoved,
    "coordinator_move": WorkTaskMoved,
    "agent_move": WorkTaskMoved,
    "agent_approve": WorkTaskMoved,
    "approve_stage": WorkTaskMoved,
    "request_move": WorkTaskMoved,
    "start_move": WorkTaskMoved,
    "coordinator_start_move": WorkTaskMoved,
    "master_start_move": WorkTaskMoved,
    "archive_task": WorkTaskArchived,
    "unarchive_task": WorkTaskArchived,
    "delete_task": WorkTaskDeleted,
    "add_note": WorkNoteAdded,
    "coordinator_note": WorkNoteAdded,
    "agent_note": WorkNoteAdded,
    "proposal_note": WorkNoteAdded,
    "agent_note_to": WorkNoteAdded,
    "agent_note_at": WorkNoteAdded,
    "add_file": WorkTaskFileChanged,
    "remove_file": WorkTaskFileChanged,
    "agent_upload_finish": WorkTaskFileChanged,
    "link_tasks": WorkTasksLinked,
    "unlink_tasks": WorkTasksLinked,
    "coordinator_link": WorkTasksLinked,
    "coordinator_unlink": WorkTasksLinked,
    "land_task": WorkLandingChanged,
    "discard_landing": WorkLandingChanged,
    "open_pull_request": WorkLandingChanged,
    "request_land": WorkLandingChanged,
    "take_over_work": WorkTaskTakenOver,
    "coordinator_retry_landing": WorkLandingChanged,
    "coordinator_reopen_pull": WorkLandingChanged,
    "start_run": WorkRunStarted,
    "resume_run": WorkRunStarted,
    "coordinator_start_run": WorkRunStarted,
    "coordinator_resume_run": WorkRunStarted,
    "master_start_run": WorkRunStarted,
    "master_resume_run": WorkRunStarted,
    "coordinator_remind": WorkRunReminded,
    "stop_run": WorkRunStopped,
    "coordinator_stop_run": WorkRunStopped,
    "master_stop_run": WorkRunStopped,
    "create_workflow": WorkWorkflowCreated,
    "update_workflow": WorkWorkflowUpdated,
    "set_default_workflow": WorkWorkflowUpdated,
    "delete_workflow": WorkWorkflowDeleted,
    "create_schedule": WorkScheduleCreated,
    "update_schedule": WorkScheduleUpdated,
    "pause_schedule": WorkScheduleUpdated,
    "resume_schedule": WorkScheduleUpdated,
    "run_schedule": WorkScheduleUpdated,
    "hand_over_schedule": WorkScheduleUpdated,
    "add_schedule_file": WorkScheduleUpdated,
    "remove_schedule_file": WorkScheduleUpdated,
    "delete_schedule": WorkScheduleDeleted,
    "configure_coordinator": WorkCoordinatorConfigured,
    "talk_to_coordinator": WorkCoordinatorTalk,
    "wake_coordinator": WorkCoordinatorTalk,
    "open_coordinator_thread": WorkCoordinatorTalk,
    "close_coordinator_thread": WorkCoordinatorTalk,
    "start_master": WorkCoordinatorTalk,
    "new_master": WorkCoordinatorTalk,
    "stop_master": WorkCoordinatorTalk,
    "call_tool": WorkCoordinatorTalk,
    "approve_coordinator_request": WorkRequestAnswered,
    "decline_coordinator_request": WorkRequestAnswered,
    "approve_master_request": WorkRequestAnswered,
    "deny_master_request": WorkRequestAnswered,
    "update_coordinator_settings": WorkCoordinatorSettingsUpdated,
}


def work_event(
    operation: str, attributes: dict[str, Any], user: str | None
) -> _WorkEvent | None:
    """The event of ``operation`` with the recorded ``attributes`` it names
    (ids, as text), or None when the operation records none."""
    event_type = OPERATION_EVENTS.get(operation)
    if event_type is None:
        return None
    if (
        operation == "agent_create_task"
        and not attributes.get("made")
        and attributes.get("proposal") is not None
    ):
        # A project whose coordinator is on: a proposal, and no task yet.
        event_type = WorkTaskProposed
    return event_type(user=user, operation=operation, **_ids(attributes))


def _ids(attributes: dict[str, Any]) -> dict[str, Any]:
    """The fields of an event that ``attributes`` name."""
    fields: dict[str, Any] = {}
    for key, value in attributes.items():
        named = _FIELDS.get(key)
        if named is None or value is None:
            continue
        if key in _BOOLEANS:
            fields[named[0]] = bool(value)
        elif isinstance(value, (list, tuple)):
            fields[named[0]] = ",".join(str(v) for v in value)
        else:
            fields[named[0]] = str(value)
    return fields


def work_events(
    operation: str, attributes: dict[str, Any], user: str | None
) -> list[_WorkEvent]:
    """The events of ``operation``: its own, and ``WorkStageApproved`` with it
    when ``attributes`` say that the move approved a stage (``approves``: it
    crossed a gate that needs ``work:ApproveStage``)."""
    own = work_event(operation, attributes, user)
    events = [own] if own is not None else []
    if attributes.get("approves"):
        events.append(
            WorkStageApproved(user=user, operation=operation, **_ids(attributes))
        )
    return events

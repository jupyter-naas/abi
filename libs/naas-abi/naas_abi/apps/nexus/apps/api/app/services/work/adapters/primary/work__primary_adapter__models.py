"""The shapes of ``/api/work``: what a route takes and what it gives back.

A request model forbids fields it does not name: no body names a workspace, a
project or an owner (they come from the path and from the stored objects), and a
body that tries is a 422. A response model is the ``Work`` port's model of the
same name (``naas_abi_core.services.work.WorkPorts``), read from its attributes.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from naas_abi_core.services.work.schedules.domain.models import MAX_CRON, MAX_TITLE, MAX_ZONE
from pydantic import BaseModel, ConfigDict, Field

# The largest id the document stores keep (a signed 64-bit integer).
MAX_ID = 2**63 - 1
SHORT = 256
LONG = 1_000_000


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Response(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# -- projects ------------------------------------------------------------------------


class NewProjectRequest(_Request):
    name: str = Field(min_length=1, max_length=SHORT)
    instructions: str = Field(default="", max_length=LONG)
    setup: str = Field(default="", max_length=LONG)
    use_workspace: bool = True
    use_organisation: bool = True
    pull_requests: bool = True
    default_branch: str | None = Field(default=None, min_length=1, max_length=SHORT)


class ProjectChangesRequest(_Request):
    """The fields to change; a field left out (or null) is kept. ``workflow_id`` puts
    the project's new tasks on that workflow of its workspace."""

    name: str | None = Field(default=None, min_length=1, max_length=SHORT)
    instructions: str | None = Field(default=None, max_length=LONG)
    setup: str | None = Field(default=None, max_length=LONG)
    use_workspace: bool | None = None
    use_organisation: bool | None = None
    workflow_id: int | None = Field(default=None, ge=1, le=MAX_ID)
    pull_requests: bool | None = None
    issues: bool | None = None
    default_branch: str | None = Field(default=None, min_length=1, max_length=SHORT)


class ProjectResponse(_Response):
    id: int
    workspace_id: str
    name: str
    instructions: str
    setup: str
    use_workspace: bool
    use_organisation: bool
    workflow_id: int | None
    pull_requests: bool
    issues: bool
    default_branch: str | None
    version: int


class ProjectList(BaseModel):
    items: list[ProjectResponse]


# -- tasks ---------------------------------------------------------------------------


class NewTaskRequest(_Request):
    """``stage``: a column of its workflow (none: the first). ``workflow_id``: a
    workflow of the project's workspace (none: the project's). ``idempotency_key``:
    a repeat in the same project gives back the task the first call made."""

    title: str = Field(min_length=1, max_length=SHORT * 4)
    description: str = Field(default="", max_length=LONG)
    stage: str | None = Field(default=None, min_length=1, max_length=SHORT)
    links: list[str] = Field(default_factory=list, max_length=100)
    workflow_id: int | None = Field(default=None, ge=1, le=MAX_ID)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=SHORT)


class TaskChangesRequest(_Request):
    """The fields to change; a field left out (or null) is kept. ``versions``: the
    edit count (``edits`` of the task) each changed text field was read at; a field
    edited since is refused (409)."""

    title: str | None = Field(default=None, min_length=1, max_length=SHORT * 4)
    description: str | None = Field(default=None, max_length=LONG)
    links: list[str] | None = Field(default=None, max_length=100)
    summary: str | None = Field(default=None, max_length=LONG)
    versions: dict[str, int] | None = None


class MoveRequest(_Request):
    """To ``stage``; ``before``: the task it goes in front of (none: the column's end)."""

    stage: str = Field(min_length=1, max_length=SHORT)
    before: int | None = Field(default=None, ge=1, le=MAX_ID)


class ApproveRequest(_Request):
    """Over the edge of the task's column that waits for you: to ``stage``, or the
    only one."""

    stage: str | None = Field(default=None, min_length=1, max_length=SHORT)


class NoteRequest(_Request):
    body: str = Field(min_length=1, max_length=LONG)


class LinkRequest(_Request):
    """The task comes after ``other_id``: it starts (``starts``) or lands (``lands``)
    after it."""

    other_id: int = Field(ge=1, le=MAX_ID)
    kind: Literal["starts", "lands"] = "starts"


class RunRequest(_Request):
    """The agent of the task's workflow to start (its id in the workflow)."""

    agent: str = Field(min_length=1, max_length=SHORT)


class TaskResponse(_Response):
    id: int
    project_id: int
    workspace_id: str
    title: str
    description: str
    stage: str
    rank: float
    created_at: datetime
    updated_at: datetime
    workflow_id: int | None
    parent_id: int | None
    subtask_ids: list[int]
    agents: list[str]
    archived_at: datetime | None
    owner_id: str | None
    summary: str
    links: list[str]
    idempotency_key: str | None
    version: int
    edits: dict[str, int]


class NoteResponse(_Response):
    id: int
    task_id: int
    author: str
    kind: str
    body: str
    created_at: datetime
    by_id: str | None
    by_name: str | None


class FileResponse(_Response):
    id: int
    task_id: int
    name: str
    content_type: str
    size: int
    sha256: str
    added_at: datetime
    added_by: str


class LinkResponse(_Response):
    """``title`` and ``project`` are null for a task the caller may not see."""

    other_id: int
    kind: str
    landed: bool
    title: str | None
    project: str | None


class EventResponse(_Response):
    id: str
    task_id: int
    kind: str
    author: str
    at: datetime
    by_id: str | None
    by_name: str | None
    source: str | None
    target: str | None
    field: str | None


class RunResponse(_Response):
    id: str
    task_id: int
    agent: str
    column: str
    status: str
    started_at: datetime
    session_id: str | None
    ended_at: datetime | None
    error: str | None
    asked_at: datetime | None = None  # its last start or resume: its current stay began then


class TaskDetailResponse(_Response):
    """The task panel: the task with its notes, files, links, history and runs."""

    task: TaskResponse
    notes: list[NoteResponse]
    files: list[FileResponse]
    links: list[LinkResponse]
    history: list[EventResponse]
    runs: list[RunResponse]


class BoardResponse(_Response):
    """The tasks the caller may see, in column then in-column order (archived ones
    newest first)."""

    tasks: list[TaskResponse]


class NoteList(BaseModel):
    items: list[NoteResponse]


class FileList(BaseModel):
    items: list[FileResponse]


class LinkList(BaseModel):
    items: list[LinkResponse]


class EventList(BaseModel):
    items: list[EventResponse]


class RunList(BaseModel):
    items: list[RunResponse]


# -- workflows -----------------------------------------------------------------------


class NewWorkflowRequest(_Request):
    """A new workflow, a copy of ``copy_of`` when given."""

    name: str | None = Field(default=None, min_length=1, max_length=SHORT)
    copy_of: int | None = Field(default=None, ge=1, le=MAX_ID)


class WorkflowChangesRequest(_Request):
    """The whole workflow (``definition``, as a read gives it), and the ``version`` it
    was read at: a workflow changed since is refused (409)."""

    definition: dict[str, Any]
    version: int = Field(ge=0, le=MAX_ID)


class WorkflowResponse(_Response):
    """``definition``: the columns, agents, edges and limits, as the workflow codec
    writes them."""

    id: int
    workspace_id: str
    name: str
    default: bool
    definition: dict[str, Any]
    owner_id: str | None
    version: int


class WorkflowList(BaseModel):
    items: list[WorkflowResponse]


# -- schedules -----------------------------------------------------------------------

# A schedule's title (each run adds its date to it), cron expression and zone, at most:
# the schedules domain's limits.
SCHEDULE_TITLE = MAX_TITLE
CRON = MAX_CRON
ZONE = MAX_ZONE
# The fields a change can empty (``ScheduleChangesRequest.clear``).
ClearableField = Literal["workflow_id", "stage", "target", "new_from", "choice"]


class ScheduleChoiceModel(_Request):
    """The start agent's provider, model and effort for each run's task."""

    provider: str = Field(min_length=1, max_length=SHORT)
    model: str | None = Field(default=None, min_length=1, max_length=SHORT)
    effort: str | None = Field(default=None, min_length=1, max_length=SHORT)


class NewScheduleRequest(_Request):
    """A schedule of the path's project; its owner is the caller. ``cron``: five fields
    (minute hour day-of-month month day-of-week) or a macro such as ``@daily``, in
    ``timezone`` (an IANA name). ``workflow_id``: a workflow of the workspace (none: the
    project's). ``stage``: the column each run's task starts in (none: the first).
    Nothing runs at once: the first run is the first due time after now."""

    title: str = Field(min_length=1, max_length=SCHEDULE_TITLE)
    cron: str = Field(min_length=1, max_length=CRON)
    timezone: str = Field(min_length=1, max_length=ZONE)
    description: str = Field(default="", max_length=LONG)
    workflow_id: int | None = Field(default=None, ge=1, le=MAX_ID)
    stage: str | None = Field(default=None, min_length=1, max_length=SHORT)
    links: list[str] = Field(default_factory=list, max_length=100)
    target: str | None = Field(default=None, min_length=1, max_length=SHORT)
    lands: bool = True
    new_branch: bool = False
    new_from: str | None = Field(default=None, min_length=1, max_length=SHORT)
    choice: ScheduleChoiceModel | None = None
    paused: bool = False


class ScheduleChangesRequest(_Request):
    """The fields to change; a field left out (or null) is kept. ``clear`` names the
    fields to empty. ``project_id`` moves the schedule to another project of its
    workspace, where the caller needs ``CreateSchedule`` too. ``version``: the version
    the caller read; a schedule changed since is refused (409, with the stored one).
    New times (``cron``, ``timezone``) start from now."""

    title: str | None = Field(default=None, min_length=1, max_length=SCHEDULE_TITLE)
    description: str | None = Field(default=None, max_length=LONG)
    cron: str | None = Field(default=None, min_length=1, max_length=CRON)
    timezone: str | None = Field(default=None, min_length=1, max_length=ZONE)
    project_id: int | None = Field(default=None, ge=1, le=MAX_ID)
    workflow_id: int | None = Field(default=None, ge=1, le=MAX_ID)
    stage: str | None = Field(default=None, min_length=1, max_length=SHORT)
    links: list[str] | None = Field(default=None, max_length=100)
    target: str | None = Field(default=None, min_length=1, max_length=SHORT)
    lands: bool | None = None
    new_branch: bool | None = None
    new_from: str | None = Field(default=None, min_length=1, max_length=SHORT)
    choice: ScheduleChoiceModel | None = None
    clear: list[ClearableField] = Field(default_factory=list, max_length=5)
    version: int | None = Field(default=None, ge=0, le=MAX_ID)


class HandOverRequest(_Request):
    """The person the schedule and the tasks of its next runs go to: they must work on
    its project (``work:CreateTask`` there)."""

    owner_id: str = Field(min_length=1, max_length=SHORT)


class ScheduleChoiceResponse(_Response):
    provider: str
    model: str | None
    effort: str | None


class ScheduleFileResponse(_Response):
    id: int
    schedule_id: int
    name: str
    content_type: str
    size: int
    sha256: str
    added_at: datetime


class ScheduleRunResponse(_Response):
    """What the latest due time handled came to: ``created #N``, ``skipped: #N still
    open``, ``failed: <reason>`` or ``caught up``. ``task_id``: the task it made or the
    open one it skipped for."""

    due: datetime
    at: datetime
    outcome: str
    task_id: int | None


class ScheduleResponse(_Response):
    """``paused_reason``: why the work service paused it (its owner no longer works on
    its project), null for one paused by hand. ``next_run``: null while paused."""

    id: int
    project_id: int
    workspace_id: str
    title: str
    cron: str
    timezone: str
    created_at: datetime
    updated_at: datetime
    description: str
    workflow_id: int | None
    stage: str | None
    links: list[str]
    target: str | None
    lands: bool
    new_branch: bool
    new_from: str | None
    choice: ScheduleChoiceResponse | None
    paused: bool
    paused_reason: str | None
    owner_id: str | None
    next_run: datetime | None
    last_run: ScheduleRunResponse | None
    latest_task: int | None
    files: list[ScheduleFileResponse]
    version: int


class ScheduleList(BaseModel):
    items: list[ScheduleResponse]


class SchedulePreviewResponse(BaseModel):
    """The next due times of the expression in the zone, oldest first."""

    due: list[datetime]


# -- errors --------------------------------------------------------------------------


class ErrorDetail(BaseModel):
    """``code``: ``INVALID`` (422; ``field``: the request's field it is about, when
    the route knows it), ``CONFLICT`` (409), ``BUSY`` (409: a schedule's run now while
    the task of its last run, ``task_id``, is open), ``UNAVAILABLE`` (503, retry after
    ``Retry-After`` seconds), ``UNKNOWN`` (504: the call began and its result is not
    known; read the resource before a retry). A conflict gives the stored ``version``
    (and a task's ``edits``) when the caller may read it."""

    code: str
    message: str
    version: int | None = None
    edits: dict[str, int] | None = None
    task_id: int | None = None
    field: str | None = None


class ValidationIssue(BaseModel):
    """One fault of a request of the wrong shape, as FastAPI gives it (its own 422)."""

    loc: list[str | int]
    msg: str
    type: str
    input: Any = None
    ctx: dict[str, Any] | None = None


class ErrorResponse(BaseModel):
    """``detail``: an error of the work service (``ErrorDetail``), a message (403,
    404), or the faults of a request of the wrong shape (FastAPI's 422: a list)."""

    detail: ErrorDetail | str | list[ValidationIssue]

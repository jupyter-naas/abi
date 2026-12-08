"""The shapes of ``/api/work``: what a route takes and what it gives back.

A request model forbids fields it does not name: no body names a workspace, a
project or an owner (they come from the path and from the stored objects), and a
body that tries is a 422. A response model is the ``Work`` port's model of the
same name (``naas_abi_core.services.work.WorkPorts``), read from its attributes.

``allowed``: the ``work:`` actions the caller may perform on the resource, by their
bare names (``work__primary_adapter__allowed``). The pages hide the write actions that
are not in it; the service still decides each write.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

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
    allowed: list[str] = Field(
        default_factory=list,
        description="The caller's actions on the project (GetProject, UpdateProject, "
        "DeleteProject) and CreateTask when it may make a task in it.",
    )


class ProjectList(BaseModel):
    items: list[ProjectResponse]
    allowed: list[str] = Field(
        default_factory=list,
        description="CreateProject, when the caller may make a project in the workspace.",
    )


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
    allowed: list[str] | None = Field(
        default=None,
        description="The caller's actions on the task, given by its read (GET a task); "
        "null on the board (see the board's allowed) and in the answer of a write.",
    )


class NoteResponse(_Response):
    id: int
    task_id: int
    author: str
    kind: str
    body: str
    created_at: datetime
    by_id: str | None = Field(description="Who did it: a Nexus user's id, or a service account's.")
    by_name: str | None = Field(
        description="Their name as Nexus names them now; null for a person the caller may not "
        "see (one who left, one of another workspace)."
    )
    by_you: bool = Field(default=False, description="Whether the caller did it.")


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
    by_id: str | None = Field(description="Who did it: a Nexus user's id, or a service account's.")
    by_name: str | None = Field(
        description="Their name as Nexus names them now; null for a person the caller may not "
        "see (one who left, one of another workspace)."
    )
    by_you: bool = Field(default=False, description="Whether the caller did it.")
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
    """The task panel: the task with its notes, files, links, history and runs. ``you``:
    the caller's id as a task's ``owner_id`` and a run's agent session owner give it."""

    task: TaskResponse
    notes: list[NoteResponse]
    files: list[FileResponse]
    links: list[LinkResponse]
    history: list[EventResponse]
    runs: list[RunResponse]
    you: str | None = Field(
        default=None, description="The caller's id as a task's owner_id gives it."
    )


class TaskStateResponse(_Response):
    """What a board card shows of a task beyond the task itself. ``held``: why the work
    service no longer starts its agents by itself (null: not held). ``after``: the tasks
    it comes after that have not landed; ``after_hold``: what they hold back now
    (``starts``: its build, ``lands``: its landing, null: nothing). ``runs``: the newest
    run of each agent of the column it is in, newest first. No time tells a run of this
    stay in the column from a run of an earlier stay there."""

    task_id: int
    held: str | None = None
    after: list[int] = Field(default_factory=list)
    after_hold: str | None = None
    runs: list[RunResponse] = Field(default_factory=list)


class BoardResponse(_Response):
    """The tasks the caller may see, in column then in-column order (archived ones
    newest first). ``allowed``: by project id, the caller's actions on the project's
    tasks (decided on its new task's name, as roles give them); a grant or a refusal on
    one task alone shows in that task's own read. ``states``: one per task, in the same
    order (an archived task's holds nothing and runs nothing). ``you``: the caller's id as
    a task's ``owner_id`` gives it (their IAM principal, not their Nexus user id)."""

    tasks: list[TaskResponse]
    allowed: dict[int, list[str]] = Field(default_factory=dict)
    states: list[TaskStateResponse] = Field(default_factory=list)
    you: str | None = Field(
        default=None, description="The caller's id as a task's owner_id gives it."
    )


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
    allowed: list[str] = Field(
        default_factory=list,
        description="The caller's actions on the workflow (GetWorkflow, UpdateWorkflow, "
        "DeleteWorkflow).",
    )


class WorkflowList(BaseModel):
    items: list[WorkflowResponse]
    allowed: list[str] = Field(
        default_factory=list,
        description="CreateWorkflow, when the caller may make a workflow in the workspace.",
    )


class WorkflowLimits(BaseModel):
    """What the editor may build: at most ``columns`` columns, and ``agents_per_column``
    agents in a column."""

    columns: int
    agents_per_column: int


class RecipeOption(BaseModel):
    """An agent profile the caller may choose for a recipe: ``models``, the models of it
    that the workspace offers (a profile runs one: none when the workspace does not
    offer it); ``efforts``, the efforts its program takes (none: no effort setting)."""

    id: str
    name: str
    models: list[str]
    efforts: list[str]


class WorkflowOptionsResponse(BaseModel):
    """What the workflow editor offers: the limits of a workflow, and the agent profiles
    the caller may use in the workspace (none without the ``agent_session`` service, or
    for a caller who may not use agent sessions there). ``providers``: the profile that
    each agent provider id names (``services.work.profiles``), as a recipe saved before
    recipes named profiles gives it (``claude``)."""

    limits: WorkflowLimits
    profiles: list[RecipeOption]
    providers: dict[str, str] = {}


# -- errors --------------------------------------------------------------------------


class ErrorDetail(BaseModel):
    """``code``: ``INVALID`` (422), ``CONFLICT`` (409), ``UNAVAILABLE`` (503, retry
    after ``Retry-After`` seconds), ``UNKNOWN`` (504: the call began and its result
    is not known; read the resource before a retry). A conflict gives the stored
    ``version`` (and a task's ``edits``) when the caller may read it."""

    code: str
    message: str
    version: int | None = None
    edits: dict[str, int] | None = None
    element: str | None = Field(
        default=None,
        description="With INVALID: the part of a workflow the refusal names "
        "(column:<id>, agent:<id>, edge:<from>:<to>, workflow).",
    )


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

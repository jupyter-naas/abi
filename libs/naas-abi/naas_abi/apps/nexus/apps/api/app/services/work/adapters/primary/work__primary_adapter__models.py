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
from typing import Any, ClassVar, Literal

from naas_abi_core.services.work.api_routes import unknown_fields
from naas_abi_core.services.work.schedules.domain.models import MAX_CRON, MAX_TITLE, MAX_ZONE
from pydantic import BaseModel, ConfigDict, Field, model_validator

# The largest id the document stores keep (a signed 64-bit integer).
MAX_ID = 2**63 - 1
SHORT = 256
LONG = 1_000_000


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Changes(_Request):
    """A PATCH body: a field the route does not change is refused (422), naming the
    route that changes it (a task's ``stage``: its move), never taken as nothing to
    change."""

    ROUTE: ClassVar[str] = ""

    @model_validator(mode="before")
    @classmethod
    def _known_fields(cls, data: Any) -> Any:
        if isinstance(data, dict):
            refused = unknown_fields(cls.ROUTE, data, cls.model_fields)
            if refused is not None:
                raise ValueError(refused)
        return data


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
    repository: str | None = Field(
        default=None,
        max_length=SHORT,
        description="The source_control id of the repository its tasks land in "
        "(acme/app, github:acme/app): you must read it there.",
    )


class ProjectChangesRequest(_Changes):
    """The fields to change; a field left out (or null) is kept. ``workflow_id`` puts
    the project's new tasks on that workflow of its workspace. ``repository``: the
    ``source_control`` id of the repository its tasks land in, which the caller must
    read there (a repository of a named forge must be placed in the workspace); ``""``
    clears it. ``default_branch``: where its tasks with no branch chosen land; ``""``
    clears it, and they land on the repository's default branch."""

    name: str | None = Field(default=None, min_length=1, max_length=SHORT)
    instructions: str | None = Field(default=None, max_length=LONG)
    setup: str | None = Field(default=None, max_length=LONG)
    use_workspace: bool | None = None
    use_organisation: bool | None = None
    workflow_id: int | None = Field(default=None, ge=1, le=MAX_ID)
    pull_requests: bool | None = None
    issues: bool | None = None
    default_branch: str | None = Field(default=None, max_length=SHORT)
    repository: str | None = Field(default=None, max_length=SHORT)

    ROUTE: ClassVar[str] = "/api/work/projects/{project_id}"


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
    repository: str | None = None
    unprotected: str | None = Field(
        default=None,
        description="Why a branch its tasks land on is not protected on the forge; null: each one is "
        "(`protected`), the forge did not answer yet, or it names no repository. The work service tries again.",
    )
    protected: bool = Field(
        default=False,
        description="The forge protects each branch its tasks land on, by its last answer. False with no "
        "`unprotected`: not known yet, as in the answer of a write.",
    )
    allowed: list[str] = Field(
        default_factory=list,
        description="The caller's actions on the project (GetProject, UpdateProject, "
        "DeleteProject), CreateTask when it may make a task in it, and CreateSchedule "
        "when it may make a schedule in it.",
    )


class ProjectList(BaseModel):
    items: list[ProjectResponse]
    allowed: list[str] = Field(
        default_factory=list,
        description="CreateProject, when the caller may make a project in the workspace.",
    )


class RepositoryOption(BaseModel):
    id: str = Field(
        description="As a project names it: acme/app, or github:acme/app on a named forge."
    )
    forge: str = Field(description="The forge's name; empty: the default forge.")
    forge_label: str = Field(
        description="The forge to a reader: its name, or the host of the default forge (empty: it has none)."
    )
    default_branch: str | None
    url: str | None = Field(description="Its page on the forge; null: it has none.")
    empty: bool = Field(description="It has no branch yet: a project can't name it.")
    in_workspace: bool = Field(description="It is placed in this workspace.")


class ForgeName(BaseModel):
    forge: str
    label: str


class RepositoryList(BaseModel):
    available: bool = Field(description="False: the engine has no source control.")
    items: list[RepositoryOption] = Field(default_factory=list)
    unanswered: list[ForgeName] = Field(
        default_factory=list,
        description="The forges that did not answer: their repositories are not in the list.",
    )


class BranchOption(BaseModel):
    name: str
    default: bool


class RepositoryBranches(BaseModel):
    repository: str
    default_branch: str | None = Field(description="Null: the forge names none the caller may see.")
    items: list[BranchOption]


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


class TaskChangesRequest(_Changes):
    """The fields to change; a field left out (or null) is kept. ``versions``: the
    edit count (``edits`` of the task) each changed text field was read at; a field
    edited since is refused (409)."""

    title: str | None = Field(default=None, min_length=1, max_length=SHORT * 4)
    description: str | None = Field(default=None, max_length=LONG)
    links: list[str] | None = Field(default=None, max_length=100)
    summary: str | None = Field(default=None, max_length=LONG)
    versions: dict[str, int] | None = None

    ROUTE: ClassVar[str] = "/api/work/tasks/{task_id}"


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


class LineCommentRequest(_Request):
    """A comment on lines of a file of the task's changes. The service checks it with
    the board's rules (a path inside the repository, at most 500 lines, ``text`` with
    one text line for each line it covers)."""

    path: str = Field(min_length=1, max_length=1_000)
    side: Literal["new", "old"] = "new"
    line: int = Field(ge=1, le=10_000_000)
    end_line: int | None = Field(default=None, ge=1, le=10_000_000)
    commit: str = Field(min_length=7, max_length=64, description="The branch head it is made on.")
    text: str = Field(max_length=20_000)
    body: str = Field(min_length=1, max_length=20_000)


class SendBackRequest(_Request):
    """One note (``body``, which may be empty with comments, and ``comments``), then a
    move of the task back to its build column. ``idempotency_key``: a repeat writes no
    second note and moves the task at most once."""

    body: str = Field(default="", max_length=LONG)
    comments: list[LineCommentRequest] = Field(default_factory=list, max_length=100)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=SHORT)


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
    lands: bool | None = Field(
        default=None,
        description="A move into the column that lands lands it, which needs `LandTask` in "
        "`allowed`: its landing is on, it has not landed, and its project names a repository. "
        "null: the engine does not say.",
    )
    allowed: list[str] | None = Field(
        default=None,
        description="The caller's actions on the task, given by its read (GET a task); "
        "null on the board (see the board's allowed) and in the answer of a write.",
    )


class LineCommentResponse(_Response):
    path: str
    side: str = Field(
        description="new: lines of the branch; old: removed lines, numbered as in the base."
    )
    line: int
    end_line: int | None
    commit: str = Field(description="The branch head it was made on.")
    text: str = Field(description="The lines it quotes, one text line for each.")
    body: str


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
    comments: list[LineCommentResponse] = Field(
        default_factory=list, description="Comments pinned to lines of the task's changes."
    )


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
    ahead: int | None = None  # ``waiting`` for a free place: how many starts are ahead of it


class LandingResponse(_Response):
    """A task's latest landing: ``status`` is landing, landed, failed, conflict,
    not_landed, discarding or discarded. ``nothing``: why it is landed with nothing on a
    branch (``no_repository``: the project names none, so the work is only in the task's
    sandbox and files); null for any other landing."""

    task_id: int
    status: str
    branch: str
    started_at: datetime
    base: str | None = None
    commit: str | None = None
    error: str | None = None
    ended_at: datetime | None = None
    git_refused: bool = False
    pull_request: str | None = None
    pull_number: int | None = None
    waiting: str | None = None
    branch_note: str | None = None
    version: int = 0
    nothing: str | None = None


class PullRequestCheckResponse(_Response):
    name: str
    state: str
    link: str | None = None


class PullRequestResponse(_Response):
    """A task's pull request as the forge last answered; ``number`` null: none, and
    ``reason`` says why."""

    task_id: int
    number: int | None = None
    url: str | None = None
    state: str | None = None
    repository: str | None = None
    head: str | None = None
    base: str | None = None
    head_commit: str | None = None
    mergeable: bool | None = None
    checks: list[PullRequestCheckResponse] = Field(default_factory=list)
    reason: str | None = None
    failed: bool = False
    read_at: datetime | None = None
    updated_at: datetime | None = None
    held_reason: str | None = None
    version: int = 0


class TaskLandingResponse(_Response):
    """A task's landing and its pull request, each null when it has none."""

    task_id: int
    landing: LandingResponse | None = None
    pull_request: PullRequestResponse | None = None
    opening: bool = False
    starting: bool = False
    lands: bool | None = Field(
        default=None,
        description="Whether its landing is on: its work lands in the column that lands. "
        "Off, that column keeps its work until it is discarded. Null: the engine does not say.",
    )


class LandRequest(_Request):
    reopen: bool = Field(
        default=False,
        description="Reopen its pull request, closed on the forge without a merge, first.",
    )


class KeptSandboxResponse(_Response):
    """The sandbox of a run that stays once its task finished, or once its person left the
    workspace (``left``). ``why``: only_copy, unpushed, unread, landing, failed, conflict,
    not_landed or in_work; null: not looked into yet. ``taking``: its work is being taken over
    now; ``refused``: why the last take-over did not end. ``only_copy``: whether it holds work
    that is nowhere else: only the look before an archive or a delete says it; null: not
    known."""

    run_id: str
    agent: str
    why: str | None = None
    left: bool = False
    taking: bool = False
    refused: str | None = None
    only_copy: bool | None = None


class SandboxList(BaseModel):
    items: list[KeptSandboxResponse]


class TakeOverResponse(_Response):
    """What a take-over saved: ``commit`` on ``branch``, or ``file`` in the task's files.
    ``left``: what stays only in the old sandbox, which is then kept. ``running``: it goes on,
    and the task's ``kept`` follows it."""

    task_id: int
    running: bool = False
    branch: str | None = None
    commit: str | None = None
    file: str | None = None
    left: list[str] = Field(default_factory=list)


class TaskDetailResponse(_Response):
    """The task panel: the task with its notes, files, links, history and runs, and the
    sandboxes that stay (``kept``). ``you``:
    the caller's id as a task's ``owner_id`` and a run's agent session owner give it."""

    task: TaskResponse
    notes: list[NoteResponse]
    files: list[FileResponse]
    links: list[LinkResponse]
    history: list[EventResponse]
    runs: list[RunResponse]
    kept: list[KeptSandboxResponse] = Field(default_factory=list)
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


class ChangedFileResponse(_Response):
    path: str
    status: str = Field(description="As the forge says: added, modified, removed, renamed...")
    additions: int
    deletions: int
    patch: str | None = Field(
        description="The unified diff of the file; null for a binary file, a file over a "
        "limit, or a file the forge gave none for."
    )
    old_path: str | None
    binary: bool = Field(
        description="The forge's patch says the file is binary (Forgejo, GitLab). GitHub gives "
        "no patch for a binary file: there it is false, and the patch is null."
    )
    too_large: bool = Field(description="Its patch is over a limit, so it is left out.")


class ChangesResponse(_Response):
    """The task's branch (at ``head``) against ``base`` (at its head now, ``base_commit``,
    compared from their merge base), or since round ``since``. ``truncated``: files are missing. With nothing to show, ``nothing``
    says why (``nothing``, ``landed`` with its ``commit``, ``gone``, ``no_repository``,
    ``unpushed``) and ``reason`` says it to a reader."""

    task_id: int
    files: list[ChangedFileResponse]
    branch: str | None
    base: str | None
    head: str | None
    base_commit: str | None
    since: int | None
    truncated: bool
    nothing: str | None
    reason: str | None
    commit: str | None


class RoundResponse(_Response):
    number: int
    task_id: int
    author: str = Field(description="Who sent the task back: an agent's id, you or work.")
    at: datetime
    source: str = Field(description="The column it was sent back from.")
    target: str = Field(description="Its build column.")
    by_id: str | None
    by_name: str | None
    by_you: bool = False
    head: str | None = Field(
        description="The head commit of the task's branch when it was sent back; null when "
        "it was not read."
    )
    note: NoteResponse | None


class RoundList(BaseModel):
    items: list[RoundResponse]


class SentBackResponse(BaseModel):
    note: NoteResponse
    task: TaskResponse
    repeated: bool = Field(
        default=False,
        description="An earlier call with the same idempotency_key did it all: this one wrote "
        "nothing and moved nothing.",
    )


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


class ScheduleChangesRequest(_Changes):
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

    ROUTE: ClassVar[str] = "/api/work/schedules/{schedule_id}"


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
    its project), null for one paused by hand. ``next_run``: null while paused.
    ``owner_name``: the owner's name, for a caller who may list the workspace's members
    (else null); ``owner_is_you``: the caller owns it."""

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
    owner_name: str | None = None
    owner_is_you: bool = False
    allowed: list[str] = Field(
        default_factory=list,
        description="The caller's actions on the schedule (GetSchedule, UpdateSchedule, "
        "DeleteSchedule).",
    )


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

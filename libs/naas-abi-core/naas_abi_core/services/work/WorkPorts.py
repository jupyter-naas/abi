"""The work service's primary port, `Work`, with its plain models and errors, and its `History` secondary port.

`Work` is what the NATS primary adapter, the Nexus routes and the SDK client call. It is sync, as every kernel
service is: `WorkService` binds it in the process that holds the work lease, and a NATS client can bind it in every
other process. Its models hold plain values only (str, int, float, bool, None, datetime, bytes, and tuples and dicts
of them), so a client can carry them over the wire.

Each operation acts for the caller of the call's `CallContext`, and checks the caller's `work:<Action>` on the stored
resource. A request names a resource by its id only: the project of a task and the workspace of a project come from
the stored documents, never from the request. A workspace id names a Nexus workspace (`nexus:workspace/<id>`).

Errors: `WorkUnavailable` (retriable: this process does not serve now, and did nothing), `WorkUnknown` (not
retriable as is: the call began, and whether it was done is not known), `WorkNotFound`, `WorkInvalid` (the work rules
refuse the request; the message says what to change), `WorkConflict` (the resource changed since it was read; its
`version` is the stored one when known), `WorkBusy` (a schedule's run now, while the task of its last run is open). A
refused action raises IAM's `PermissionDeniedError`, or `WorkNotFound` when the caller may not see the resource.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from naas_abi_core.services.agent_session.AgentSessionPorts import (
        SessionEventStream,
    )


class WorkError(Exception):
    """An error of the work service."""


class WorkUnavailable(WorkError):
    """This process does not serve the work service now: another holds the work lease, or this one starts. Retriable:
    try again after a short wait, or call the process that serves."""

    retriable = True


class WorkUnknown(WorkError):
    """The call began, but its result is not known: the work service did not answer in time, or stopped serving
    while it ran. It may be done, in part or in full. Not retriable as is: read the resource to see what was done, or
    repeat a create with the same idempotency key."""

    retriable = False


class WorkNotFound(WorkError, LookupError):
    """No such resource, or the caller may not see it."""


class WorkInvalid(WorkError, ValueError):
    """The work rules refuse the request: the message says what to change. `element`: the part of a workflow it names,
    when a workflow's change is refused for one: `column:<id>`, `agent:<id>`, `edge:<from>:<to>`, or `workflow` (its
    own fields)."""

    def __init__(self, message: str = "", *, element: str | None = None) -> None:
        super().__init__(message)
        self.element = element


class WorkConflict(WorkError):
    """The resource changed since it was read: read it again, then retry. `version`: the version of the resource as
    it is stored now (`Project.version`, `Task.version`, `Workflow.version`), when the service knows it. An edit
    conflict of `update_task` is a field's (`Task.edits`, not `Task.version`): its `version` is None."""

    def __init__(self, message: str = "", *, version: int | None = None) -> None:
        super().__init__(message)
        self.version = version


class WorkBusy(WorkError):
    """A schedule's run now, refused: the task its last run made is still open (`task_id`). Run it again once that
    task is in its final column or archived."""

    def __init__(self, message: str = "", *, task_id: int | None = None) -> None:
        super().__init__(message)
        self.task_id = task_id


# Projects


@dataclass(frozen=True)
class Project:
    id: int
    workspace_id: str
    name: str
    instructions: str = ""
    setup: str = ""
    use_workspace: bool = True
    use_organisation: bool = True
    workflow_id: int | None = None
    pull_requests: bool = True
    issues: bool = False
    default_branch: str | None = None
    version: int = 0


@dataclass(frozen=True)
class NewProject:
    name: str
    instructions: str = ""
    setup: str = ""
    use_workspace: bool = True
    use_organisation: bool = True
    pull_requests: bool = True
    default_branch: str | None = None


@dataclass(frozen=True)
class ProjectChanges:
    """The fields to change; None keeps a field. `workflow_id` puts the project's new tasks on that workflow."""

    name: str | None = None
    instructions: str | None = None
    setup: str | None = None
    use_workspace: bool | None = None
    use_organisation: bool | None = None
    workflow_id: int | None = None
    pull_requests: bool | None = None
    issues: bool | None = None
    default_branch: str | None = None


# Tasks


@dataclass(frozen=True)
class Task:
    id: int
    project_id: int
    workspace_id: str
    title: str
    description: str
    stage: str
    rank: float
    created_at: datetime
    updated_at: datetime
    workflow_id: int | None = None
    parent_id: int | None = None
    subtask_ids: tuple[int, ...] = ()
    agents: tuple[str, ...] = ()  # the agent sessions on it, newest first
    archived_at: datetime | None = None
    owner_id: str | None = None
    summary: str = ""
    links: tuple[str, ...] = ()  # the URLs written on it
    idempotency_key: str | None = None
    version: int = 0
    # How many times each text field was edited: the version an edit of it starts from (`TaskChanges.versions`).
    edits: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class NewTask:
    """`stage`: a column of its workflow; None: the workflow's first. `workflow_id`: None, its project's.
    `idempotency_key`: the work that makes it; a repeat gets the task it made. The service keys it by project."""

    title: str
    description: str = ""
    stage: str | None = None
    links: tuple[str, ...] = ()
    workflow_id: int | None = None
    idempotency_key: str | None = None


@dataclass(frozen=True)
class TaskChanges:
    """The fields to change; None keeps a field. `versions`: the edit count each changed text field was read at
    (`Task.edits`): an edit of a field changed since is refused."""

    title: str | None = None
    description: str | None = None
    links: tuple[str, ...] | None = None
    summary: str | None = None
    versions: dict[str, int] | None = None


@dataclass(frozen=True)
class Note:
    id: int
    task_id: int
    author: str  # an agent's id in the workflow, "you" or "work"
    kind: str
    body: str
    created_at: datetime
    by_id: str | None = None  # who wrote one signed "you"
    by_name: str | None = None


@dataclass(frozen=True)
class File:
    id: int
    task_id: int
    name: str
    content_type: str
    size: int
    sha256: str
    added_at: datetime
    added_by: str


@dataclass(frozen=True)
class FileContent:
    file: File
    data: bytes


@dataclass(frozen=True)
class Link:
    """The task comes after `other_id`. Title and project are None for a task the caller may not see."""

    other_id: int
    kind: str
    landed: bool
    title: str | None = None
    project: str | None = None


@dataclass(frozen=True)
class Event:
    """One line of a task's history."""

    id: str
    task_id: int
    kind: str
    author: str
    at: datetime
    by_id: str | None = None
    by_name: str | None = None
    source: str | None = None
    target: str | None = None
    field: str | None = None


@dataclass(frozen=True)
class Run:
    """One agent session of a stage on a task."""

    id: str
    task_id: int
    agent: str
    column: str
    status: str
    started_at: datetime
    session_id: str | None = None
    ended_at: datetime | None = None
    error: str | None = None
    asked_at: datetime | None = (
        None  # its last start or resume: its current stay began then
    )


@dataclass(frozen=True)
class TaskDetail:
    task: Task
    notes: tuple[Note, ...] = ()
    files: tuple[File, ...] = ()
    links: tuple[Link, ...] = ()  # the tasks it comes after
    history: tuple[Event, ...] = ()
    runs: tuple[Run, ...] = ()


@dataclass(frozen=True)
class TaskState:
    """What a board card shows of a task beyond the task itself: read with the board only.

    `held`: why the work service no longer starts agents on it by itself (a limit, agents that disagree, landings
    refused), until a person moves it or starts one of its agents; None when it is not held. `after`: the tasks it comes
    after that have not landed, sorted; `after_hold`: what they hold back where it is now, its build (`starts`) or its
    landing (`lands`), or None. `runs`: the newest run of each agent of the column it is in, newest first; no time
    tells a run of this stay in the column from a run of an earlier stay there."""

    task_id: int
    held: str | None = None
    after: tuple[int, ...] = ()
    after_hold: str | None = None
    runs: tuple[Run, ...] = ()


@dataclass(frozen=True)
class Board:
    """The tasks the caller may see, in column then in-column order (archived ones newest first), and the state of
    each (`states`, in the same order)."""

    tasks: tuple[Task, ...] = ()
    states: tuple[TaskState, ...] = ()


# A board read that names tasks (`Work.board(task_ids=...)`) names this many at most.
MAX_BOARD_TASK_IDS = 100


# Workflows


@dataclass(frozen=True)
class Workflow:
    """`definition`: the workflow as the workflow codec writes it (columns, agents, edges, limits)."""

    id: int
    workspace_id: str
    name: str
    default: bool
    definition: dict[str, Any]
    owner_id: str | None = None
    version: int = 0


# Schedules


@dataclass(frozen=True)
class ScheduleChoice:
    """The start agent's provider, model and effort for each run's task."""

    provider: str
    model: str | None = None
    effort: str | None = None


@dataclass(frozen=True)
class ScheduleFile:
    """A file of a schedule: each run's task gets a copy."""

    id: int
    schedule_id: int
    name: str
    content_type: str
    size: int
    sha256: str
    added_at: datetime


@dataclass(frozen=True)
class ScheduleFileContent:
    file: ScheduleFile
    data: bytes


@dataclass(frozen=True)
class ScheduleRun:
    """What the latest due time handled came to: `created #N`, `skipped: #N still open`, `failed: <reason>` or
    `caught up`. `task_id`: the task it made or the open one it skipped for; None for a failure."""

    due: datetime
    at: datetime
    outcome: str
    task_id: int | None = None


@dataclass(frozen=True)
class Schedule:
    """A schedule of a project: a template for tasks, and the times (a 5-field cron expression in an IANA zone) to
    make one from it. Each run's task belongs to `owner_id`. `paused_reason`: why the work service paused it (its owner
    no longer works on its project), None for one paused by hand. `next_run`: None while paused."""

    id: int
    project_id: int
    workspace_id: str
    title: str
    cron: str
    timezone: str
    created_at: datetime
    updated_at: datetime
    description: str = ""
    workflow_id: int | None = None
    stage: str | None = None
    links: tuple[str, ...] = ()
    target: str | None = None
    lands: bool = True
    new_branch: bool = False
    new_from: str | None = None
    choice: ScheduleChoice | None = None
    paused: bool = False
    paused_reason: str | None = None
    owner_id: str | None = None
    next_run: datetime | None = None
    last_run: ScheduleRun | None = None
    latest_task: int | None = None
    files: tuple[ScheduleFile, ...] = ()
    version: int = 0


@dataclass(frozen=True)
class NewSchedule:
    """`workflow_id`: None, its project's. `stage`: the column each run's task starts in; None, the workflow's first.
    Nothing runs at once: the first run is the first due time after now."""

    title: str
    cron: str
    timezone: str
    description: str = ""
    workflow_id: int | None = None
    stage: str | None = None
    links: tuple[str, ...] = ()
    target: str | None = None
    lands: bool = True
    new_branch: bool = False
    new_from: str | None = None
    choice: ScheduleChoice | None = None
    paused: bool = False


# The fields of a schedule that `ScheduleChanges.clear` can empty.
CLEARABLE_SCHEDULE_FIELDS = frozenset(
    {"workflow_id", "stage", "target", "new_from", "choice"}
)


@dataclass(frozen=True)
class ScheduleChanges:
    """The fields to change; None keeps a field. `project_id` moves the schedule to another project of its workspace
    (its workflow is chosen again, unless the change names one). `clear` names the fields to empty
    (`CLEARABLE_SCHEDULE_FIELDS`): an empty workflow is the project's, an empty stage the workflow's first column.
    New times (`cron`, `timezone`) start from now."""

    title: str | None = None
    description: str | None = None
    cron: str | None = None
    timezone: str | None = None
    project_id: int | None = None
    workflow_id: int | None = None
    stage: str | None = None
    links: tuple[str, ...] | None = None
    target: str | None = None
    lands: bool | None = None
    new_branch: bool | None = None
    new_from: str | None = None
    choice: ScheduleChoice | None = None
    clear: tuple[str, ...] = ()


class Work(Protocol):
    """The work service's operations, for the caller of the call's `CallContext`."""

    # Projects
    def list_projects(self, workspace_id: str) -> list[Project]: ...
    def get_project(self, project_id: int) -> Project: ...
    def create_project(self, workspace_id: str, new: NewProject) -> Project: ...
    def update_project(self, project_id: int, changes: ProjectChanges) -> Project: ...
    def delete_project(self, project_id: int) -> None:
        """Refused while the project has tasks, archived ones included, or schedules, paused ones included."""
        ...

    # Tasks
    def board(
        self,
        workspace_id: str,
        project_id: int | None = None,
        stage: str | None = None,
        archived: bool = False,
        task_ids: Sequence[int] = (),
    ) -> Board:
        """The tasks of the board the caller may list, with their card states. `task_ids`: only these tasks (at most
        `MAX_BOARD_TASK_IDS`), read with their families and not with the rest of their projects, within the other
        filters; a task that does not exist, of another workspace (whoever reads), or that the caller may not list, is
        left out."""
        ...

    def get_task(self, task_id: int) -> TaskDetail: ...
    def create_task(self, project_id: int, new: NewTask) -> Task: ...
    def update_task(self, task_id: int, changes: TaskChanges) -> Task: ...
    def move_task(self, task_id: int, stage: str, before: int | None = None) -> Task:
        """A move over a `you` edge at or after the first column that builds (QA to Done, on Standard) approves a
        stage: it needs `ApproveStage` too. Ready to In progress starts the work: `MoveTask` is enough."""
        ...

    def archive_task(self, task_id: int) -> Task: ...
    def unarchive_task(self, task_id: int) -> Task: ...
    def delete_task(self, task_id: int) -> None: ...
    def add_note(self, task_id: int, body: str) -> Note: ...
    def add_file(
        self, task_id: int, name: str, content_type: str, data: bytes
    ) -> File: ...
    def read_file(self, task_id: int, file_id: int) -> FileContent: ...
    def remove_file(self, task_id: int, file_id: int) -> File:
        """Removes the file from the task (`AddFile`); returns the file removed."""
        ...

    def link_tasks(self, task_id: int, other_id: int, kind: str = "starts") -> Link:
        """The task comes after `other_id` (`kind`: "starts" or "lands")."""
        ...

    def unlink_tasks(self, task_id: int, other_id: int) -> None: ...
    def approve_stage(self, task_id: int, stage: str | None = None) -> Task:
        """Moves the task over the edge of its column that waits for you: to `stage`, or the only one."""
        ...

    # Runs
    def start_run(self, task_id: int, agent: str) -> Run: ...
    def stop_run(self, task_id: int, run_id: str) -> Run: ...
    def run_events(
        self, task_id: int, run_id: str, after_seq: int = 0
    ) -> SessionEventStream:
        """The events of the run's agent session while the run had it, after `after_seq` (`GetTask`): stored, then
        live; their `seq` can skip. Close the stream after use."""
        ...

    # Workflows
    def list_workflows(self, workspace_id: str) -> list[Workflow]: ...
    def get_workflow(self, workspace_id: str, workflow_id: int) -> Workflow: ...
    def create_workflow(
        self, workspace_id: str, name: str | None = None, copy_of: int | None = None
    ) -> Workflow: ...
    def update_workflow(
        self,
        workspace_id: str,
        workflow_id: int,
        definition: dict[str, Any],
        version: int,
    ) -> Workflow: ...
    def delete_workflow(self, workspace_id: str, workflow_id: int) -> None: ...
    def set_default_workflow(self, workspace_id: str, workflow_id: int) -> Workflow: ...

    # The work agents' tools over MCP (`runs.domain.agent_tools`): ABI's MCP route calls them for the session its
    # session key is bound to, as that session's owner. The agent's own person only: another caller gets no tool.
    def agent_tools(self, session_id: str) -> list[str]:
        """The names of the tools the agent session gets now: those of a live coordinator, thread or Master of the
        caller's; none for any other session."""
        ...

    def agent_operation(
        self, session_id: str, tool: str, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        """One call of a tool by the agent session, as the agent's account on behalf of its person: its answer, as
        JSON values. `WorkNotFound` for a session that is no live agent of the caller's (or a tool of another group);
        `WorkInvalid` for a refusal of the work rules (the message says why)."""
        ...


class WorkSchedules(Protocol):
    """The schedules' operations of `Work`, for the caller of the call's `CallContext`. A schedule is named by its id
    only: its project and its workspace come from its stored document. `ListSchedules` and `GetSchedule` read;
    `CreateSchedule`, `UpdateSchedule` (edit, pause, resume, run now, hand over, add or remove a file) and
    `DeleteSchedule` are admin."""

    def list_schedules(
        self, workspace_id: str, project_id: int | None = None
    ) -> list[Schedule]:
        """The schedules of the workspace's projects where the caller holds `ListSchedules` (of one project)."""
        ...

    def get_schedule(self, schedule_id: int) -> Schedule: ...
    def create_schedule(self, project_id: int, new: NewSchedule) -> Schedule:
        """Its owner is the caller: each run's task is theirs."""
        ...

    def update_schedule(
        self, schedule_id: int, changes: ScheduleChanges, version: int | None = None
    ) -> Schedule:
        """`version`: the version the caller read; a schedule stored since is `WorkConflict`, with the stored
        version. A move (`changes.project_id`) also needs `CreateSchedule` on the target project."""
        ...

    def pause_schedule(self, schedule_id: int) -> Schedule: ...
    def resume_schedule(self, schedule_id: int) -> Schedule:
        """Refused (`WorkInvalid`) while its owner does not work on its project."""
        ...

    def delete_schedule(self, schedule_id: int) -> None:
        """The tasks it made stay."""
        ...

    def run_schedule(self, schedule_id: int) -> Schedule:
        """Run now: a task, for its owner, under the rules of a due run. `WorkBusy` while the task of its last run is
        open; `WorkInvalid` when the board refuses (the reason is recorded as its last run)."""
        ...

    def hand_over_schedule(self, schedule_id: int, owner_id: str) -> Schedule:
        """It and the tasks its runs make from now on belong to `owner_id`, who must work on its project
        (`work:CreateTask`)."""
        ...

    def add_schedule_file(
        self, schedule_id: int, name: str, content_type: str, data: bytes
    ) -> ScheduleFile: ...
    def remove_schedule_file(self, schedule_id: int, file_id: int) -> ScheduleFile: ...
    def read_schedule_file(
        self, schedule_id: int, file_id: int
    ) -> ScheduleFileContent: ...
    def preview_schedule(
        self,
        workspace_id: str,
        cron: str,
        timezone: str,
        count: int = 3,
        project_id: int | None = None,
    ) -> list[datetime]:
        """The next `count` due times of a cron expression in a zone (`ListSchedules` in the workspace, or in
        `project_id`, a project of the workspace, when given). `WorkInvalid`, with why, for one that is wrong."""
        ...


class History(Protocol):
    """Who did what: one record per change a caller made through `Work`, after it is done."""

    def record(self, action: str, attributes: dict[str, Any]) -> None: ...


# Coordinators and Masters: each person's own (`WorkCoordinators`)

# The kinds of a coordinator, as its `key` names them: `project:<id>`, `workspace:<id>`, `organisation:<id>`.
COORDINATOR_KINDS = ("project", "workspace", "organisation")


@dataclass(frozen=True)
class CoordinatorRecipe:
    """What a coordinator or a Master runs: an agent provider (a profile of the `agent_session` service), and its
    model and effort; None is the agent's default."""

    provider: str
    model: str | None = None
    effort: str | None = None


@dataclass(frozen=True)
class Coordinator:
    """One of the caller's coordinators: `key` names its place (`project:3`, `workspace:w1`, `organisation:o1`), and its
    person is the caller. `recipe`: what it runs, its own or the default of its kind (`inherits`). `live`: its agent
    session runs; else it sleeps until something wakes it. `error`: why its last start failed, or why it stopped
    (its person lost the right to it, its consent was revoked). `unread`: the entries of its chat its person has not
    read; `escalations` among them; `open_items`, `proposals` and `requests`: what it still has to do, its open
    proposals, and its open requests to its person."""

    key: str
    kind: str
    label: str
    enabled: bool
    recipe: CoordinatorRecipe
    inherits: bool
    live: bool
    starting: bool
    session_id: str | None = None
    resumes: bool = False
    queued: int = 0
    error: str | None = None
    unread: int = 0
    escalations: int = 0
    open_items: int = 0
    proposals: int = 0
    requests: int = 0
    workspace_id: str | None = None  # its workspace's id; None for the organisation's
    project_id: int | None = None  # a project coordinator's project


@dataclass(frozen=True)
class CoordinatorLogEntry:
    """One entry of a coordinator's chat, or of one of its threads (`thread_id`). `kind`: `you` (its person's message),
    `reply`, `woke`, `action`, `escalation`, `message` (from or to another coordinator, or its Master), `proposal`,
    `request`, `master` or `thread`. `details`: the fields of a `proposal`, `request`, `master` or `thread` entry
    (`settled`, `request`, `master`, `thread`), as JSON values."""

    id: int
    kind: str
    text: str
    at: datetime
    author: str | None = None
    recipient: str | None = None
    task_id: int | None = None
    thread_id: int | None = None
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CoordinatorLog:
    """A page of a chat, oldest first: `more` when older entries remain. `read_up_to`: the read mark, the newest entry
    its person has read; `unread`: how many entries after it are news to them."""

    entries: tuple[CoordinatorLogEntry, ...] = ()
    more: bool = False
    read_up_to: int = 0
    unread: int = 0


@dataclass(frozen=True)
class CoordinatorThread:
    """A thread of one of the caller's coordinators (`coordinator`, its key): its own agent on a few projects and tasks.
    `status`: `open`, `wrapped_up` or `closed`. `opener`: the name of who opened it. `live`, `starting`, `session_id`
    and `error`: its agent's run."""

    id: int
    coordinator: str
    title: str
    status: str
    opened_at: datetime
    updated_at: datetime
    opener: str = ""
    summary: str = ""
    ended_at: datetime | None = None
    project_ids: tuple[int, ...] = ()
    task_ids: tuple[int, ...] = ()
    unread: int = 0
    live: bool = False
    starting: bool = False
    session_id: str | None = None
    error: str | None = None


@dataclass(frozen=True)
class CoordinatorProposal:
    """A task that an agent filed for a project coordinator to settle: from the task `origin_id`, by the agent `by`.
    `state`: `open`, or how it was settled (`filed`, `folded`, `subtask`, `dropped`), with the task it became or went
    into (`task_id`)."""

    id: int
    project_id: int
    origin_id: int
    by: str
    title: str
    description: str
    at: datetime
    state: str = "open"
    task_id: int | None = None
    reason: str | None = None


@dataclass(frozen=True)
class CoordinatorRequest:
    """What a coordinator (`coordinator`, its place: `project:3`) asked its person (`person`) to approve: steps on a
    task (`steps`, as `move:done`, `landing:off`), or a Master of its own (`kind` `master`), and what they do, in words
    (`says`: "move it to Done"). `needs`: the rights its person doesn't hold, by step (`landing:off`), or
    `approve:<column>` for a move over a gate (QA to Done, on Standard): a request approver of the project settles it
    then. `yours`: the caller is its person. `may_approve`, `may_decline`: what the caller may do with it.
    `workspace_id`: its coordinator's workspace (None for the organisation's), where a change of it is recorded."""

    id: int
    person: str
    kind: str
    reason: str
    state: str
    at: datetime
    task_id: int | None = None
    steps: tuple[str, ...] = ()
    needs: tuple[str, ...] = ()
    coordinator: str = ""
    settled_at: datetime | None = None
    outcome: str | None = None
    ran: int = 0
    settled_by: str | None = None
    yours: bool = False
    may_approve: bool = False
    may_decline: bool = False
    says: str = ""
    workspace_id: str | None = None


@dataclass(frozen=True)
class MasterState:
    """The caller's own Master in an organisation: `live`, `starting`, its agent session, the project it runs in, its
    recipe, whether a Start picks its last conversation up again (`resumes`), and why its last start failed."""

    live: bool
    starting: bool
    session_id: str | None = None
    project_id: int | None = None
    provider: str | None = None
    model: str | None = None
    effort: str | None = None
    resumes: bool = False
    error: str | None = None


@dataclass(frozen=True)
class MasterRequest:
    """A write a Master asked for: a `work` API call (`action`: `kind` `api`, `method`, `path`, `body`) or a git command
    (`kind` `git`, `project_id`, `task_id`, `argv`), as JSON values. `person`: whose Master asked (`master`, its label:
    `Master`, or its coordinator's). `state`: `pending`, `approved`, `denied` or `expired`; once an approved one ran,
    `finished_at`, its HTTP `status` or git's exit `code`, and `error`. Its output is read alone
    (`read_master_output`, when `has_output`)."""

    id: int
    person: str
    master: str
    action: dict[str, Any]
    why: str
    created_at: datetime
    expires_at: datetime
    state: str = "pending"
    comment: str | None = None
    decided_at: datetime | None = None
    decided_by: str | None = None
    finished_at: datetime | None = None
    status: int | None = None
    code: int | None = None
    error: str | None = None
    has_output: bool = False
    needs: tuple[str, ...] = ()
    yours: bool = False
    may_approve: bool = False
    may_decline: bool = False


@dataclass(frozen=True)
class CoordinatorSettings:
    """Settings › Coordinators of an organisation: the default recipe of each kind of coordinator and of the Masters,
    the wait timeout and the idle stop (minutes), the quiet time (minutes; 0 is never), the open threads of a
    coordinator, and the home project, where the organisation coordinators and the Masters run. `version`: the
    version read; an update over a newer one is `WorkConflict`."""

    project_recipe: CoordinatorRecipe
    workspace_recipe: CoordinatorRecipe
    organisation_recipe: CoordinatorRecipe
    master_recipe: CoordinatorRecipe
    wait_timeout_minutes: int
    idle_stop_minutes: int
    quiet_minutes: int
    max_open_threads: int
    home_project: int | None = None
    version: int = 0


class WorkCoordinators(Protocol):
    """The operations on each person's coordinators and Master, for the caller of the call's `CallContext`.

    A coordinator is named by its place alone (`coordinator`: `project:3`, `workspace:w1`, `organisation:o1`): its
    person is always the caller, never a request field, and another person's coordinator does not exist for them
    (`WorkNotFound`). An organisation's requests, Masters and settings are named by a workspace of it (`workspace_id`);
    a request by its id in that organisation. Actions: `GetCoordinator` (read: a coordinator, its chat, threads and
    proposals; the requests; the Master and its requests), `TalkToCoordinator` (write: a message, the read mark, a
    wake, a thread opened or closed; the Master's Start, New and Stop), `ConfigureCoordinator` (write: the switch and
    the recipe), `ApproveRequest` (admin: a request approved or declined; a Master's write approved or denied), and
    `UpdateCoordinatorSettings` (admin, on the organisation: its settings read and changed)."""

    # Coordinators
    def list_coordinators(self, workspace_id: str) -> list[Coordinator]:
        """The caller's coordinators seen from the workspace: their organisation's, the workspace's, then each of its
        projects' that the caller may read."""
        ...

    def get_coordinator(self, coordinator: str) -> Coordinator: ...
    def configure_coordinator(
        self,
        coordinator: str,
        enabled: bool,
        recipe: CoordinatorRecipe | None = None,
    ) -> Coordinator:
        """Switches it on (the caller's consent that its account acts for them, given in their own call) or off (the
        consent revoked, it stops), with its recipe (None: the default of its kind)."""
        ...

    def read_coordinator_log(
        self,
        coordinator: str,
        thread_id: int | None = None,
        before: int | None = None,
        limit: int = 50,
    ) -> CoordinatorLog:
        """A page of its chat (or of a thread of it): the newest `limit` entries before the entry `before`."""
        ...

    def mark_coordinator_read(
        self, coordinator: str, up_to: int, thread_id: int | None = None
    ) -> CoordinatorLog:
        """Its chat (or a thread of it) read up to the entry `up_to`: the read mark and the unread count, no entry."""
        ...

    def talk_to_coordinator(
        self, coordinator: str, text: str, thread_id: int | None = None
    ) -> CoordinatorLogEntry:
        """A message to it, or in one of its threads: it starts, if need be, to read it."""
        ...

    def wake_coordinator(self, coordinator: str) -> Coordinator: ...

    # Threads
    def list_coordinator_threads(self, coordinator: str) -> list[CoordinatorThread]: ...
    def open_coordinator_thread(
        self,
        coordinator: str,
        title: str,
        text: str,
        project_ids: Sequence[int] = (),
        task_ids: Sequence[int] = (),
    ) -> CoordinatorThread:
        """A new thread on its projects and tasks (the caller's own), whose agent starts on `text`."""
        ...

    def close_coordinator_thread(
        self, coordinator: str, thread_id: int
    ) -> CoordinatorThread: ...

    # Proposals
    def list_coordinator_proposals(self, coordinator: str) -> list[CoordinatorProposal]:
        """The open proposals of one of the caller's project coordinators."""
        ...

    # Requests
    def list_coordinator_requests(self, workspace_id: str) -> list[CoordinatorRequest]:
        """The open requests of the organisation's coordinators that the caller settles: their own coordinators', and
        those that need a right their person does not hold, where the caller is a request approver."""
        ...

    def approve_coordinator_request(
        self, workspace_id: str, request_id: int
    ) -> CoordinatorRequest:
        """Each step runs as the caller, who must be one who may approve it."""
        ...

    def decline_coordinator_request(
        self, workspace_id: str, request_id: int, reason: str | None = None
    ) -> CoordinatorRequest: ...

    # Masters
    def get_master(self, workspace_id: str) -> MasterState: ...
    def start_master(self, workspace_id: str) -> MasterState:
        """Picks its last conversation up again, or starts a fresh one."""
        ...

    def new_master(self, workspace_id: str) -> MasterState:
        """Stops the live one, then starts a fresh conversation."""
        ...

    def stop_master(self, workspace_id: str) -> MasterState: ...
    def list_master_requests(self, workspace_id: str) -> list[MasterRequest]:
        """The latest writes the caller's Masters asked for, and the pending ones the caller may approve as a
        request approver, newest first."""
        ...

    def approve_master_request(
        self, workspace_id: str, request_id: int, comment: str | None = None
    ) -> MasterRequest:
        """It runs once, as the caller."""
        ...

    def deny_master_request(
        self, workspace_id: str, request_id: int, comment: str | None = None
    ) -> MasterRequest: ...
    def read_master_output(self, workspace_id: str, request_id: int) -> str:
        """What an approved request printed; "" when nothing."""
        ...

    # Settings › Coordinators
    def get_coordinator_settings(self, workspace_id: str) -> CoordinatorSettings: ...
    def update_coordinator_settings(
        self, workspace_id: str, settings: CoordinatorSettings
    ) -> CoordinatorSettings: ...

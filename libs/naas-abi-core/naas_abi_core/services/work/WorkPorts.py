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
`version` is the stored one when known). A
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


class Work(Protocol):
    """The work service's operations, for the caller of the call's `CallContext`."""

    # Projects
    def list_projects(self, workspace_id: str) -> list[Project]: ...
    def get_project(self, project_id: int) -> Project: ...
    def create_project(self, workspace_id: str, new: NewProject) -> Project: ...
    def update_project(self, project_id: int, changes: ProjectChanges) -> Project: ...
    def delete_project(self, project_id: int) -> None:
        """Refused while the project has tasks, archived ones included."""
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


class History(Protocol):
    """Who did what: one record per change a caller made through `Work`, after it is done."""

    def record(self, action: str, attributes: dict[str, Any]) -> None: ...

import datetime

from google.protobuf import timestamp_pb2 as _timestamp_pb2
from naas_abi_proto.common.v1 import common_pb2 as _common_pb2
from google.protobuf.internal import containers as _containers
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from collections.abc import Iterable as _Iterable, Mapping as _Mapping
from typing import ClassVar as _ClassVar, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class ConflictDetail(_message.Message):
    __slots__ = ("stored_version",)
    STORED_VERSION_FIELD_NUMBER: _ClassVar[int]
    stored_version: int
    def __init__(self, stored_version: _Optional[int] = ...) -> None: ...

class BusyDetail(_message.Message):
    __slots__ = ("task_id",)
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    task_id: int
    def __init__(self, task_id: _Optional[int] = ...) -> None: ...

class Project(_message.Message):
    __slots__ = ("id", "workspace_id", "name", "instructions", "setup", "use_workspace", "use_organisation", "workflow_id", "pull_requests", "issues", "default_branch", "version", "repository")
    ID_FIELD_NUMBER: _ClassVar[int]
    WORKSPACE_ID_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    INSTRUCTIONS_FIELD_NUMBER: _ClassVar[int]
    SETUP_FIELD_NUMBER: _ClassVar[int]
    USE_WORKSPACE_FIELD_NUMBER: _ClassVar[int]
    USE_ORGANISATION_FIELD_NUMBER: _ClassVar[int]
    WORKFLOW_ID_FIELD_NUMBER: _ClassVar[int]
    PULL_REQUESTS_FIELD_NUMBER: _ClassVar[int]
    ISSUES_FIELD_NUMBER: _ClassVar[int]
    DEFAULT_BRANCH_FIELD_NUMBER: _ClassVar[int]
    VERSION_FIELD_NUMBER: _ClassVar[int]
    REPOSITORY_FIELD_NUMBER: _ClassVar[int]
    id: int
    workspace_id: str
    name: str
    instructions: str
    setup: str
    use_workspace: bool
    use_organisation: bool
    workflow_id: int
    pull_requests: bool
    issues: bool
    default_branch: str
    version: int
    repository: str
    def __init__(self, id: _Optional[int] = ..., workspace_id: _Optional[str] = ..., name: _Optional[str] = ..., instructions: _Optional[str] = ..., setup: _Optional[str] = ..., use_workspace: bool = ..., use_organisation: bool = ..., workflow_id: _Optional[int] = ..., pull_requests: bool = ..., issues: bool = ..., default_branch: _Optional[str] = ..., version: _Optional[int] = ..., repository: _Optional[str] = ...) -> None: ...

class NewProject(_message.Message):
    __slots__ = ("name", "instructions", "setup", "use_workspace", "use_organisation", "pull_requests", "default_branch", "repository")
    NAME_FIELD_NUMBER: _ClassVar[int]
    INSTRUCTIONS_FIELD_NUMBER: _ClassVar[int]
    SETUP_FIELD_NUMBER: _ClassVar[int]
    USE_WORKSPACE_FIELD_NUMBER: _ClassVar[int]
    USE_ORGANISATION_FIELD_NUMBER: _ClassVar[int]
    PULL_REQUESTS_FIELD_NUMBER: _ClassVar[int]
    DEFAULT_BRANCH_FIELD_NUMBER: _ClassVar[int]
    REPOSITORY_FIELD_NUMBER: _ClassVar[int]
    name: str
    instructions: str
    setup: str
    use_workspace: bool
    use_organisation: bool
    pull_requests: bool
    default_branch: str
    repository: str
    def __init__(self, name: _Optional[str] = ..., instructions: _Optional[str] = ..., setup: _Optional[str] = ..., use_workspace: bool = ..., use_organisation: bool = ..., pull_requests: bool = ..., default_branch: _Optional[str] = ..., repository: _Optional[str] = ...) -> None: ...

class ProjectChanges(_message.Message):
    __slots__ = ("name", "instructions", "setup", "use_workspace", "use_organisation", "workflow_id", "pull_requests", "issues", "default_branch", "repository")
    NAME_FIELD_NUMBER: _ClassVar[int]
    INSTRUCTIONS_FIELD_NUMBER: _ClassVar[int]
    SETUP_FIELD_NUMBER: _ClassVar[int]
    USE_WORKSPACE_FIELD_NUMBER: _ClassVar[int]
    USE_ORGANISATION_FIELD_NUMBER: _ClassVar[int]
    WORKFLOW_ID_FIELD_NUMBER: _ClassVar[int]
    PULL_REQUESTS_FIELD_NUMBER: _ClassVar[int]
    ISSUES_FIELD_NUMBER: _ClassVar[int]
    DEFAULT_BRANCH_FIELD_NUMBER: _ClassVar[int]
    REPOSITORY_FIELD_NUMBER: _ClassVar[int]
    name: str
    instructions: str
    setup: str
    use_workspace: bool
    use_organisation: bool
    workflow_id: int
    pull_requests: bool
    issues: bool
    default_branch: str
    repository: str
    def __init__(self, name: _Optional[str] = ..., instructions: _Optional[str] = ..., setup: _Optional[str] = ..., use_workspace: bool = ..., use_organisation: bool = ..., workflow_id: _Optional[int] = ..., pull_requests: bool = ..., issues: bool = ..., default_branch: _Optional[str] = ..., repository: _Optional[str] = ...) -> None: ...

class Task(_message.Message):
    __slots__ = ("id", "project_id", "workspace_id", "title", "description", "stage", "rank", "created_at", "updated_at", "workflow_id", "parent_id", "subtask_ids", "agents", "archived_at", "owner_id", "summary", "links", "idempotency_key", "version", "edits")
    class EditsEntry(_message.Message):
        __slots__ = ("key", "value")
        KEY_FIELD_NUMBER: _ClassVar[int]
        VALUE_FIELD_NUMBER: _ClassVar[int]
        key: str
        value: int
        def __init__(self, key: _Optional[str] = ..., value: _Optional[int] = ...) -> None: ...
    ID_FIELD_NUMBER: _ClassVar[int]
    PROJECT_ID_FIELD_NUMBER: _ClassVar[int]
    WORKSPACE_ID_FIELD_NUMBER: _ClassVar[int]
    TITLE_FIELD_NUMBER: _ClassVar[int]
    DESCRIPTION_FIELD_NUMBER: _ClassVar[int]
    STAGE_FIELD_NUMBER: _ClassVar[int]
    RANK_FIELD_NUMBER: _ClassVar[int]
    CREATED_AT_FIELD_NUMBER: _ClassVar[int]
    UPDATED_AT_FIELD_NUMBER: _ClassVar[int]
    WORKFLOW_ID_FIELD_NUMBER: _ClassVar[int]
    PARENT_ID_FIELD_NUMBER: _ClassVar[int]
    SUBTASK_IDS_FIELD_NUMBER: _ClassVar[int]
    AGENTS_FIELD_NUMBER: _ClassVar[int]
    ARCHIVED_AT_FIELD_NUMBER: _ClassVar[int]
    OWNER_ID_FIELD_NUMBER: _ClassVar[int]
    SUMMARY_FIELD_NUMBER: _ClassVar[int]
    LINKS_FIELD_NUMBER: _ClassVar[int]
    IDEMPOTENCY_KEY_FIELD_NUMBER: _ClassVar[int]
    VERSION_FIELD_NUMBER: _ClassVar[int]
    EDITS_FIELD_NUMBER: _ClassVar[int]
    id: int
    project_id: int
    workspace_id: str
    title: str
    description: str
    stage: str
    rank: float
    created_at: _timestamp_pb2.Timestamp
    updated_at: _timestamp_pb2.Timestamp
    workflow_id: int
    parent_id: int
    subtask_ids: _containers.RepeatedScalarFieldContainer[int]
    agents: _containers.RepeatedScalarFieldContainer[str]
    archived_at: _timestamp_pb2.Timestamp
    owner_id: str
    summary: str
    links: _containers.RepeatedScalarFieldContainer[str]
    idempotency_key: str
    version: int
    edits: _containers.ScalarMap[str, int]
    def __init__(self, id: _Optional[int] = ..., project_id: _Optional[int] = ..., workspace_id: _Optional[str] = ..., title: _Optional[str] = ..., description: _Optional[str] = ..., stage: _Optional[str] = ..., rank: _Optional[float] = ..., created_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., updated_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., workflow_id: _Optional[int] = ..., parent_id: _Optional[int] = ..., subtask_ids: _Optional[_Iterable[int]] = ..., agents: _Optional[_Iterable[str]] = ..., archived_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., owner_id: _Optional[str] = ..., summary: _Optional[str] = ..., links: _Optional[_Iterable[str]] = ..., idempotency_key: _Optional[str] = ..., version: _Optional[int] = ..., edits: _Optional[_Mapping[str, int]] = ...) -> None: ...

class NewTask(_message.Message):
    __slots__ = ("title", "description", "stage", "links", "workflow_id", "idempotency_key")
    TITLE_FIELD_NUMBER: _ClassVar[int]
    DESCRIPTION_FIELD_NUMBER: _ClassVar[int]
    STAGE_FIELD_NUMBER: _ClassVar[int]
    LINKS_FIELD_NUMBER: _ClassVar[int]
    WORKFLOW_ID_FIELD_NUMBER: _ClassVar[int]
    IDEMPOTENCY_KEY_FIELD_NUMBER: _ClassVar[int]
    title: str
    description: str
    stage: str
    links: _containers.RepeatedScalarFieldContainer[str]
    workflow_id: int
    idempotency_key: str
    def __init__(self, title: _Optional[str] = ..., description: _Optional[str] = ..., stage: _Optional[str] = ..., links: _Optional[_Iterable[str]] = ..., workflow_id: _Optional[int] = ..., idempotency_key: _Optional[str] = ...) -> None: ...

class LinkList(_message.Message):
    __slots__ = ("urls",)
    URLS_FIELD_NUMBER: _ClassVar[int]
    urls: _containers.RepeatedScalarFieldContainer[str]
    def __init__(self, urls: _Optional[_Iterable[str]] = ...) -> None: ...

class EditVersions(_message.Message):
    __slots__ = ("fields",)
    class FieldsEntry(_message.Message):
        __slots__ = ("key", "value")
        KEY_FIELD_NUMBER: _ClassVar[int]
        VALUE_FIELD_NUMBER: _ClassVar[int]
        key: str
        value: int
        def __init__(self, key: _Optional[str] = ..., value: _Optional[int] = ...) -> None: ...
    FIELDS_FIELD_NUMBER: _ClassVar[int]
    fields: _containers.ScalarMap[str, int]
    def __init__(self, fields: _Optional[_Mapping[str, int]] = ...) -> None: ...

class TaskChanges(_message.Message):
    __slots__ = ("title", "description", "links", "summary", "versions")
    TITLE_FIELD_NUMBER: _ClassVar[int]
    DESCRIPTION_FIELD_NUMBER: _ClassVar[int]
    LINKS_FIELD_NUMBER: _ClassVar[int]
    SUMMARY_FIELD_NUMBER: _ClassVar[int]
    VERSIONS_FIELD_NUMBER: _ClassVar[int]
    title: str
    description: str
    links: LinkList
    summary: str
    versions: EditVersions
    def __init__(self, title: _Optional[str] = ..., description: _Optional[str] = ..., links: _Optional[_Union[LinkList, _Mapping]] = ..., summary: _Optional[str] = ..., versions: _Optional[_Union[EditVersions, _Mapping]] = ...) -> None: ...

class LineComment(_message.Message):
    __slots__ = ("path", "line", "commit", "text", "body", "side", "end_line")
    PATH_FIELD_NUMBER: _ClassVar[int]
    LINE_FIELD_NUMBER: _ClassVar[int]
    COMMIT_FIELD_NUMBER: _ClassVar[int]
    TEXT_FIELD_NUMBER: _ClassVar[int]
    BODY_FIELD_NUMBER: _ClassVar[int]
    SIDE_FIELD_NUMBER: _ClassVar[int]
    END_LINE_FIELD_NUMBER: _ClassVar[int]
    path: str
    line: int
    commit: str
    text: str
    body: str
    side: str
    end_line: int
    def __init__(self, path: _Optional[str] = ..., line: _Optional[int] = ..., commit: _Optional[str] = ..., text: _Optional[str] = ..., body: _Optional[str] = ..., side: _Optional[str] = ..., end_line: _Optional[int] = ...) -> None: ...

class TaskNote(_message.Message):
    __slots__ = ("id", "task_id", "author", "kind", "body", "created_at", "by_id", "by_name", "comments")
    ID_FIELD_NUMBER: _ClassVar[int]
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    AUTHOR_FIELD_NUMBER: _ClassVar[int]
    KIND_FIELD_NUMBER: _ClassVar[int]
    BODY_FIELD_NUMBER: _ClassVar[int]
    CREATED_AT_FIELD_NUMBER: _ClassVar[int]
    BY_ID_FIELD_NUMBER: _ClassVar[int]
    BY_NAME_FIELD_NUMBER: _ClassVar[int]
    COMMENTS_FIELD_NUMBER: _ClassVar[int]
    id: int
    task_id: int
    author: str
    kind: str
    body: str
    created_at: _timestamp_pb2.Timestamp
    by_id: str
    by_name: str
    comments: _containers.RepeatedCompositeFieldContainer[LineComment]
    def __init__(self, id: _Optional[int] = ..., task_id: _Optional[int] = ..., author: _Optional[str] = ..., kind: _Optional[str] = ..., body: _Optional[str] = ..., created_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., by_id: _Optional[str] = ..., by_name: _Optional[str] = ..., comments: _Optional[_Iterable[_Union[LineComment, _Mapping]]] = ...) -> None: ...

class TaskFile(_message.Message):
    __slots__ = ("id", "task_id", "name", "content_type", "size", "sha256", "added_at", "added_by")
    ID_FIELD_NUMBER: _ClassVar[int]
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    CONTENT_TYPE_FIELD_NUMBER: _ClassVar[int]
    SIZE_FIELD_NUMBER: _ClassVar[int]
    SHA256_FIELD_NUMBER: _ClassVar[int]
    ADDED_AT_FIELD_NUMBER: _ClassVar[int]
    ADDED_BY_FIELD_NUMBER: _ClassVar[int]
    id: int
    task_id: int
    name: str
    content_type: str
    size: int
    sha256: str
    added_at: _timestamp_pb2.Timestamp
    added_by: str
    def __init__(self, id: _Optional[int] = ..., task_id: _Optional[int] = ..., name: _Optional[str] = ..., content_type: _Optional[str] = ..., size: _Optional[int] = ..., sha256: _Optional[str] = ..., added_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., added_by: _Optional[str] = ...) -> None: ...

class TaskLink(_message.Message):
    __slots__ = ("other_id", "kind", "landed", "title", "project")
    OTHER_ID_FIELD_NUMBER: _ClassVar[int]
    KIND_FIELD_NUMBER: _ClassVar[int]
    LANDED_FIELD_NUMBER: _ClassVar[int]
    TITLE_FIELD_NUMBER: _ClassVar[int]
    PROJECT_FIELD_NUMBER: _ClassVar[int]
    other_id: int
    kind: str
    landed: bool
    title: str
    project: str
    def __init__(self, other_id: _Optional[int] = ..., kind: _Optional[str] = ..., landed: bool = ..., title: _Optional[str] = ..., project: _Optional[str] = ...) -> None: ...

class TaskEvent(_message.Message):
    __slots__ = ("id", "task_id", "kind", "author", "at", "by_id", "by_name", "source", "target", "field")
    ID_FIELD_NUMBER: _ClassVar[int]
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    KIND_FIELD_NUMBER: _ClassVar[int]
    AUTHOR_FIELD_NUMBER: _ClassVar[int]
    AT_FIELD_NUMBER: _ClassVar[int]
    BY_ID_FIELD_NUMBER: _ClassVar[int]
    BY_NAME_FIELD_NUMBER: _ClassVar[int]
    SOURCE_FIELD_NUMBER: _ClassVar[int]
    TARGET_FIELD_NUMBER: _ClassVar[int]
    FIELD_FIELD_NUMBER: _ClassVar[int]
    id: str
    task_id: int
    kind: str
    author: str
    at: _timestamp_pb2.Timestamp
    by_id: str
    by_name: str
    source: str
    target: str
    field: str
    def __init__(self, id: _Optional[str] = ..., task_id: _Optional[int] = ..., kind: _Optional[str] = ..., author: _Optional[str] = ..., at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., by_id: _Optional[str] = ..., by_name: _Optional[str] = ..., source: _Optional[str] = ..., target: _Optional[str] = ..., field: _Optional[str] = ...) -> None: ...

class TaskRun(_message.Message):
    __slots__ = ("id", "task_id", "agent", "column", "status", "started_at", "session_id", "ended_at", "error", "asked_at")
    ID_FIELD_NUMBER: _ClassVar[int]
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    AGENT_FIELD_NUMBER: _ClassVar[int]
    COLUMN_FIELD_NUMBER: _ClassVar[int]
    STATUS_FIELD_NUMBER: _ClassVar[int]
    STARTED_AT_FIELD_NUMBER: _ClassVar[int]
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    ENDED_AT_FIELD_NUMBER: _ClassVar[int]
    ERROR_FIELD_NUMBER: _ClassVar[int]
    ASKED_AT_FIELD_NUMBER: _ClassVar[int]
    id: str
    task_id: int
    agent: str
    column: str
    status: str
    started_at: _timestamp_pb2.Timestamp
    session_id: str
    ended_at: _timestamp_pb2.Timestamp
    error: str
    asked_at: _timestamp_pb2.Timestamp
    def __init__(self, id: _Optional[str] = ..., task_id: _Optional[int] = ..., agent: _Optional[str] = ..., column: _Optional[str] = ..., status: _Optional[str] = ..., started_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., session_id: _Optional[str] = ..., ended_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., error: _Optional[str] = ..., asked_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ...) -> None: ...

class TaskState(_message.Message):
    __slots__ = ("task_id", "held", "after", "after_hold", "runs")
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    HELD_FIELD_NUMBER: _ClassVar[int]
    AFTER_FIELD_NUMBER: _ClassVar[int]
    AFTER_HOLD_FIELD_NUMBER: _ClassVar[int]
    RUNS_FIELD_NUMBER: _ClassVar[int]
    task_id: int
    held: str
    after: _containers.RepeatedScalarFieldContainer[int]
    after_hold: str
    runs: _containers.RepeatedCompositeFieldContainer[TaskRun]
    def __init__(self, task_id: _Optional[int] = ..., held: _Optional[str] = ..., after: _Optional[_Iterable[int]] = ..., after_hold: _Optional[str] = ..., runs: _Optional[_Iterable[_Union[TaskRun, _Mapping]]] = ...) -> None: ...

class TaskDetail(_message.Message):
    __slots__ = ("task", "notes", "files", "links", "history", "runs")
    TASK_FIELD_NUMBER: _ClassVar[int]
    NOTES_FIELD_NUMBER: _ClassVar[int]
    FILES_FIELD_NUMBER: _ClassVar[int]
    LINKS_FIELD_NUMBER: _ClassVar[int]
    HISTORY_FIELD_NUMBER: _ClassVar[int]
    RUNS_FIELD_NUMBER: _ClassVar[int]
    task: Task
    notes: _containers.RepeatedCompositeFieldContainer[TaskNote]
    files: _containers.RepeatedCompositeFieldContainer[TaskFile]
    links: _containers.RepeatedCompositeFieldContainer[TaskLink]
    history: _containers.RepeatedCompositeFieldContainer[TaskEvent]
    runs: _containers.RepeatedCompositeFieldContainer[TaskRun]
    def __init__(self, task: _Optional[_Union[Task, _Mapping]] = ..., notes: _Optional[_Iterable[_Union[TaskNote, _Mapping]]] = ..., files: _Optional[_Iterable[_Union[TaskFile, _Mapping]]] = ..., links: _Optional[_Iterable[_Union[TaskLink, _Mapping]]] = ..., history: _Optional[_Iterable[_Union[TaskEvent, _Mapping]]] = ..., runs: _Optional[_Iterable[_Union[TaskRun, _Mapping]]] = ...) -> None: ...

class Landing(_message.Message):
    __slots__ = ("task_id", "status", "branch", "started_at", "base", "commit", "error", "ended_at", "git_refused", "pull_request", "pull_number", "waiting", "branch_note", "version")
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    STATUS_FIELD_NUMBER: _ClassVar[int]
    BRANCH_FIELD_NUMBER: _ClassVar[int]
    STARTED_AT_FIELD_NUMBER: _ClassVar[int]
    BASE_FIELD_NUMBER: _ClassVar[int]
    COMMIT_FIELD_NUMBER: _ClassVar[int]
    ERROR_FIELD_NUMBER: _ClassVar[int]
    ENDED_AT_FIELD_NUMBER: _ClassVar[int]
    GIT_REFUSED_FIELD_NUMBER: _ClassVar[int]
    PULL_REQUEST_FIELD_NUMBER: _ClassVar[int]
    PULL_NUMBER_FIELD_NUMBER: _ClassVar[int]
    WAITING_FIELD_NUMBER: _ClassVar[int]
    BRANCH_NOTE_FIELD_NUMBER: _ClassVar[int]
    VERSION_FIELD_NUMBER: _ClassVar[int]
    task_id: int
    status: str
    branch: str
    started_at: _timestamp_pb2.Timestamp
    base: str
    commit: str
    error: str
    ended_at: _timestamp_pb2.Timestamp
    git_refused: bool
    pull_request: str
    pull_number: int
    waiting: str
    branch_note: str
    version: int
    def __init__(self, task_id: _Optional[int] = ..., status: _Optional[str] = ..., branch: _Optional[str] = ..., started_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., base: _Optional[str] = ..., commit: _Optional[str] = ..., error: _Optional[str] = ..., ended_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., git_refused: bool = ..., pull_request: _Optional[str] = ..., pull_number: _Optional[int] = ..., waiting: _Optional[str] = ..., branch_note: _Optional[str] = ..., version: _Optional[int] = ...) -> None: ...

class PullRequestCheck(_message.Message):
    __slots__ = ("name", "state", "link")
    NAME_FIELD_NUMBER: _ClassVar[int]
    STATE_FIELD_NUMBER: _ClassVar[int]
    LINK_FIELD_NUMBER: _ClassVar[int]
    name: str
    state: str
    link: str
    def __init__(self, name: _Optional[str] = ..., state: _Optional[str] = ..., link: _Optional[str] = ...) -> None: ...

class PullRequestInfo(_message.Message):
    __slots__ = ("task_id", "number", "url", "state", "repository", "head", "base", "head_commit", "mergeable", "checks", "reason", "failed", "read_at", "updated_at", "held_reason", "version")
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    NUMBER_FIELD_NUMBER: _ClassVar[int]
    URL_FIELD_NUMBER: _ClassVar[int]
    STATE_FIELD_NUMBER: _ClassVar[int]
    REPOSITORY_FIELD_NUMBER: _ClassVar[int]
    HEAD_FIELD_NUMBER: _ClassVar[int]
    BASE_FIELD_NUMBER: _ClassVar[int]
    HEAD_COMMIT_FIELD_NUMBER: _ClassVar[int]
    MERGEABLE_FIELD_NUMBER: _ClassVar[int]
    CHECKS_FIELD_NUMBER: _ClassVar[int]
    REASON_FIELD_NUMBER: _ClassVar[int]
    FAILED_FIELD_NUMBER: _ClassVar[int]
    READ_AT_FIELD_NUMBER: _ClassVar[int]
    UPDATED_AT_FIELD_NUMBER: _ClassVar[int]
    HELD_REASON_FIELD_NUMBER: _ClassVar[int]
    VERSION_FIELD_NUMBER: _ClassVar[int]
    task_id: int
    number: int
    url: str
    state: str
    repository: str
    head: str
    base: str
    head_commit: str
    mergeable: bool
    checks: _containers.RepeatedCompositeFieldContainer[PullRequestCheck]
    reason: str
    failed: bool
    read_at: _timestamp_pb2.Timestamp
    updated_at: _timestamp_pb2.Timestamp
    held_reason: str
    version: int
    def __init__(self, task_id: _Optional[int] = ..., number: _Optional[int] = ..., url: _Optional[str] = ..., state: _Optional[str] = ..., repository: _Optional[str] = ..., head: _Optional[str] = ..., base: _Optional[str] = ..., head_commit: _Optional[str] = ..., mergeable: bool = ..., checks: _Optional[_Iterable[_Union[PullRequestCheck, _Mapping]]] = ..., reason: _Optional[str] = ..., failed: bool = ..., read_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., updated_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., held_reason: _Optional[str] = ..., version: _Optional[int] = ...) -> None: ...

class TaskLanding(_message.Message):
    __slots__ = ("task_id", "landing", "pull_request", "opening", "starting", "lands")
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    LANDING_FIELD_NUMBER: _ClassVar[int]
    PULL_REQUEST_FIELD_NUMBER: _ClassVar[int]
    OPENING_FIELD_NUMBER: _ClassVar[int]
    STARTING_FIELD_NUMBER: _ClassVar[int]
    LANDS_FIELD_NUMBER: _ClassVar[int]
    task_id: int
    landing: Landing
    pull_request: PullRequestInfo
    opening: bool
    starting: bool
    lands: bool
    def __init__(self, task_id: _Optional[int] = ..., landing: _Optional[_Union[Landing, _Mapping]] = ..., pull_request: _Optional[_Union[PullRequestInfo, _Mapping]] = ..., opening: bool = ..., starting: bool = ..., lands: bool = ...) -> None: ...

class BoardWorkflow(_message.Message):
    __slots__ = ("id", "workspace_id", "name", "default", "definition", "owner_id", "version")
    ID_FIELD_NUMBER: _ClassVar[int]
    WORKSPACE_ID_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    DEFAULT_FIELD_NUMBER: _ClassVar[int]
    DEFINITION_FIELD_NUMBER: _ClassVar[int]
    OWNER_ID_FIELD_NUMBER: _ClassVar[int]
    VERSION_FIELD_NUMBER: _ClassVar[int]
    id: int
    workspace_id: str
    name: str
    default: bool
    definition: bytes
    owner_id: str
    version: int
    def __init__(self, id: _Optional[int] = ..., workspace_id: _Optional[str] = ..., name: _Optional[str] = ..., default: bool = ..., definition: _Optional[bytes] = ..., owner_id: _Optional[str] = ..., version: _Optional[int] = ...) -> None: ...

class ListProjectsRequest(_message.Message):
    __slots__ = ("context", "workspace_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    WORKSPACE_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    workspace_id: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., workspace_id: _Optional[str] = ...) -> None: ...

class ListProjectsResponse(_message.Message):
    __slots__ = ("error", "projects", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    PROJECTS_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    projects: _containers.RepeatedCompositeFieldContainer[Project]
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., projects: _Optional[_Iterable[_Union[Project, _Mapping]]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class GetProjectRequest(_message.Message):
    __slots__ = ("context", "project_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    PROJECT_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    project_id: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., project_id: _Optional[int] = ...) -> None: ...

class GetProjectResponse(_message.Message):
    __slots__ = ("error", "project", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    PROJECT_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    project: Project
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., project: _Optional[_Union[Project, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class CreateProjectRequest(_message.Message):
    __slots__ = ("context", "workspace_id", "project")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    WORKSPACE_ID_FIELD_NUMBER: _ClassVar[int]
    PROJECT_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    workspace_id: str
    project: NewProject
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., workspace_id: _Optional[str] = ..., project: _Optional[_Union[NewProject, _Mapping]] = ...) -> None: ...

class CreateProjectResponse(_message.Message):
    __slots__ = ("error", "project", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    PROJECT_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    project: Project
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., project: _Optional[_Union[Project, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class UpdateProjectRequest(_message.Message):
    __slots__ = ("context", "project_id", "changes")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    PROJECT_ID_FIELD_NUMBER: _ClassVar[int]
    CHANGES_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    project_id: int
    changes: ProjectChanges
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., project_id: _Optional[int] = ..., changes: _Optional[_Union[ProjectChanges, _Mapping]] = ...) -> None: ...

class UpdateProjectResponse(_message.Message):
    __slots__ = ("error", "project", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    PROJECT_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    project: Project
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., project: _Optional[_Union[Project, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class DeleteProjectRequest(_message.Message):
    __slots__ = ("context", "project_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    PROJECT_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    project_id: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., project_id: _Optional[int] = ...) -> None: ...

class DeleteProjectResponse(_message.Message):
    __slots__ = ("error", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class BoardRequest(_message.Message):
    __slots__ = ("context", "workspace_id", "project_id", "stage", "archived", "task_ids")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    WORKSPACE_ID_FIELD_NUMBER: _ClassVar[int]
    PROJECT_ID_FIELD_NUMBER: _ClassVar[int]
    STAGE_FIELD_NUMBER: _ClassVar[int]
    ARCHIVED_FIELD_NUMBER: _ClassVar[int]
    TASK_IDS_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    workspace_id: str
    project_id: int
    stage: str
    archived: bool
    task_ids: _containers.RepeatedScalarFieldContainer[int]
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., workspace_id: _Optional[str] = ..., project_id: _Optional[int] = ..., stage: _Optional[str] = ..., archived: bool = ..., task_ids: _Optional[_Iterable[int]] = ...) -> None: ...

class BoardResponse(_message.Message):
    __slots__ = ("error", "tasks", "states", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    TASKS_FIELD_NUMBER: _ClassVar[int]
    STATES_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    tasks: _containers.RepeatedCompositeFieldContainer[Task]
    states: _containers.RepeatedCompositeFieldContainer[TaskState]
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., tasks: _Optional[_Iterable[_Union[Task, _Mapping]]] = ..., states: _Optional[_Iterable[_Union[TaskState, _Mapping]]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class GetTaskRequest(_message.Message):
    __slots__ = ("context", "task_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    task_id: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., task_id: _Optional[int] = ...) -> None: ...

class GetTaskResponse(_message.Message):
    __slots__ = ("error", "detail", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    DETAIL_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    detail: TaskDetail
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., detail: _Optional[_Union[TaskDetail, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class CreateTaskRequest(_message.Message):
    __slots__ = ("context", "project_id", "task")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    PROJECT_ID_FIELD_NUMBER: _ClassVar[int]
    TASK_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    project_id: int
    task: NewTask
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., project_id: _Optional[int] = ..., task: _Optional[_Union[NewTask, _Mapping]] = ...) -> None: ...

class CreateTaskResponse(_message.Message):
    __slots__ = ("error", "task", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    TASK_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    task: Task
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., task: _Optional[_Union[Task, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class UpdateTaskRequest(_message.Message):
    __slots__ = ("context", "task_id", "changes")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    CHANGES_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    task_id: int
    changes: TaskChanges
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., task_id: _Optional[int] = ..., changes: _Optional[_Union[TaskChanges, _Mapping]] = ...) -> None: ...

class UpdateTaskResponse(_message.Message):
    __slots__ = ("error", "task", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    TASK_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    task: Task
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., task: _Optional[_Union[Task, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class MoveTaskRequest(_message.Message):
    __slots__ = ("context", "task_id", "stage", "before")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    STAGE_FIELD_NUMBER: _ClassVar[int]
    BEFORE_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    task_id: int
    stage: str
    before: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., task_id: _Optional[int] = ..., stage: _Optional[str] = ..., before: _Optional[int] = ...) -> None: ...

class MoveTaskResponse(_message.Message):
    __slots__ = ("error", "task", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    TASK_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    task: Task
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., task: _Optional[_Union[Task, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class ArchiveTaskRequest(_message.Message):
    __slots__ = ("context", "task_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    task_id: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., task_id: _Optional[int] = ...) -> None: ...

class ArchiveTaskResponse(_message.Message):
    __slots__ = ("error", "task", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    TASK_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    task: Task
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., task: _Optional[_Union[Task, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class UnarchiveTaskRequest(_message.Message):
    __slots__ = ("context", "task_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    task_id: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., task_id: _Optional[int] = ...) -> None: ...

class UnarchiveTaskResponse(_message.Message):
    __slots__ = ("error", "task", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    TASK_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    task: Task
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., task: _Optional[_Union[Task, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class DeleteTaskRequest(_message.Message):
    __slots__ = ("context", "task_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    task_id: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., task_id: _Optional[int] = ...) -> None: ...

class DeleteTaskResponse(_message.Message):
    __slots__ = ("error", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class AddNoteRequest(_message.Message):
    __slots__ = ("context", "task_id", "body")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    BODY_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    task_id: int
    body: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., task_id: _Optional[int] = ..., body: _Optional[str] = ...) -> None: ...

class AddNoteResponse(_message.Message):
    __slots__ = ("error", "note", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    NOTE_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    note: TaskNote
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., note: _Optional[_Union[TaskNote, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class ChangedFile(_message.Message):
    __slots__ = ("path", "status", "additions", "deletions", "patch", "old_path", "binary", "too_large")
    PATH_FIELD_NUMBER: _ClassVar[int]
    STATUS_FIELD_NUMBER: _ClassVar[int]
    ADDITIONS_FIELD_NUMBER: _ClassVar[int]
    DELETIONS_FIELD_NUMBER: _ClassVar[int]
    PATCH_FIELD_NUMBER: _ClassVar[int]
    OLD_PATH_FIELD_NUMBER: _ClassVar[int]
    BINARY_FIELD_NUMBER: _ClassVar[int]
    TOO_LARGE_FIELD_NUMBER: _ClassVar[int]
    path: str
    status: str
    additions: int
    deletions: int
    patch: str
    old_path: str
    binary: bool
    too_large: bool
    def __init__(self, path: _Optional[str] = ..., status: _Optional[str] = ..., additions: _Optional[int] = ..., deletions: _Optional[int] = ..., patch: _Optional[str] = ..., old_path: _Optional[str] = ..., binary: bool = ..., too_large: bool = ...) -> None: ...

class TaskDiff(_message.Message):
    __slots__ = ("task_id", "files", "branch", "base", "head", "base_commit", "since", "truncated", "nothing", "reason", "commit")
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    FILES_FIELD_NUMBER: _ClassVar[int]
    BRANCH_FIELD_NUMBER: _ClassVar[int]
    BASE_FIELD_NUMBER: _ClassVar[int]
    HEAD_FIELD_NUMBER: _ClassVar[int]
    BASE_COMMIT_FIELD_NUMBER: _ClassVar[int]
    SINCE_FIELD_NUMBER: _ClassVar[int]
    TRUNCATED_FIELD_NUMBER: _ClassVar[int]
    NOTHING_FIELD_NUMBER: _ClassVar[int]
    REASON_FIELD_NUMBER: _ClassVar[int]
    COMMIT_FIELD_NUMBER: _ClassVar[int]
    task_id: int
    files: _containers.RepeatedCompositeFieldContainer[ChangedFile]
    branch: str
    base: str
    head: str
    base_commit: str
    since: int
    truncated: bool
    nothing: str
    reason: str
    commit: str
    def __init__(self, task_id: _Optional[int] = ..., files: _Optional[_Iterable[_Union[ChangedFile, _Mapping]]] = ..., branch: _Optional[str] = ..., base: _Optional[str] = ..., head: _Optional[str] = ..., base_commit: _Optional[str] = ..., since: _Optional[int] = ..., truncated: bool = ..., nothing: _Optional[str] = ..., reason: _Optional[str] = ..., commit: _Optional[str] = ...) -> None: ...

class ReviewRound(_message.Message):
    __slots__ = ("number", "task_id", "author", "at", "source", "target", "by_id", "by_name", "head", "note")
    NUMBER_FIELD_NUMBER: _ClassVar[int]
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    AUTHOR_FIELD_NUMBER: _ClassVar[int]
    AT_FIELD_NUMBER: _ClassVar[int]
    SOURCE_FIELD_NUMBER: _ClassVar[int]
    TARGET_FIELD_NUMBER: _ClassVar[int]
    BY_ID_FIELD_NUMBER: _ClassVar[int]
    BY_NAME_FIELD_NUMBER: _ClassVar[int]
    HEAD_FIELD_NUMBER: _ClassVar[int]
    NOTE_FIELD_NUMBER: _ClassVar[int]
    number: int
    task_id: int
    author: str
    at: _timestamp_pb2.Timestamp
    source: str
    target: str
    by_id: str
    by_name: str
    head: str
    note: TaskNote
    def __init__(self, number: _Optional[int] = ..., task_id: _Optional[int] = ..., author: _Optional[str] = ..., at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., source: _Optional[str] = ..., target: _Optional[str] = ..., by_id: _Optional[str] = ..., by_name: _Optional[str] = ..., head: _Optional[str] = ..., note: _Optional[_Union[TaskNote, _Mapping]] = ...) -> None: ...

class SendBack(_message.Message):
    __slots__ = ("body", "comments", "idempotency_key")
    BODY_FIELD_NUMBER: _ClassVar[int]
    COMMENTS_FIELD_NUMBER: _ClassVar[int]
    IDEMPOTENCY_KEY_FIELD_NUMBER: _ClassVar[int]
    body: str
    comments: _containers.RepeatedCompositeFieldContainer[LineComment]
    idempotency_key: str
    def __init__(self, body: _Optional[str] = ..., comments: _Optional[_Iterable[_Union[LineComment, _Mapping]]] = ..., idempotency_key: _Optional[str] = ...) -> None: ...

class GetChangesRequest(_message.Message):
    __slots__ = ("context", "task_id", "since")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    SINCE_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    task_id: int
    since: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., task_id: _Optional[int] = ..., since: _Optional[int] = ...) -> None: ...

class GetChangesResponse(_message.Message):
    __slots__ = ("error", "changes", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    CHANGES_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    changes: TaskDiff
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., changes: _Optional[_Union[TaskDiff, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class ListRoundsRequest(_message.Message):
    __slots__ = ("context", "task_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    task_id: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., task_id: _Optional[int] = ...) -> None: ...

class ListRoundsResponse(_message.Message):
    __slots__ = ("error", "rounds", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    ROUNDS_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    rounds: _containers.RepeatedCompositeFieldContainer[ReviewRound]
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., rounds: _Optional[_Iterable[_Union[ReviewRound, _Mapping]]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class SendBackRequest(_message.Message):
    __slots__ = ("context", "task_id", "review")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    REVIEW_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    task_id: int
    review: SendBack
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., task_id: _Optional[int] = ..., review: _Optional[_Union[SendBack, _Mapping]] = ...) -> None: ...

class SendBackResponse(_message.Message):
    __slots__ = ("error", "note", "task", "repeated", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    NOTE_FIELD_NUMBER: _ClassVar[int]
    TASK_FIELD_NUMBER: _ClassVar[int]
    REPEATED_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    note: TaskNote
    task: Task
    repeated: bool
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., note: _Optional[_Union[TaskNote, _Mapping]] = ..., task: _Optional[_Union[Task, _Mapping]] = ..., repeated: bool = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class LinkTasksRequest(_message.Message):
    __slots__ = ("context", "task_id", "other_id", "kind")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    OTHER_ID_FIELD_NUMBER: _ClassVar[int]
    KIND_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    task_id: int
    other_id: int
    kind: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., task_id: _Optional[int] = ..., other_id: _Optional[int] = ..., kind: _Optional[str] = ...) -> None: ...

class LinkTasksResponse(_message.Message):
    __slots__ = ("error", "link", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    LINK_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    link: TaskLink
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., link: _Optional[_Union[TaskLink, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class UnlinkTasksRequest(_message.Message):
    __slots__ = ("context", "task_id", "other_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    OTHER_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    task_id: int
    other_id: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., task_id: _Optional[int] = ..., other_id: _Optional[int] = ...) -> None: ...

class UnlinkTasksResponse(_message.Message):
    __slots__ = ("error", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class RemoveFileRequest(_message.Message):
    __slots__ = ("context", "task_id", "file_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    FILE_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    task_id: int
    file_id: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., task_id: _Optional[int] = ..., file_id: _Optional[int] = ...) -> None: ...

class RemoveFileResponse(_message.Message):
    __slots__ = ("error", "file", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    FILE_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    file: TaskFile
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., file: _Optional[_Union[TaskFile, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class ApproveStageRequest(_message.Message):
    __slots__ = ("context", "task_id", "stage")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    STAGE_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    task_id: int
    stage: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., task_id: _Optional[int] = ..., stage: _Optional[str] = ...) -> None: ...

class ApproveStageResponse(_message.Message):
    __slots__ = ("error", "task", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    TASK_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    task: Task
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., task: _Optional[_Union[Task, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class StartRunRequest(_message.Message):
    __slots__ = ("context", "task_id", "agent")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    AGENT_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    task_id: int
    agent: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., task_id: _Optional[int] = ..., agent: _Optional[str] = ...) -> None: ...

class StartRunResponse(_message.Message):
    __slots__ = ("error", "run", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    RUN_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    run: TaskRun
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., run: _Optional[_Union[TaskRun, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class StopRunRequest(_message.Message):
    __slots__ = ("context", "task_id", "run_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    RUN_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    task_id: int
    run_id: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., task_id: _Optional[int] = ..., run_id: _Optional[str] = ...) -> None: ...

class StopRunResponse(_message.Message):
    __slots__ = ("error", "run", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    RUN_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    run: TaskRun
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., run: _Optional[_Union[TaskRun, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class GetLandingRequest(_message.Message):
    __slots__ = ("context", "task_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    task_id: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., task_id: _Optional[int] = ...) -> None: ...

class GetLandingResponse(_message.Message):
    __slots__ = ("error", "landing", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    LANDING_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    landing: TaskLanding
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., landing: _Optional[_Union[TaskLanding, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class LandTaskRequest(_message.Message):
    __slots__ = ("context", "task_id", "reopen")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    REOPEN_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    task_id: int
    reopen: bool
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., task_id: _Optional[int] = ..., reopen: bool = ...) -> None: ...

class LandTaskResponse(_message.Message):
    __slots__ = ("error", "landing", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    LANDING_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    landing: Landing
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., landing: _Optional[_Union[Landing, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class DiscardLandingRequest(_message.Message):
    __slots__ = ("context", "task_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    task_id: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., task_id: _Optional[int] = ...) -> None: ...

class DiscardLandingResponse(_message.Message):
    __slots__ = ("error", "landing", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    LANDING_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    landing: Landing
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., landing: _Optional[_Union[Landing, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class OpenPullRequestRequest(_message.Message):
    __slots__ = ("context", "task_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    task_id: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., task_id: _Optional[int] = ...) -> None: ...

class OpenPullRequestResponse(_message.Message):
    __slots__ = ("error", "landing", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    LANDING_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    landing: TaskLanding
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., landing: _Optional[_Union[TaskLanding, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class ListWorkflowsRequest(_message.Message):
    __slots__ = ("context", "workspace_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    WORKSPACE_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    workspace_id: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., workspace_id: _Optional[str] = ...) -> None: ...

class ListWorkflowsResponse(_message.Message):
    __slots__ = ("error", "workflows", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    WORKFLOWS_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    workflows: _containers.RepeatedCompositeFieldContainer[BoardWorkflow]
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., workflows: _Optional[_Iterable[_Union[BoardWorkflow, _Mapping]]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class GetWorkflowRequest(_message.Message):
    __slots__ = ("context", "workspace_id", "workflow_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    WORKSPACE_ID_FIELD_NUMBER: _ClassVar[int]
    WORKFLOW_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    workspace_id: str
    workflow_id: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., workspace_id: _Optional[str] = ..., workflow_id: _Optional[int] = ...) -> None: ...

class GetWorkflowResponse(_message.Message):
    __slots__ = ("error", "workflow", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    WORKFLOW_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    workflow: BoardWorkflow
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., workflow: _Optional[_Union[BoardWorkflow, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class CreateWorkflowRequest(_message.Message):
    __slots__ = ("context", "workspace_id", "name", "copy_of")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    WORKSPACE_ID_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    COPY_OF_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    workspace_id: str
    name: str
    copy_of: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., workspace_id: _Optional[str] = ..., name: _Optional[str] = ..., copy_of: _Optional[int] = ...) -> None: ...

class CreateWorkflowResponse(_message.Message):
    __slots__ = ("error", "workflow", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    WORKFLOW_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    workflow: BoardWorkflow
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., workflow: _Optional[_Union[BoardWorkflow, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class UpdateWorkflowRequest(_message.Message):
    __slots__ = ("context", "workspace_id", "workflow_id", "definition", "version")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    WORKSPACE_ID_FIELD_NUMBER: _ClassVar[int]
    WORKFLOW_ID_FIELD_NUMBER: _ClassVar[int]
    DEFINITION_FIELD_NUMBER: _ClassVar[int]
    VERSION_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    workspace_id: str
    workflow_id: int
    definition: bytes
    version: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., workspace_id: _Optional[str] = ..., workflow_id: _Optional[int] = ..., definition: _Optional[bytes] = ..., version: _Optional[int] = ...) -> None: ...

class UpdateWorkflowResponse(_message.Message):
    __slots__ = ("error", "workflow", "conflict_detail", "invalid_element")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    WORKFLOW_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    INVALID_ELEMENT_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    workflow: BoardWorkflow
    conflict_detail: ConflictDetail
    invalid_element: str
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., workflow: _Optional[_Union[BoardWorkflow, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ..., invalid_element: _Optional[str] = ...) -> None: ...

class DeleteWorkflowRequest(_message.Message):
    __slots__ = ("context", "workspace_id", "workflow_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    WORKSPACE_ID_FIELD_NUMBER: _ClassVar[int]
    WORKFLOW_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    workspace_id: str
    workflow_id: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., workspace_id: _Optional[str] = ..., workflow_id: _Optional[int] = ...) -> None: ...

class DeleteWorkflowResponse(_message.Message):
    __slots__ = ("error", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class SetDefaultWorkflowRequest(_message.Message):
    __slots__ = ("context", "workspace_id", "workflow_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    WORKSPACE_ID_FIELD_NUMBER: _ClassVar[int]
    WORKFLOW_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    workspace_id: str
    workflow_id: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., workspace_id: _Optional[str] = ..., workflow_id: _Optional[int] = ...) -> None: ...

class SetDefaultWorkflowResponse(_message.Message):
    __slots__ = ("error", "workflow", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    WORKFLOW_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    workflow: BoardWorkflow
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., workflow: _Optional[_Union[BoardWorkflow, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class ScheduleChoice(_message.Message):
    __slots__ = ("provider", "model", "effort")
    PROVIDER_FIELD_NUMBER: _ClassVar[int]
    MODEL_FIELD_NUMBER: _ClassVar[int]
    EFFORT_FIELD_NUMBER: _ClassVar[int]
    provider: str
    model: str
    effort: str
    def __init__(self, provider: _Optional[str] = ..., model: _Optional[str] = ..., effort: _Optional[str] = ...) -> None: ...

class ScheduleFile(_message.Message):
    __slots__ = ("id", "schedule_id", "name", "content_type", "size", "sha256", "added_at")
    ID_FIELD_NUMBER: _ClassVar[int]
    SCHEDULE_ID_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    CONTENT_TYPE_FIELD_NUMBER: _ClassVar[int]
    SIZE_FIELD_NUMBER: _ClassVar[int]
    SHA256_FIELD_NUMBER: _ClassVar[int]
    ADDED_AT_FIELD_NUMBER: _ClassVar[int]
    id: int
    schedule_id: int
    name: str
    content_type: str
    size: int
    sha256: str
    added_at: _timestamp_pb2.Timestamp
    def __init__(self, id: _Optional[int] = ..., schedule_id: _Optional[int] = ..., name: _Optional[str] = ..., content_type: _Optional[str] = ..., size: _Optional[int] = ..., sha256: _Optional[str] = ..., added_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ...) -> None: ...

class ScheduleRun(_message.Message):
    __slots__ = ("due", "at", "outcome", "task_id")
    DUE_FIELD_NUMBER: _ClassVar[int]
    AT_FIELD_NUMBER: _ClassVar[int]
    OUTCOME_FIELD_NUMBER: _ClassVar[int]
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    due: _timestamp_pb2.Timestamp
    at: _timestamp_pb2.Timestamp
    outcome: str
    task_id: int
    def __init__(self, due: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., outcome: _Optional[str] = ..., task_id: _Optional[int] = ...) -> None: ...

class Schedule(_message.Message):
    __slots__ = ("id", "project_id", "workspace_id", "title", "cron", "timezone", "created_at", "updated_at", "description", "workflow_id", "stage", "links", "target", "lands", "new_branch", "new_from", "choice", "paused", "paused_reason", "owner_id", "next_run", "last_run", "latest_task", "files", "version")
    ID_FIELD_NUMBER: _ClassVar[int]
    PROJECT_ID_FIELD_NUMBER: _ClassVar[int]
    WORKSPACE_ID_FIELD_NUMBER: _ClassVar[int]
    TITLE_FIELD_NUMBER: _ClassVar[int]
    CRON_FIELD_NUMBER: _ClassVar[int]
    TIMEZONE_FIELD_NUMBER: _ClassVar[int]
    CREATED_AT_FIELD_NUMBER: _ClassVar[int]
    UPDATED_AT_FIELD_NUMBER: _ClassVar[int]
    DESCRIPTION_FIELD_NUMBER: _ClassVar[int]
    WORKFLOW_ID_FIELD_NUMBER: _ClassVar[int]
    STAGE_FIELD_NUMBER: _ClassVar[int]
    LINKS_FIELD_NUMBER: _ClassVar[int]
    TARGET_FIELD_NUMBER: _ClassVar[int]
    LANDS_FIELD_NUMBER: _ClassVar[int]
    NEW_BRANCH_FIELD_NUMBER: _ClassVar[int]
    NEW_FROM_FIELD_NUMBER: _ClassVar[int]
    CHOICE_FIELD_NUMBER: _ClassVar[int]
    PAUSED_FIELD_NUMBER: _ClassVar[int]
    PAUSED_REASON_FIELD_NUMBER: _ClassVar[int]
    OWNER_ID_FIELD_NUMBER: _ClassVar[int]
    NEXT_RUN_FIELD_NUMBER: _ClassVar[int]
    LAST_RUN_FIELD_NUMBER: _ClassVar[int]
    LATEST_TASK_FIELD_NUMBER: _ClassVar[int]
    FILES_FIELD_NUMBER: _ClassVar[int]
    VERSION_FIELD_NUMBER: _ClassVar[int]
    id: int
    project_id: int
    workspace_id: str
    title: str
    cron: str
    timezone: str
    created_at: _timestamp_pb2.Timestamp
    updated_at: _timestamp_pb2.Timestamp
    description: str
    workflow_id: int
    stage: str
    links: _containers.RepeatedScalarFieldContainer[str]
    target: str
    lands: bool
    new_branch: bool
    new_from: str
    choice: ScheduleChoice
    paused: bool
    paused_reason: str
    owner_id: str
    next_run: _timestamp_pb2.Timestamp
    last_run: ScheduleRun
    latest_task: int
    files: _containers.RepeatedCompositeFieldContainer[ScheduleFile]
    version: int
    def __init__(self, id: _Optional[int] = ..., project_id: _Optional[int] = ..., workspace_id: _Optional[str] = ..., title: _Optional[str] = ..., cron: _Optional[str] = ..., timezone: _Optional[str] = ..., created_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., updated_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., description: _Optional[str] = ..., workflow_id: _Optional[int] = ..., stage: _Optional[str] = ..., links: _Optional[_Iterable[str]] = ..., target: _Optional[str] = ..., lands: bool = ..., new_branch: bool = ..., new_from: _Optional[str] = ..., choice: _Optional[_Union[ScheduleChoice, _Mapping]] = ..., paused: bool = ..., paused_reason: _Optional[str] = ..., owner_id: _Optional[str] = ..., next_run: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., last_run: _Optional[_Union[ScheduleRun, _Mapping]] = ..., latest_task: _Optional[int] = ..., files: _Optional[_Iterable[_Union[ScheduleFile, _Mapping]]] = ..., version: _Optional[int] = ...) -> None: ...

class NewSchedule(_message.Message):
    __slots__ = ("title", "cron", "timezone", "description", "workflow_id", "stage", "links", "target", "lands", "new_branch", "new_from", "choice", "paused")
    TITLE_FIELD_NUMBER: _ClassVar[int]
    CRON_FIELD_NUMBER: _ClassVar[int]
    TIMEZONE_FIELD_NUMBER: _ClassVar[int]
    DESCRIPTION_FIELD_NUMBER: _ClassVar[int]
    WORKFLOW_ID_FIELD_NUMBER: _ClassVar[int]
    STAGE_FIELD_NUMBER: _ClassVar[int]
    LINKS_FIELD_NUMBER: _ClassVar[int]
    TARGET_FIELD_NUMBER: _ClassVar[int]
    LANDS_FIELD_NUMBER: _ClassVar[int]
    NEW_BRANCH_FIELD_NUMBER: _ClassVar[int]
    NEW_FROM_FIELD_NUMBER: _ClassVar[int]
    CHOICE_FIELD_NUMBER: _ClassVar[int]
    PAUSED_FIELD_NUMBER: _ClassVar[int]
    title: str
    cron: str
    timezone: str
    description: str
    workflow_id: int
    stage: str
    links: _containers.RepeatedScalarFieldContainer[str]
    target: str
    lands: bool
    new_branch: bool
    new_from: str
    choice: ScheduleChoice
    paused: bool
    def __init__(self, title: _Optional[str] = ..., cron: _Optional[str] = ..., timezone: _Optional[str] = ..., description: _Optional[str] = ..., workflow_id: _Optional[int] = ..., stage: _Optional[str] = ..., links: _Optional[_Iterable[str]] = ..., target: _Optional[str] = ..., lands: bool = ..., new_branch: bool = ..., new_from: _Optional[str] = ..., choice: _Optional[_Union[ScheduleChoice, _Mapping]] = ..., paused: bool = ...) -> None: ...

class ScheduleChanges(_message.Message):
    __slots__ = ("title", "description", "cron", "timezone", "project_id", "workflow_id", "stage", "links", "target", "lands", "new_branch", "new_from", "choice", "clear")
    TITLE_FIELD_NUMBER: _ClassVar[int]
    DESCRIPTION_FIELD_NUMBER: _ClassVar[int]
    CRON_FIELD_NUMBER: _ClassVar[int]
    TIMEZONE_FIELD_NUMBER: _ClassVar[int]
    PROJECT_ID_FIELD_NUMBER: _ClassVar[int]
    WORKFLOW_ID_FIELD_NUMBER: _ClassVar[int]
    STAGE_FIELD_NUMBER: _ClassVar[int]
    LINKS_FIELD_NUMBER: _ClassVar[int]
    TARGET_FIELD_NUMBER: _ClassVar[int]
    LANDS_FIELD_NUMBER: _ClassVar[int]
    NEW_BRANCH_FIELD_NUMBER: _ClassVar[int]
    NEW_FROM_FIELD_NUMBER: _ClassVar[int]
    CHOICE_FIELD_NUMBER: _ClassVar[int]
    CLEAR_FIELD_NUMBER: _ClassVar[int]
    title: str
    description: str
    cron: str
    timezone: str
    project_id: int
    workflow_id: int
    stage: str
    links: LinkList
    target: str
    lands: bool
    new_branch: bool
    new_from: str
    choice: ScheduleChoice
    clear: _containers.RepeatedScalarFieldContainer[str]
    def __init__(self, title: _Optional[str] = ..., description: _Optional[str] = ..., cron: _Optional[str] = ..., timezone: _Optional[str] = ..., project_id: _Optional[int] = ..., workflow_id: _Optional[int] = ..., stage: _Optional[str] = ..., links: _Optional[_Union[LinkList, _Mapping]] = ..., target: _Optional[str] = ..., lands: bool = ..., new_branch: bool = ..., new_from: _Optional[str] = ..., choice: _Optional[_Union[ScheduleChoice, _Mapping]] = ..., clear: _Optional[_Iterable[str]] = ...) -> None: ...

class ListSchedulesRequest(_message.Message):
    __slots__ = ("context", "workspace_id", "project_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    WORKSPACE_ID_FIELD_NUMBER: _ClassVar[int]
    PROJECT_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    workspace_id: str
    project_id: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., workspace_id: _Optional[str] = ..., project_id: _Optional[int] = ...) -> None: ...

class ListSchedulesResponse(_message.Message):
    __slots__ = ("error", "schedules", "busy_detail", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    SCHEDULES_FIELD_NUMBER: _ClassVar[int]
    BUSY_DETAIL_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    schedules: _containers.RepeatedCompositeFieldContainer[Schedule]
    busy_detail: BusyDetail
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., schedules: _Optional[_Iterable[_Union[Schedule, _Mapping]]] = ..., busy_detail: _Optional[_Union[BusyDetail, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class GetScheduleRequest(_message.Message):
    __slots__ = ("context", "schedule_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    SCHEDULE_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    schedule_id: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., schedule_id: _Optional[int] = ...) -> None: ...

class GetScheduleResponse(_message.Message):
    __slots__ = ("error", "schedule", "busy_detail", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    SCHEDULE_FIELD_NUMBER: _ClassVar[int]
    BUSY_DETAIL_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    schedule: Schedule
    busy_detail: BusyDetail
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., schedule: _Optional[_Union[Schedule, _Mapping]] = ..., busy_detail: _Optional[_Union[BusyDetail, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class CreateScheduleRequest(_message.Message):
    __slots__ = ("context", "project_id", "schedule")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    PROJECT_ID_FIELD_NUMBER: _ClassVar[int]
    SCHEDULE_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    project_id: int
    schedule: NewSchedule
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., project_id: _Optional[int] = ..., schedule: _Optional[_Union[NewSchedule, _Mapping]] = ...) -> None: ...

class CreateScheduleResponse(_message.Message):
    __slots__ = ("error", "schedule", "busy_detail", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    SCHEDULE_FIELD_NUMBER: _ClassVar[int]
    BUSY_DETAIL_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    schedule: Schedule
    busy_detail: BusyDetail
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., schedule: _Optional[_Union[Schedule, _Mapping]] = ..., busy_detail: _Optional[_Union[BusyDetail, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class UpdateScheduleRequest(_message.Message):
    __slots__ = ("context", "schedule_id", "changes", "version")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    SCHEDULE_ID_FIELD_NUMBER: _ClassVar[int]
    CHANGES_FIELD_NUMBER: _ClassVar[int]
    VERSION_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    schedule_id: int
    changes: ScheduleChanges
    version: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., schedule_id: _Optional[int] = ..., changes: _Optional[_Union[ScheduleChanges, _Mapping]] = ..., version: _Optional[int] = ...) -> None: ...

class UpdateScheduleResponse(_message.Message):
    __slots__ = ("error", "schedule", "busy_detail", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    SCHEDULE_FIELD_NUMBER: _ClassVar[int]
    BUSY_DETAIL_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    schedule: Schedule
    busy_detail: BusyDetail
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., schedule: _Optional[_Union[Schedule, _Mapping]] = ..., busy_detail: _Optional[_Union[BusyDetail, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class PauseScheduleRequest(_message.Message):
    __slots__ = ("context", "schedule_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    SCHEDULE_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    schedule_id: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., schedule_id: _Optional[int] = ...) -> None: ...

class PauseScheduleResponse(_message.Message):
    __slots__ = ("error", "schedule", "busy_detail", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    SCHEDULE_FIELD_NUMBER: _ClassVar[int]
    BUSY_DETAIL_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    schedule: Schedule
    busy_detail: BusyDetail
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., schedule: _Optional[_Union[Schedule, _Mapping]] = ..., busy_detail: _Optional[_Union[BusyDetail, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class ResumeScheduleRequest(_message.Message):
    __slots__ = ("context", "schedule_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    SCHEDULE_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    schedule_id: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., schedule_id: _Optional[int] = ...) -> None: ...

class ResumeScheduleResponse(_message.Message):
    __slots__ = ("error", "schedule", "busy_detail", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    SCHEDULE_FIELD_NUMBER: _ClassVar[int]
    BUSY_DETAIL_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    schedule: Schedule
    busy_detail: BusyDetail
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., schedule: _Optional[_Union[Schedule, _Mapping]] = ..., busy_detail: _Optional[_Union[BusyDetail, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class DeleteScheduleRequest(_message.Message):
    __slots__ = ("context", "schedule_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    SCHEDULE_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    schedule_id: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., schedule_id: _Optional[int] = ...) -> None: ...

class DeleteScheduleResponse(_message.Message):
    __slots__ = ("error", "busy_detail", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    BUSY_DETAIL_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    busy_detail: BusyDetail
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., busy_detail: _Optional[_Union[BusyDetail, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class RunScheduleRequest(_message.Message):
    __slots__ = ("context", "schedule_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    SCHEDULE_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    schedule_id: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., schedule_id: _Optional[int] = ...) -> None: ...

class RunScheduleResponse(_message.Message):
    __slots__ = ("error", "schedule", "busy_detail", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    SCHEDULE_FIELD_NUMBER: _ClassVar[int]
    BUSY_DETAIL_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    schedule: Schedule
    busy_detail: BusyDetail
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., schedule: _Optional[_Union[Schedule, _Mapping]] = ..., busy_detail: _Optional[_Union[BusyDetail, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class HandOverScheduleRequest(_message.Message):
    __slots__ = ("context", "schedule_id", "owner_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    SCHEDULE_ID_FIELD_NUMBER: _ClassVar[int]
    OWNER_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    schedule_id: int
    owner_id: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., schedule_id: _Optional[int] = ..., owner_id: _Optional[str] = ...) -> None: ...

class HandOverScheduleResponse(_message.Message):
    __slots__ = ("error", "schedule", "busy_detail", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    SCHEDULE_FIELD_NUMBER: _ClassVar[int]
    BUSY_DETAIL_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    schedule: Schedule
    busy_detail: BusyDetail
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., schedule: _Optional[_Union[Schedule, _Mapping]] = ..., busy_detail: _Optional[_Union[BusyDetail, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class RemoveScheduleFileRequest(_message.Message):
    __slots__ = ("context", "schedule_id", "file_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    SCHEDULE_ID_FIELD_NUMBER: _ClassVar[int]
    FILE_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    schedule_id: int
    file_id: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., schedule_id: _Optional[int] = ..., file_id: _Optional[int] = ...) -> None: ...

class RemoveScheduleFileResponse(_message.Message):
    __slots__ = ("error", "file", "busy_detail", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    FILE_FIELD_NUMBER: _ClassVar[int]
    BUSY_DETAIL_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    file: ScheduleFile
    busy_detail: BusyDetail
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., file: _Optional[_Union[ScheduleFile, _Mapping]] = ..., busy_detail: _Optional[_Union[BusyDetail, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class PreviewScheduleRequest(_message.Message):
    __slots__ = ("context", "workspace_id", "cron", "timezone", "count", "project_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    WORKSPACE_ID_FIELD_NUMBER: _ClassVar[int]
    CRON_FIELD_NUMBER: _ClassVar[int]
    TIMEZONE_FIELD_NUMBER: _ClassVar[int]
    COUNT_FIELD_NUMBER: _ClassVar[int]
    PROJECT_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    workspace_id: str
    cron: str
    timezone: str
    count: int
    project_id: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., workspace_id: _Optional[str] = ..., cron: _Optional[str] = ..., timezone: _Optional[str] = ..., count: _Optional[int] = ..., project_id: _Optional[int] = ...) -> None: ...

class PreviewScheduleResponse(_message.Message):
    __slots__ = ("error", "due", "busy_detail", "conflict_detail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    DUE_FIELD_NUMBER: _ClassVar[int]
    BUSY_DETAIL_FIELD_NUMBER: _ClassVar[int]
    CONFLICT_DETAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    due: _containers.RepeatedCompositeFieldContainer[_timestamp_pb2.Timestamp]
    busy_detail: BusyDetail
    conflict_detail: ConflictDetail
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., due: _Optional[_Iterable[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]]] = ..., busy_detail: _Optional[_Union[BusyDetail, _Mapping]] = ..., conflict_detail: _Optional[_Union[ConflictDetail, _Mapping]] = ...) -> None: ...

class AddFile(_message.Message):
    __slots__ = ("task_id", "name", "content_type", "size")
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    CONTENT_TYPE_FIELD_NUMBER: _ClassVar[int]
    SIZE_FIELD_NUMBER: _ClassVar[int]
    task_id: int
    name: str
    content_type: str
    size: int
    def __init__(self, task_id: _Optional[int] = ..., name: _Optional[str] = ..., content_type: _Optional[str] = ..., size: _Optional[int] = ...) -> None: ...

class ReadFile(_message.Message):
    __slots__ = ("task_id", "file_id")
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    FILE_ID_FIELD_NUMBER: _ClassVar[int]
    task_id: int
    file_id: int
    def __init__(self, task_id: _Optional[int] = ..., file_id: _Optional[int] = ...) -> None: ...

class AddScheduleFile(_message.Message):
    __slots__ = ("schedule_id", "name", "content_type", "size")
    SCHEDULE_ID_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    CONTENT_TYPE_FIELD_NUMBER: _ClassVar[int]
    SIZE_FIELD_NUMBER: _ClassVar[int]
    schedule_id: int
    name: str
    content_type: str
    size: int
    def __init__(self, schedule_id: _Optional[int] = ..., name: _Optional[str] = ..., content_type: _Optional[str] = ..., size: _Optional[int] = ...) -> None: ...

class ReadScheduleFile(_message.Message):
    __slots__ = ("schedule_id", "file_id")
    SCHEDULE_ID_FIELD_NUMBER: _ClassVar[int]
    FILE_ID_FIELD_NUMBER: _ClassVar[int]
    schedule_id: int
    file_id: int
    def __init__(self, schedule_id: _Optional[int] = ..., file_id: _Optional[int] = ...) -> None: ...

class ReadRunEvents(_message.Message):
    __slots__ = ("task_id", "run_id", "after_seq")
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    RUN_ID_FIELD_NUMBER: _ClassVar[int]
    AFTER_SEQ_FIELD_NUMBER: _ClassVar[int]
    task_id: int
    run_id: str
    after_seq: int
    def __init__(self, task_id: _Optional[int] = ..., run_id: _Optional[str] = ..., after_seq: _Optional[int] = ...) -> None: ...

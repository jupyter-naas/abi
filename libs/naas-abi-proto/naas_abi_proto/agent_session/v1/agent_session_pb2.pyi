import datetime

from naas_abi_proto.common.v1 import common_pb2 as _common_pb2
from google.protobuf import timestamp_pb2 as _timestamp_pb2
from google.protobuf.internal import containers as _containers
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from collections.abc import Iterable as _Iterable, Mapping as _Mapping
from typing import ClassVar as _ClassVar, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class AgentInfo(_message.Message):
    __slots__ = ("name", "version", "protocol_version", "load_session")
    NAME_FIELD_NUMBER: _ClassVar[int]
    VERSION_FIELD_NUMBER: _ClassVar[int]
    PROTOCOL_VERSION_FIELD_NUMBER: _ClassVar[int]
    LOAD_SESSION_FIELD_NUMBER: _ClassVar[int]
    name: str
    version: str
    protocol_version: int
    load_session: bool
    def __init__(self, name: _Optional[str] = ..., version: _Optional[str] = ..., protocol_version: _Optional[int] = ..., load_session: bool = ...) -> None: ...

class RequestRef(_message.Message):
    __slots__ = ("request_id", "kind", "taken")
    REQUEST_ID_FIELD_NUMBER: _ClassVar[int]
    KIND_FIELD_NUMBER: _ClassVar[int]
    TAKEN_FIELD_NUMBER: _ClassVar[int]
    request_id: str
    kind: str
    taken: bool
    def __init__(self, request_id: _Optional[str] = ..., kind: _Optional[str] = ..., taken: bool = ...) -> None: ...

class AgentSession(_message.Message):
    __slots__ = ("id", "owner", "workspace_id", "profile_id", "state", "created_at", "updated_at", "last_activity_at", "container", "title", "acp_session_id", "agent", "mode", "current_turn_id", "open_requests", "last_seq", "runner", "version", "machine_id", "direct", "environment_id", "repository", "branch", "lease", "credential", "usage_wait_until", "settings", "usage", "last_stop_reason", "started_for")
    ID_FIELD_NUMBER: _ClassVar[int]
    OWNER_FIELD_NUMBER: _ClassVar[int]
    WORKSPACE_ID_FIELD_NUMBER: _ClassVar[int]
    PROFILE_ID_FIELD_NUMBER: _ClassVar[int]
    STATE_FIELD_NUMBER: _ClassVar[int]
    CREATED_AT_FIELD_NUMBER: _ClassVar[int]
    UPDATED_AT_FIELD_NUMBER: _ClassVar[int]
    LAST_ACTIVITY_AT_FIELD_NUMBER: _ClassVar[int]
    CONTAINER_FIELD_NUMBER: _ClassVar[int]
    TITLE_FIELD_NUMBER: _ClassVar[int]
    ACP_SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    AGENT_FIELD_NUMBER: _ClassVar[int]
    MODE_FIELD_NUMBER: _ClassVar[int]
    CURRENT_TURN_ID_FIELD_NUMBER: _ClassVar[int]
    OPEN_REQUESTS_FIELD_NUMBER: _ClassVar[int]
    LAST_SEQ_FIELD_NUMBER: _ClassVar[int]
    RUNNER_FIELD_NUMBER: _ClassVar[int]
    VERSION_FIELD_NUMBER: _ClassVar[int]
    MACHINE_ID_FIELD_NUMBER: _ClassVar[int]
    DIRECT_FIELD_NUMBER: _ClassVar[int]
    ENVIRONMENT_ID_FIELD_NUMBER: _ClassVar[int]
    REPOSITORY_FIELD_NUMBER: _ClassVar[int]
    BRANCH_FIELD_NUMBER: _ClassVar[int]
    LEASE_FIELD_NUMBER: _ClassVar[int]
    CREDENTIAL_FIELD_NUMBER: _ClassVar[int]
    USAGE_WAIT_UNTIL_FIELD_NUMBER: _ClassVar[int]
    SETTINGS_FIELD_NUMBER: _ClassVar[int]
    USAGE_FIELD_NUMBER: _ClassVar[int]
    LAST_STOP_REASON_FIELD_NUMBER: _ClassVar[int]
    STARTED_FOR_FIELD_NUMBER: _ClassVar[int]
    id: str
    owner: str
    workspace_id: str
    profile_id: str
    state: str
    created_at: _timestamp_pb2.Timestamp
    updated_at: _timestamp_pb2.Timestamp
    last_activity_at: _timestamp_pb2.Timestamp
    container: str
    title: str
    acp_session_id: str
    agent: AgentInfo
    mode: str
    current_turn_id: str
    open_requests: _containers.RepeatedCompositeFieldContainer[RequestRef]
    last_seq: int
    runner: str
    version: int
    machine_id: str
    direct: bool
    environment_id: str
    repository: str
    branch: str
    lease: TerminalLease
    credential: str
    usage_wait_until: _timestamp_pb2.Timestamp
    settings: AgentSettings
    usage: SessionUsage
    last_stop_reason: str
    started_for: StartedFor
    def __init__(self, id: _Optional[str] = ..., owner: _Optional[str] = ..., workspace_id: _Optional[str] = ..., profile_id: _Optional[str] = ..., state: _Optional[str] = ..., created_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., updated_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., last_activity_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., container: _Optional[str] = ..., title: _Optional[str] = ..., acp_session_id: _Optional[str] = ..., agent: _Optional[_Union[AgentInfo, _Mapping]] = ..., mode: _Optional[str] = ..., current_turn_id: _Optional[str] = ..., open_requests: _Optional[_Iterable[_Union[RequestRef, _Mapping]]] = ..., last_seq: _Optional[int] = ..., runner: _Optional[str] = ..., version: _Optional[int] = ..., machine_id: _Optional[str] = ..., direct: bool = ..., environment_id: _Optional[str] = ..., repository: _Optional[str] = ..., branch: _Optional[str] = ..., lease: _Optional[_Union[TerminalLease, _Mapping]] = ..., credential: _Optional[str] = ..., usage_wait_until: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., settings: _Optional[_Union[AgentSettings, _Mapping]] = ..., usage: _Optional[_Union[SessionUsage, _Mapping]] = ..., last_stop_reason: _Optional[str] = ..., started_for: _Optional[_Union[StartedFor, _Mapping]] = ...) -> None: ...

class SessionUsage(_message.Message):
    __slots__ = ("context_used", "context_size", "cost", "currency")
    CONTEXT_USED_FIELD_NUMBER: _ClassVar[int]
    CONTEXT_SIZE_FIELD_NUMBER: _ClassVar[int]
    COST_FIELD_NUMBER: _ClassVar[int]
    CURRENCY_FIELD_NUMBER: _ClassVar[int]
    context_used: int
    context_size: int
    cost: float
    currency: str
    def __init__(self, context_used: _Optional[int] = ..., context_size: _Optional[int] = ..., cost: _Optional[float] = ..., currency: _Optional[str] = ...) -> None: ...

class StartedFor(_message.Message):
    __slots__ = ("task_id", "stage", "agent")
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    STAGE_FIELD_NUMBER: _ClassVar[int]
    AGENT_FIELD_NUMBER: _ClassVar[int]
    task_id: int
    stage: str
    agent: str
    def __init__(self, task_id: _Optional[int] = ..., stage: _Optional[str] = ..., agent: _Optional[str] = ...) -> None: ...

class AgentSettings(_message.Message):
    __slots__ = ("program", "model", "effort")
    PROGRAM_FIELD_NUMBER: _ClassVar[int]
    MODEL_FIELD_NUMBER: _ClassVar[int]
    EFFORT_FIELD_NUMBER: _ClassVar[int]
    program: str
    model: AgentValue
    effort: AgentValue
    def __init__(self, program: _Optional[str] = ..., model: _Optional[_Union[AgentValue, _Mapping]] = ..., effort: _Optional[_Union[AgentValue, _Mapping]] = ...) -> None: ...

class AgentValue(_message.Message):
    __slots__ = ("asked", "used", "option", "refused")
    ASKED_FIELD_NUMBER: _ClassVar[int]
    USED_FIELD_NUMBER: _ClassVar[int]
    OPTION_FIELD_NUMBER: _ClassVar[int]
    REFUSED_FIELD_NUMBER: _ClassVar[int]
    asked: str
    used: str
    option: str
    refused: bool
    def __init__(self, asked: _Optional[str] = ..., used: _Optional[str] = ..., option: _Optional[str] = ..., refused: bool = ...) -> None: ...

class TerminalLease(_message.Message):
    __slots__ = ("holder", "since", "writer", "browser_at")
    HOLDER_FIELD_NUMBER: _ClassVar[int]
    SINCE_FIELD_NUMBER: _ClassVar[int]
    WRITER_FIELD_NUMBER: _ClassVar[int]
    BROWSER_AT_FIELD_NUMBER: _ClassVar[int]
    holder: str
    since: _timestamp_pb2.Timestamp
    writer: str
    browser_at: _timestamp_pb2.Timestamp
    def __init__(self, holder: _Optional[str] = ..., since: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., writer: _Optional[str] = ..., browser_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ...) -> None: ...

class AgentSessionEvent(_message.Message):
    __slots__ = ("session_id", "seq", "at", "kind", "data", "turn_id")
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    SEQ_FIELD_NUMBER: _ClassVar[int]
    AT_FIELD_NUMBER: _ClassVar[int]
    KIND_FIELD_NUMBER: _ClassVar[int]
    DATA_FIELD_NUMBER: _ClassVar[int]
    TURN_ID_FIELD_NUMBER: _ClassVar[int]
    session_id: str
    seq: int
    at: _timestamp_pb2.Timestamp
    kind: str
    data: bytes
    turn_id: str
    def __init__(self, session_id: _Optional[str] = ..., seq: _Optional[int] = ..., at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., kind: _Optional[str] = ..., data: _Optional[bytes] = ..., turn_id: _Optional[str] = ...) -> None: ...

class ContentBlock(_message.Message):
    __slots__ = ("type", "text", "uri", "name", "mime_type", "size")
    TYPE_FIELD_NUMBER: _ClassVar[int]
    TEXT_FIELD_NUMBER: _ClassVar[int]
    URI_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    MIME_TYPE_FIELD_NUMBER: _ClassVar[int]
    SIZE_FIELD_NUMBER: _ClassVar[int]
    type: str
    text: str
    uri: str
    name: str
    mime_type: str
    size: int
    def __init__(self, type: _Optional[str] = ..., text: _Optional[str] = ..., uri: _Optional[str] = ..., name: _Optional[str] = ..., mime_type: _Optional[str] = ..., size: _Optional[int] = ...) -> None: ...

class StartRequest(_message.Message):
    __slots__ = ("context", "workspace_id", "profile_id", "title", "prompt", "machine_id", "direct", "repository", "branch", "credential", "cut_from", "effort", "started_for")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    WORKSPACE_ID_FIELD_NUMBER: _ClassVar[int]
    PROFILE_ID_FIELD_NUMBER: _ClassVar[int]
    TITLE_FIELD_NUMBER: _ClassVar[int]
    PROMPT_FIELD_NUMBER: _ClassVar[int]
    MACHINE_ID_FIELD_NUMBER: _ClassVar[int]
    DIRECT_FIELD_NUMBER: _ClassVar[int]
    REPOSITORY_FIELD_NUMBER: _ClassVar[int]
    BRANCH_FIELD_NUMBER: _ClassVar[int]
    CREDENTIAL_FIELD_NUMBER: _ClassVar[int]
    CUT_FROM_FIELD_NUMBER: _ClassVar[int]
    EFFORT_FIELD_NUMBER: _ClassVar[int]
    STARTED_FOR_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    workspace_id: str
    profile_id: str
    title: str
    prompt: _containers.RepeatedCompositeFieldContainer[ContentBlock]
    machine_id: str
    direct: bool
    repository: str
    branch: str
    credential: str
    cut_from: _containers.RepeatedScalarFieldContainer[str]
    effort: str
    started_for: StartedFor
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., workspace_id: _Optional[str] = ..., profile_id: _Optional[str] = ..., title: _Optional[str] = ..., prompt: _Optional[_Iterable[_Union[ContentBlock, _Mapping]]] = ..., machine_id: _Optional[str] = ..., direct: bool = ..., repository: _Optional[str] = ..., branch: _Optional[str] = ..., credential: _Optional[str] = ..., cut_from: _Optional[_Iterable[str]] = ..., effort: _Optional[str] = ..., started_for: _Optional[_Union[StartedFor, _Mapping]] = ...) -> None: ...

class StartResponse(_message.Message):
    __slots__ = ("error", "session")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    SESSION_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    session: AgentSession
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., session: _Optional[_Union[AgentSession, _Mapping]] = ...) -> None: ...

class PromptRequest(_message.Message):
    __slots__ = ("context", "session_id", "content")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    CONTENT_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    session_id: str
    content: _containers.RepeatedCompositeFieldContainer[ContentBlock]
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., session_id: _Optional[str] = ..., content: _Optional[_Iterable[_Union[ContentBlock, _Mapping]]] = ...) -> None: ...

class PromptResponse(_message.Message):
    __slots__ = ("error", "turn_id")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    TURN_ID_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    turn_id: str
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., turn_id: _Optional[str] = ...) -> None: ...

class AnswerRequest(_message.Message):
    __slots__ = ("context", "session_id", "request_id", "option_id", "action", "content")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    REQUEST_ID_FIELD_NUMBER: _ClassVar[int]
    OPTION_ID_FIELD_NUMBER: _ClassVar[int]
    ACTION_FIELD_NUMBER: _ClassVar[int]
    CONTENT_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    session_id: str
    request_id: str
    option_id: str
    action: str
    content: bytes
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., session_id: _Optional[str] = ..., request_id: _Optional[str] = ..., option_id: _Optional[str] = ..., action: _Optional[str] = ..., content: _Optional[bytes] = ...) -> None: ...

class AnswerResponse(_message.Message):
    __slots__ = ("error",)
    ERROR_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ...) -> None: ...

class CancelRequest(_message.Message):
    __slots__ = ("context", "session_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    session_id: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., session_id: _Optional[str] = ...) -> None: ...

class CancelResponse(_message.Message):
    __slots__ = ("error", "cancelled")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    CANCELLED_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    cancelled: bool
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., cancelled: bool = ...) -> None: ...

class StopRequest(_message.Message):
    __slots__ = ("context", "session_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    session_id: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., session_id: _Optional[str] = ...) -> None: ...

class StopResponse(_message.Message):
    __slots__ = ("error", "session")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    SESSION_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    session: AgentSession
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., session: _Optional[_Union[AgentSession, _Mapping]] = ...) -> None: ...

class ResumeRequest(_message.Message):
    __slots__ = ("context", "session_id", "credential", "effort")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    CREDENTIAL_FIELD_NUMBER: _ClassVar[int]
    EFFORT_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    session_id: str
    credential: str
    effort: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., session_id: _Optional[str] = ..., credential: _Optional[str] = ..., effort: _Optional[str] = ...) -> None: ...

class ResumeResponse(_message.Message):
    __slots__ = ("error", "state")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    STATE_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    state: str
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., state: _Optional[str] = ...) -> None: ...

class CloseRequest(_message.Message):
    __slots__ = ("context", "session_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    session_id: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., session_id: _Optional[str] = ...) -> None: ...

class CloseResponse(_message.Message):
    __slots__ = ("error", "session")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    SESSION_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    session: AgentSession
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., session: _Optional[_Union[AgentSession, _Mapping]] = ...) -> None: ...

class SessionFilter(_message.Message):
    __slots__ = ("workspace_id", "state", "cursor", "limit", "repository", "branch")
    WORKSPACE_ID_FIELD_NUMBER: _ClassVar[int]
    STATE_FIELD_NUMBER: _ClassVar[int]
    CURSOR_FIELD_NUMBER: _ClassVar[int]
    LIMIT_FIELD_NUMBER: _ClassVar[int]
    REPOSITORY_FIELD_NUMBER: _ClassVar[int]
    BRANCH_FIELD_NUMBER: _ClassVar[int]
    workspace_id: str
    state: str
    cursor: str
    limit: int
    repository: str
    branch: str
    def __init__(self, workspace_id: _Optional[str] = ..., state: _Optional[str] = ..., cursor: _Optional[str] = ..., limit: _Optional[int] = ..., repository: _Optional[str] = ..., branch: _Optional[str] = ...) -> None: ...

class ListRequest(_message.Message):
    __slots__ = ("context", "filter")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    FILTER_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    filter: SessionFilter
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., filter: _Optional[_Union[SessionFilter, _Mapping]] = ...) -> None: ...

class ListResponse(_message.Message):
    __slots__ = ("error", "items", "cursor")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    ITEMS_FIELD_NUMBER: _ClassVar[int]
    CURSOR_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    items: _containers.RepeatedCompositeFieldContainer[AgentSession]
    cursor: str
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., items: _Optional[_Iterable[_Union[AgentSession, _Mapping]]] = ..., cursor: _Optional[str] = ...) -> None: ...

class ListAllRequest(_message.Message):
    __slots__ = ("context", "filter")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    FILTER_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    filter: SessionFilter
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., filter: _Optional[_Union[SessionFilter, _Mapping]] = ...) -> None: ...

class ListAllResponse(_message.Message):
    __slots__ = ("error", "items", "cursor")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    ITEMS_FIELD_NUMBER: _ClassVar[int]
    CURSOR_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    items: _containers.RepeatedCompositeFieldContainer[AgentSession]
    cursor: str
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., items: _Optional[_Iterable[_Union[AgentSession, _Mapping]]] = ..., cursor: _Optional[str] = ...) -> None: ...

class ListLiveRequest(_message.Message):
    __slots__ = ("context", "workspace_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    WORKSPACE_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    workspace_id: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., workspace_id: _Optional[str] = ...) -> None: ...

class ListLiveResponse(_message.Message):
    __slots__ = ("error", "items")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    ITEMS_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    items: _containers.RepeatedCompositeFieldContainer[AgentSession]
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., items: _Optional[_Iterable[_Union[AgentSession, _Mapping]]] = ...) -> None: ...

class AgentsStop(_message.Message):
    __slots__ = ("stopped", "by", "at", "reason", "ended", "version")
    STOPPED_FIELD_NUMBER: _ClassVar[int]
    BY_FIELD_NUMBER: _ClassVar[int]
    AT_FIELD_NUMBER: _ClassVar[int]
    REASON_FIELD_NUMBER: _ClassVar[int]
    ENDED_FIELD_NUMBER: _ClassVar[int]
    VERSION_FIELD_NUMBER: _ClassVar[int]
    stopped: bool
    by: str
    at: _timestamp_pb2.Timestamp
    reason: str
    ended: int
    version: int
    def __init__(self, stopped: bool = ..., by: _Optional[str] = ..., at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., reason: _Optional[str] = ..., ended: _Optional[int] = ..., version: _Optional[int] = ...) -> None: ...

class StopAllAgentsRequest(_message.Message):
    __slots__ = ("context", "reason")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    REASON_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    reason: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., reason: _Optional[str] = ...) -> None: ...

class StopAllAgentsResponse(_message.Message):
    __slots__ = ("error", "stop")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    STOP_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    stop: AgentsStop
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., stop: _Optional[_Union[AgentsStop, _Mapping]] = ...) -> None: ...

class AllowAgentsAgainRequest(_message.Message):
    __slots__ = ("context", "reason")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    REASON_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    reason: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., reason: _Optional[str] = ...) -> None: ...

class AllowAgentsAgainResponse(_message.Message):
    __slots__ = ("error", "stop")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    STOP_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    stop: AgentsStop
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., stop: _Optional[_Union[AgentsStop, _Mapping]] = ...) -> None: ...

class AgentsStopRequest(_message.Message):
    __slots__ = ("context",)
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ...) -> None: ...

class AgentsStopResponse(_message.Message):
    __slots__ = ("error", "stop")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    STOP_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    stop: AgentsStop
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., stop: _Optional[_Union[AgentsStop, _Mapping]] = ...) -> None: ...

class GetRequest(_message.Message):
    __slots__ = ("context", "session_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    session_id: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., session_id: _Optional[str] = ...) -> None: ...

class GetResponse(_message.Message):
    __slots__ = ("error", "session")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    SESSION_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    session: AgentSession
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., session: _Optional[_Union[AgentSession, _Mapping]] = ...) -> None: ...

class EventsRequest(_message.Message):
    __slots__ = ("context", "session_id", "after_seq", "limit")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    AFTER_SEQ_FIELD_NUMBER: _ClassVar[int]
    LIMIT_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    session_id: str
    after_seq: int
    limit: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., session_id: _Optional[str] = ..., after_seq: _Optional[int] = ..., limit: _Optional[int] = ...) -> None: ...

class EventsResponse(_message.Message):
    __slots__ = ("error", "events")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    EVENTS_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    events: _containers.RepeatedCompositeFieldContainer[AgentSessionEvent]
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., events: _Optional[_Iterable[_Union[AgentSessionEvent, _Mapping]]] = ...) -> None: ...

class Follow(_message.Message):
    __slots__ = ("session_id", "after_seq")
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    AFTER_SEQ_FIELD_NUMBER: _ClassVar[int]
    session_id: str
    after_seq: int
    def __init__(self, session_id: _Optional[str] = ..., after_seq: _Optional[int] = ...) -> None: ...

class AddFile(_message.Message):
    __slots__ = ("session_id", "name", "content_type", "size")
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    CONTENT_TYPE_FIELD_NUMBER: _ClassVar[int]
    SIZE_FIELD_NUMBER: _ClassVar[int]
    session_id: str
    name: str
    content_type: str
    size: int
    def __init__(self, session_id: _Optional[str] = ..., name: _Optional[str] = ..., content_type: _Optional[str] = ..., size: _Optional[int] = ...) -> None: ...

class FollowFrame(_message.Message):
    __slots__ = ("events", "end")
    EVENTS_FIELD_NUMBER: _ClassVar[int]
    END_FIELD_NUMBER: _ClassVar[int]
    events: _containers.RepeatedCompositeFieldContainer[AgentSessionEvent]
    end: bool
    def __init__(self, events: _Optional[_Iterable[_Union[AgentSessionEvent, _Mapping]]] = ..., end: bool = ...) -> None: ...

class Machine(_message.Message):
    __slots__ = ("id", "owner", "name", "account_name", "os", "arch", "node_version", "direct_allowed", "created_at", "last_seen_at", "state", "online", "removed_at", "subject_prefix", "account_id")
    ID_FIELD_NUMBER: _ClassVar[int]
    OWNER_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    ACCOUNT_NAME_FIELD_NUMBER: _ClassVar[int]
    OS_FIELD_NUMBER: _ClassVar[int]
    ARCH_FIELD_NUMBER: _ClassVar[int]
    NODE_VERSION_FIELD_NUMBER: _ClassVar[int]
    DIRECT_ALLOWED_FIELD_NUMBER: _ClassVar[int]
    CREATED_AT_FIELD_NUMBER: _ClassVar[int]
    LAST_SEEN_AT_FIELD_NUMBER: _ClassVar[int]
    STATE_FIELD_NUMBER: _ClassVar[int]
    ONLINE_FIELD_NUMBER: _ClassVar[int]
    REMOVED_AT_FIELD_NUMBER: _ClassVar[int]
    SUBJECT_PREFIX_FIELD_NUMBER: _ClassVar[int]
    ACCOUNT_ID_FIELD_NUMBER: _ClassVar[int]
    id: str
    owner: str
    name: str
    account_name: str
    os: str
    arch: str
    node_version: str
    direct_allowed: bool
    created_at: _timestamp_pb2.Timestamp
    last_seen_at: _timestamp_pb2.Timestamp
    state: str
    online: bool
    removed_at: _timestamp_pb2.Timestamp
    subject_prefix: str
    account_id: str
    def __init__(self, id: _Optional[str] = ..., owner: _Optional[str] = ..., name: _Optional[str] = ..., account_name: _Optional[str] = ..., os: _Optional[str] = ..., arch: _Optional[str] = ..., node_version: _Optional[str] = ..., direct_allowed: bool = ..., created_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., last_seen_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., state: _Optional[str] = ..., online: bool = ..., removed_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., subject_prefix: _Optional[str] = ..., account_id: _Optional[str] = ...) -> None: ...

class CreateEnrolCodeRequest(_message.Message):
    __slots__ = ("context",)
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ...) -> None: ...

class CreateEnrolCodeResponse(_message.Message):
    __slots__ = ("error", "code", "expires_at")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    CODE_FIELD_NUMBER: _ClassVar[int]
    EXPIRES_AT_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    code: str
    expires_at: _timestamp_pb2.Timestamp
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., code: _Optional[str] = ..., expires_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ...) -> None: ...

class EnrolMachineRequest(_message.Message):
    __slots__ = ("context", "code", "name", "os", "arch", "node_version")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    CODE_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    OS_FIELD_NUMBER: _ClassVar[int]
    ARCH_FIELD_NUMBER: _ClassVar[int]
    NODE_VERSION_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    code: str
    name: str
    os: str
    arch: str
    node_version: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., code: _Optional[str] = ..., name: _Optional[str] = ..., os: _Optional[str] = ..., arch: _Optional[str] = ..., node_version: _Optional[str] = ...) -> None: ...

class EnrolMachineResponse(_message.Message):
    __slots__ = ("error", "key", "key_id", "machine")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    KEY_FIELD_NUMBER: _ClassVar[int]
    KEY_ID_FIELD_NUMBER: _ClassVar[int]
    MACHINE_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    key: str
    key_id: str
    machine: Machine
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., key: _Optional[str] = ..., key_id: _Optional[str] = ..., machine: _Optional[_Union[Machine, _Mapping]] = ...) -> None: ...

class ListMachinesRequest(_message.Message):
    __slots__ = ("context", "cursor", "limit", "include_removed")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    CURSOR_FIELD_NUMBER: _ClassVar[int]
    LIMIT_FIELD_NUMBER: _ClassVar[int]
    INCLUDE_REMOVED_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    cursor: str
    limit: int
    include_removed: bool
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., cursor: _Optional[str] = ..., limit: _Optional[int] = ..., include_removed: bool = ...) -> None: ...

class ListMachinesResponse(_message.Message):
    __slots__ = ("error", "items", "cursor")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    ITEMS_FIELD_NUMBER: _ClassVar[int]
    CURSOR_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    items: _containers.RepeatedCompositeFieldContainer[Machine]
    cursor: str
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., items: _Optional[_Iterable[_Union[Machine, _Mapping]]] = ..., cursor: _Optional[str] = ...) -> None: ...

class ListAllMachinesRequest(_message.Message):
    __slots__ = ("context", "cursor", "limit", "include_removed")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    CURSOR_FIELD_NUMBER: _ClassVar[int]
    LIMIT_FIELD_NUMBER: _ClassVar[int]
    INCLUDE_REMOVED_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    cursor: str
    limit: int
    include_removed: bool
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., cursor: _Optional[str] = ..., limit: _Optional[int] = ..., include_removed: bool = ...) -> None: ...

class ListAllMachinesResponse(_message.Message):
    __slots__ = ("error", "items", "cursor")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    ITEMS_FIELD_NUMBER: _ClassVar[int]
    CURSOR_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    items: _containers.RepeatedCompositeFieldContainer[Machine]
    cursor: str
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., items: _Optional[_Iterable[_Union[Machine, _Mapping]]] = ..., cursor: _Optional[str] = ...) -> None: ...

class GetMachineRequest(_message.Message):
    __slots__ = ("context", "machine_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    MACHINE_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    machine_id: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., machine_id: _Optional[str] = ...) -> None: ...

class GetMachineResponse(_message.Message):
    __slots__ = ("error", "machine")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    MACHINE_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    machine: Machine
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., machine: _Optional[_Union[Machine, _Mapping]] = ...) -> None: ...

class RemoveMachineRequest(_message.Message):
    __slots__ = ("context", "machine_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    MACHINE_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    machine_id: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., machine_id: _Optional[str] = ...) -> None: ...

class RemoveMachineResponse(_message.Message):
    __slots__ = ("error", "machine")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    MACHINE_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    machine: Machine
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., machine: _Optional[_Union[Machine, _Mapping]] = ...) -> None: ...

class ProfileSpec(_message.Message):
    __slots__ = ("name", "description", "program", "model", "tools", "prompt", "mode", "runs", "secrets", "env", "effort")
    class SecretsEntry(_message.Message):
        __slots__ = ("key", "value")
        KEY_FIELD_NUMBER: _ClassVar[int]
        VALUE_FIELD_NUMBER: _ClassVar[int]
        key: str
        value: str
        def __init__(self, key: _Optional[str] = ..., value: _Optional[str] = ...) -> None: ...
    class EnvEntry(_message.Message):
        __slots__ = ("key", "value")
        KEY_FIELD_NUMBER: _ClassVar[int]
        VALUE_FIELD_NUMBER: _ClassVar[int]
        key: str
        value: str
        def __init__(self, key: _Optional[str] = ..., value: _Optional[str] = ...) -> None: ...
    NAME_FIELD_NUMBER: _ClassVar[int]
    DESCRIPTION_FIELD_NUMBER: _ClassVar[int]
    PROGRAM_FIELD_NUMBER: _ClassVar[int]
    MODEL_FIELD_NUMBER: _ClassVar[int]
    TOOLS_FIELD_NUMBER: _ClassVar[int]
    PROMPT_FIELD_NUMBER: _ClassVar[int]
    MODE_FIELD_NUMBER: _ClassVar[int]
    RUNS_FIELD_NUMBER: _ClassVar[int]
    SECRETS_FIELD_NUMBER: _ClassVar[int]
    ENV_FIELD_NUMBER: _ClassVar[int]
    EFFORT_FIELD_NUMBER: _ClassVar[int]
    name: str
    description: str
    program: str
    model: str
    tools: _containers.RepeatedScalarFieldContainer[str]
    prompt: str
    mode: str
    runs: str
    secrets: _containers.ScalarMap[str, str]
    env: _containers.ScalarMap[str, str]
    effort: str
    def __init__(self, name: _Optional[str] = ..., description: _Optional[str] = ..., program: _Optional[str] = ..., model: _Optional[str] = ..., tools: _Optional[_Iterable[str]] = ..., prompt: _Optional[str] = ..., mode: _Optional[str] = ..., runs: _Optional[str] = ..., secrets: _Optional[_Mapping[str, str]] = ..., env: _Optional[_Mapping[str, str]] = ..., effort: _Optional[str] = ...) -> None: ...

class AgentProfile(_message.Message):
    __slots__ = ("id", "spec", "builtin", "workspace_id", "container", "version", "created_by", "created_at", "updated_at")
    ID_FIELD_NUMBER: _ClassVar[int]
    SPEC_FIELD_NUMBER: _ClassVar[int]
    BUILTIN_FIELD_NUMBER: _ClassVar[int]
    WORKSPACE_ID_FIELD_NUMBER: _ClassVar[int]
    CONTAINER_FIELD_NUMBER: _ClassVar[int]
    VERSION_FIELD_NUMBER: _ClassVar[int]
    CREATED_BY_FIELD_NUMBER: _ClassVar[int]
    CREATED_AT_FIELD_NUMBER: _ClassVar[int]
    UPDATED_AT_FIELD_NUMBER: _ClassVar[int]
    id: str
    spec: ProfileSpec
    builtin: bool
    workspace_id: str
    container: str
    version: int
    created_by: str
    created_at: _timestamp_pb2.Timestamp
    updated_at: _timestamp_pb2.Timestamp
    def __init__(self, id: _Optional[str] = ..., spec: _Optional[_Union[ProfileSpec, _Mapping]] = ..., builtin: bool = ..., workspace_id: _Optional[str] = ..., container: _Optional[str] = ..., version: _Optional[int] = ..., created_by: _Optional[str] = ..., created_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., updated_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ...) -> None: ...

class ProfileView(_message.Message):
    __slots__ = ("profile", "usable", "model_offered", "terminal", "logins", "login_only")
    PROFILE_FIELD_NUMBER: _ClassVar[int]
    USABLE_FIELD_NUMBER: _ClassVar[int]
    MODEL_OFFERED_FIELD_NUMBER: _ClassVar[int]
    TERMINAL_FIELD_NUMBER: _ClassVar[int]
    LOGINS_FIELD_NUMBER: _ClassVar[int]
    LOGIN_ONLY_FIELD_NUMBER: _ClassVar[int]
    profile: AgentProfile
    usable: bool
    model_offered: bool
    terminal: bool
    logins: _containers.RepeatedScalarFieldContainer[str]
    login_only: bool
    def __init__(self, profile: _Optional[_Union[AgentProfile, _Mapping]] = ..., usable: bool = ..., model_offered: bool = ..., terminal: bool = ..., logins: _Optional[_Iterable[str]] = ..., login_only: bool = ...) -> None: ...

class ListProfilesRequest(_message.Message):
    __slots__ = ("context", "workspace_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    WORKSPACE_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    workspace_id: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., workspace_id: _Optional[str] = ...) -> None: ...

class ListProfilesResponse(_message.Message):
    __slots__ = ("error", "items")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    ITEMS_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    items: _containers.RepeatedCompositeFieldContainer[ProfileView]
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., items: _Optional[_Iterable[_Union[ProfileView, _Mapping]]] = ...) -> None: ...

class GetProfileRequest(_message.Message):
    __slots__ = ("context", "workspace_id", "profile_id", "stored")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    WORKSPACE_ID_FIELD_NUMBER: _ClassVar[int]
    PROFILE_ID_FIELD_NUMBER: _ClassVar[int]
    STORED_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    workspace_id: str
    profile_id: str
    stored: bool
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., workspace_id: _Optional[str] = ..., profile_id: _Optional[str] = ..., stored: bool = ...) -> None: ...

class GetProfileResponse(_message.Message):
    __slots__ = ("error", "profile")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    PROFILE_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    profile: ProfileView
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., profile: _Optional[_Union[ProfileView, _Mapping]] = ...) -> None: ...

class CreateProfileRequest(_message.Message):
    __slots__ = ("context", "workspace_id", "profile_id", "spec")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    WORKSPACE_ID_FIELD_NUMBER: _ClassVar[int]
    PROFILE_ID_FIELD_NUMBER: _ClassVar[int]
    SPEC_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    workspace_id: str
    profile_id: str
    spec: ProfileSpec
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., workspace_id: _Optional[str] = ..., profile_id: _Optional[str] = ..., spec: _Optional[_Union[ProfileSpec, _Mapping]] = ...) -> None: ...

class CreateProfileResponse(_message.Message):
    __slots__ = ("error", "profile")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    PROFILE_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    profile: AgentProfile
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., profile: _Optional[_Union[AgentProfile, _Mapping]] = ...) -> None: ...

class UpdateProfileRequest(_message.Message):
    __slots__ = ("context", "workspace_id", "profile_id", "spec", "version")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    WORKSPACE_ID_FIELD_NUMBER: _ClassVar[int]
    PROFILE_ID_FIELD_NUMBER: _ClassVar[int]
    SPEC_FIELD_NUMBER: _ClassVar[int]
    VERSION_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    workspace_id: str
    profile_id: str
    spec: ProfileSpec
    version: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., workspace_id: _Optional[str] = ..., profile_id: _Optional[str] = ..., spec: _Optional[_Union[ProfileSpec, _Mapping]] = ..., version: _Optional[int] = ...) -> None: ...

class UpdateProfileResponse(_message.Message):
    __slots__ = ("error", "profile")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    PROFILE_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    profile: AgentProfile
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., profile: _Optional[_Union[AgentProfile, _Mapping]] = ...) -> None: ...

class DeleteProfileRequest(_message.Message):
    __slots__ = ("context", "workspace_id", "profile_id", "version")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    WORKSPACE_ID_FIELD_NUMBER: _ClassVar[int]
    PROFILE_ID_FIELD_NUMBER: _ClassVar[int]
    VERSION_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    workspace_id: str
    profile_id: str
    version: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., workspace_id: _Optional[str] = ..., profile_id: _Optional[str] = ..., version: _Optional[int] = ...) -> None: ...

class DeleteProfileResponse(_message.Message):
    __slots__ = ("error",)
    ERROR_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ...) -> None: ...

class UsageWindow(_message.Message):
    __slots__ = ("name", "utilization", "resets_at")
    NAME_FIELD_NUMBER: _ClassVar[int]
    UTILIZATION_FIELD_NUMBER: _ClassVar[int]
    RESETS_AT_FIELD_NUMBER: _ClassVar[int]
    name: str
    utilization: float
    resets_at: _timestamp_pb2.Timestamp
    def __init__(self, name: _Optional[str] = ..., utilization: _Optional[float] = ..., resets_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ...) -> None: ...

class UsageReading(_message.Message):
    __slots__ = ("read_at", "windows", "extra_usage")
    READ_AT_FIELD_NUMBER: _ClassVar[int]
    WINDOWS_FIELD_NUMBER: _ClassVar[int]
    EXTRA_USAGE_FIELD_NUMBER: _ClassVar[int]
    read_at: _timestamp_pb2.Timestamp
    windows: _containers.RepeatedCompositeFieldContainer[UsageWindow]
    extra_usage: bool
    def __init__(self, read_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., windows: _Optional[_Iterable[_Union[UsageWindow, _Mapping]]] = ..., extra_usage: bool = ...) -> None: ...

class Login(_message.Message):
    __slots__ = ("id", "owner", "kind", "name", "state", "created_at", "updated_at", "token_set_at", "acknowledged_at", "acknowledgement_version", "key_id", "out_until", "reading", "usage_available", "usage_checked_at")
    ID_FIELD_NUMBER: _ClassVar[int]
    OWNER_FIELD_NUMBER: _ClassVar[int]
    KIND_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    STATE_FIELD_NUMBER: _ClassVar[int]
    CREATED_AT_FIELD_NUMBER: _ClassVar[int]
    UPDATED_AT_FIELD_NUMBER: _ClassVar[int]
    TOKEN_SET_AT_FIELD_NUMBER: _ClassVar[int]
    ACKNOWLEDGED_AT_FIELD_NUMBER: _ClassVar[int]
    ACKNOWLEDGEMENT_VERSION_FIELD_NUMBER: _ClassVar[int]
    KEY_ID_FIELD_NUMBER: _ClassVar[int]
    OUT_UNTIL_FIELD_NUMBER: _ClassVar[int]
    READING_FIELD_NUMBER: _ClassVar[int]
    USAGE_AVAILABLE_FIELD_NUMBER: _ClassVar[int]
    USAGE_CHECKED_AT_FIELD_NUMBER: _ClassVar[int]
    id: str
    owner: str
    kind: str
    name: str
    state: str
    created_at: _timestamp_pb2.Timestamp
    updated_at: _timestamp_pb2.Timestamp
    token_set_at: _timestamp_pb2.Timestamp
    acknowledged_at: _timestamp_pb2.Timestamp
    acknowledgement_version: int
    key_id: str
    out_until: _timestamp_pb2.Timestamp
    reading: UsageReading
    usage_available: bool
    usage_checked_at: _timestamp_pb2.Timestamp
    def __init__(self, id: _Optional[str] = ..., owner: _Optional[str] = ..., kind: _Optional[str] = ..., name: _Optional[str] = ..., state: _Optional[str] = ..., created_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., updated_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., token_set_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., acknowledged_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., acknowledgement_version: _Optional[int] = ..., key_id: _Optional[str] = ..., out_until: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., reading: _Optional[_Union[UsageReading, _Mapping]] = ..., usage_available: bool = ..., usage_checked_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ...) -> None: ...

class LoginOrder(_message.Message):
    __slots__ = ("kind", "entries")
    KIND_FIELD_NUMBER: _ClassVar[int]
    ENTRIES_FIELD_NUMBER: _ClassVar[int]
    kind: str
    entries: _containers.RepeatedScalarFieldContainer[str]
    def __init__(self, kind: _Optional[str] = ..., entries: _Optional[_Iterable[str]] = ...) -> None: ...

class ListLoginsRequest(_message.Message):
    __slots__ = ("context", "kind")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    KIND_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    kind: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., kind: _Optional[str] = ...) -> None: ...

class ListLoginsResponse(_message.Message):
    __slots__ = ("error", "logins", "orders")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    LOGINS_FIELD_NUMBER: _ClassVar[int]
    ORDERS_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    logins: _containers.RepeatedCompositeFieldContainer[Login]
    orders: _containers.RepeatedCompositeFieldContainer[LoginOrder]
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., logins: _Optional[_Iterable[_Union[Login, _Mapping]]] = ..., orders: _Optional[_Iterable[_Union[LoginOrder, _Mapping]]] = ...) -> None: ...

class GetLoginRequest(_message.Message):
    __slots__ = ("context", "login_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    LOGIN_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    login_id: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., login_id: _Optional[str] = ...) -> None: ...

class GetLoginResponse(_message.Message):
    __slots__ = ("error", "login")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    LOGIN_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    login: Login
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., login: _Optional[_Union[Login, _Mapping]] = ...) -> None: ...

class RenameLoginRequest(_message.Message):
    __slots__ = ("context", "login_id", "name")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    LOGIN_ID_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    login_id: str
    name: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., login_id: _Optional[str] = ..., name: _Optional[str] = ...) -> None: ...

class RenameLoginResponse(_message.Message):
    __slots__ = ("error", "login")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    LOGIN_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    login: Login
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., login: _Optional[_Union[Login, _Mapping]] = ...) -> None: ...

class RemoveLoginRequest(_message.Message):
    __slots__ = ("context", "login_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    LOGIN_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    login_id: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., login_id: _Optional[str] = ...) -> None: ...

class RemoveLoginResponse(_message.Message):
    __slots__ = ("error",)
    ERROR_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ...) -> None: ...

class SetLoginOrderRequest(_message.Message):
    __slots__ = ("context", "kind", "entries")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    KIND_FIELD_NUMBER: _ClassVar[int]
    ENTRIES_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    kind: str
    entries: _containers.RepeatedScalarFieldContainer[str]
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., kind: _Optional[str] = ..., entries: _Optional[_Iterable[str]] = ...) -> None: ...

class SetLoginOrderResponse(_message.Message):
    __slots__ = ("error", "order")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    ORDER_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    order: LoginOrder
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., order: _Optional[_Union[LoginOrder, _Mapping]] = ...) -> None: ...

class RefreshLoginUsageRequest(_message.Message):
    __slots__ = ("context", "login_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    LOGIN_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    login_id: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., login_id: _Optional[str] = ...) -> None: ...

class RefreshLoginUsageResponse(_message.Message):
    __slots__ = ("error", "login")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    LOGIN_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    login: Login
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., login: _Optional[_Union[Login, _Mapping]] = ...) -> None: ...

class DirectModeRequest(_message.Message):
    __slots__ = ("context", "workspace_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    WORKSPACE_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    workspace_id: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., workspace_id: _Optional[str] = ...) -> None: ...

class DirectModeResponse(_message.Message):
    __slots__ = ("error", "organisation_allows")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    ORGANISATION_ALLOWS_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    organisation_allows: bool
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., organisation_allows: bool = ...) -> None: ...

class TakeOverRequest(_message.Message):
    __slots__ = ("context", "session_id", "cancel_turn")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    CANCEL_TURN_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    session_id: str
    cancel_turn: bool
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., session_id: _Optional[str] = ..., cancel_turn: bool = ...) -> None: ...

class TakeOverResponse(_message.Message):
    __slots__ = ("error", "session")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    SESSION_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    session: AgentSession
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., session: _Optional[_Union[AgentSession, _Mapping]] = ...) -> None: ...

class GiveBackRequest(_message.Message):
    __slots__ = ("context", "session_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    session_id: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., session_id: _Optional[str] = ...) -> None: ...

class GiveBackResponse(_message.Message):
    __slots__ = ("error", "session")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    SESSION_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    session: AgentSession
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., session: _Optional[_Union[AgentSession, _Mapping]] = ...) -> None: ...

class AttachTerminalRequest(_message.Message):
    __slots__ = ("context", "session_id", "cols", "rows", "frames_inbox")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    COLS_FIELD_NUMBER: _ClassVar[int]
    ROWS_FIELD_NUMBER: _ClassVar[int]
    FRAMES_INBOX_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    session_id: str
    cols: int
    rows: int
    frames_inbox: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., session_id: _Optional[str] = ..., cols: _Optional[int] = ..., rows: _Optional[int] = ..., frames_inbox: _Optional[str] = ...) -> None: ...

class AttachTerminalResponse(_message.Message):
    __slots__ = ("error", "frames_inbox", "tab_id")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    FRAMES_INBOX_FIELD_NUMBER: _ClassVar[int]
    TAB_ID_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    frames_inbox: str
    tab_id: str
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., frames_inbox: _Optional[str] = ..., tab_id: _Optional[str] = ...) -> None: ...

class AllowedHost(_message.Message):
    __slots__ = ("host", "port", "binaries", "protocol", "access", "note")
    HOST_FIELD_NUMBER: _ClassVar[int]
    PORT_FIELD_NUMBER: _ClassVar[int]
    BINARIES_FIELD_NUMBER: _ClassVar[int]
    PROTOCOL_FIELD_NUMBER: _ClassVar[int]
    ACCESS_FIELD_NUMBER: _ClassVar[int]
    NOTE_FIELD_NUMBER: _ClassVar[int]
    host: str
    port: int
    binaries: _containers.RepeatedScalarFieldContainer[str]
    protocol: str
    access: str
    note: str
    def __init__(self, host: _Optional[str] = ..., port: _Optional[int] = ..., binaries: _Optional[_Iterable[str]] = ..., protocol: _Optional[str] = ..., access: _Optional[str] = ..., note: _Optional[str] = ...) -> None: ...

class HostPattern(_message.Message):
    __slots__ = ("host", "port")
    HOST_FIELD_NUMBER: _ClassVar[int]
    PORT_FIELD_NUMBER: _ClassVar[int]
    host: str
    port: int
    def __init__(self, host: _Optional[str] = ..., port: _Optional[int] = ...) -> None: ...

class SandboxPolicyDocument(_message.Message):
    __slots__ = ("container", "allowed", "blocked", "may_allow", "access_requests", "version", "updated_by", "updated_at", "direct_on_machines")
    CONTAINER_FIELD_NUMBER: _ClassVar[int]
    ALLOWED_FIELD_NUMBER: _ClassVar[int]
    BLOCKED_FIELD_NUMBER: _ClassVar[int]
    MAY_ALLOW_FIELD_NUMBER: _ClassVar[int]
    ACCESS_REQUESTS_FIELD_NUMBER: _ClassVar[int]
    VERSION_FIELD_NUMBER: _ClassVar[int]
    UPDATED_BY_FIELD_NUMBER: _ClassVar[int]
    UPDATED_AT_FIELD_NUMBER: _ClassVar[int]
    DIRECT_ON_MACHINES_FIELD_NUMBER: _ClassVar[int]
    container: str
    allowed: _containers.RepeatedCompositeFieldContainer[AllowedHost]
    blocked: _containers.RepeatedCompositeFieldContainer[HostPattern]
    may_allow: _containers.RepeatedCompositeFieldContainer[HostPattern]
    access_requests: bool
    version: int
    updated_by: str
    updated_at: _timestamp_pb2.Timestamp
    direct_on_machines: bool
    def __init__(self, container: _Optional[str] = ..., allowed: _Optional[_Iterable[_Union[AllowedHost, _Mapping]]] = ..., blocked: _Optional[_Iterable[_Union[HostPattern, _Mapping]]] = ..., may_allow: _Optional[_Iterable[_Union[HostPattern, _Mapping]]] = ..., access_requests: bool = ..., version: _Optional[int] = ..., updated_by: _Optional[str] = ..., updated_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., direct_on_machines: bool = ...) -> None: ...

class SandboxPolicyRule(_message.Message):
    __slots__ = ("name", "host", "port", "binaries", "protocol", "access", "source", "note")
    NAME_FIELD_NUMBER: _ClassVar[int]
    HOST_FIELD_NUMBER: _ClassVar[int]
    PORT_FIELD_NUMBER: _ClassVar[int]
    BINARIES_FIELD_NUMBER: _ClassVar[int]
    PROTOCOL_FIELD_NUMBER: _ClassVar[int]
    ACCESS_FIELD_NUMBER: _ClassVar[int]
    SOURCE_FIELD_NUMBER: _ClassVar[int]
    NOTE_FIELD_NUMBER: _ClassVar[int]
    name: str
    host: str
    port: int
    binaries: _containers.RepeatedScalarFieldContainer[str]
    protocol: str
    access: str
    source: str
    note: str
    def __init__(self, name: _Optional[str] = ..., host: _Optional[str] = ..., port: _Optional[int] = ..., binaries: _Optional[_Iterable[str]] = ..., protocol: _Optional[str] = ..., access: _Optional[str] = ..., source: _Optional[str] = ..., note: _Optional[str] = ...) -> None: ...

class InactiveSandboxPolicyRule(_message.Message):
    __slots__ = ("rule", "reason", "detail")
    RULE_FIELD_NUMBER: _ClassVar[int]
    REASON_FIELD_NUMBER: _ClassVar[int]
    DETAIL_FIELD_NUMBER: _ClassVar[int]
    rule: SandboxPolicyRule
    reason: str
    detail: str
    def __init__(self, rule: _Optional[_Union[SandboxPolicyRule, _Mapping]] = ..., reason: _Optional[str] = ..., detail: _Optional[str] = ...) -> None: ...

class EffectiveSandboxPolicy(_message.Message):
    __slots__ = ("container", "rules", "inactive", "hash")
    CONTAINER_FIELD_NUMBER: _ClassVar[int]
    RULES_FIELD_NUMBER: _ClassVar[int]
    INACTIVE_FIELD_NUMBER: _ClassVar[int]
    HASH_FIELD_NUMBER: _ClassVar[int]
    container: str
    rules: _containers.RepeatedCompositeFieldContainer[SandboxPolicyRule]
    inactive: _containers.RepeatedCompositeFieldContainer[InactiveSandboxPolicyRule]
    hash: str
    def __init__(self, container: _Optional[str] = ..., rules: _Optional[_Iterable[_Union[SandboxPolicyRule, _Mapping]]] = ..., inactive: _Optional[_Iterable[_Union[InactiveSandboxPolicyRule, _Mapping]]] = ..., hash: _Optional[str] = ...) -> None: ...

class GetSandboxPolicyRequest(_message.Message):
    __slots__ = ("context", "container")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    CONTAINER_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    container: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., container: _Optional[str] = ...) -> None: ...

class GetSandboxPolicyResponse(_message.Message):
    __slots__ = ("error", "policy")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    POLICY_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    policy: SandboxPolicyDocument
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., policy: _Optional[_Union[SandboxPolicyDocument, _Mapping]] = ...) -> None: ...

class UpdateSandboxPolicyRequest(_message.Message):
    __slots__ = ("context", "container", "policy", "if_version")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    CONTAINER_FIELD_NUMBER: _ClassVar[int]
    POLICY_FIELD_NUMBER: _ClassVar[int]
    IF_VERSION_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    container: str
    policy: SandboxPolicyDocument
    if_version: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., container: _Optional[str] = ..., policy: _Optional[_Union[SandboxPolicyDocument, _Mapping]] = ..., if_version: _Optional[int] = ...) -> None: ...

class UpdateSandboxPolicyResponse(_message.Message):
    __slots__ = ("error", "policy", "sandboxes_updated", "sandboxes_failed", "sandboxes_pending")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    POLICY_FIELD_NUMBER: _ClassVar[int]
    SANDBOXES_UPDATED_FIELD_NUMBER: _ClassVar[int]
    SANDBOXES_FAILED_FIELD_NUMBER: _ClassVar[int]
    SANDBOXES_PENDING_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    policy: SandboxPolicyDocument
    sandboxes_updated: int
    sandboxes_failed: int
    sandboxes_pending: int
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., policy: _Optional[_Union[SandboxPolicyDocument, _Mapping]] = ..., sandboxes_updated: _Optional[int] = ..., sandboxes_failed: _Optional[int] = ..., sandboxes_pending: _Optional[int] = ...) -> None: ...

class EffectiveSandboxPolicyRequest(_message.Message):
    __slots__ = ("context", "container")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    CONTAINER_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    container: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., container: _Optional[str] = ...) -> None: ...

class EffectiveSandboxPolicyResponse(_message.Message):
    __slots__ = ("error", "effective")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    EFFECTIVE_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    effective: EffectiveSandboxPolicy
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., effective: _Optional[_Union[EffectiveSandboxPolicy, _Mapping]] = ...) -> None: ...

class AccessRequestRecord(_message.Message):
    __slots__ = ("id", "session_id", "sandbox_id", "container", "organization", "workspace", "project", "host", "port", "binary", "protocol", "access", "rule", "state", "reason", "decided_by", "scope", "created_at", "updated_at", "decided_at", "owner")
    ID_FIELD_NUMBER: _ClassVar[int]
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    SANDBOX_ID_FIELD_NUMBER: _ClassVar[int]
    CONTAINER_FIELD_NUMBER: _ClassVar[int]
    ORGANIZATION_FIELD_NUMBER: _ClassVar[int]
    WORKSPACE_FIELD_NUMBER: _ClassVar[int]
    PROJECT_FIELD_NUMBER: _ClassVar[int]
    HOST_FIELD_NUMBER: _ClassVar[int]
    PORT_FIELD_NUMBER: _ClassVar[int]
    BINARY_FIELD_NUMBER: _ClassVar[int]
    PROTOCOL_FIELD_NUMBER: _ClassVar[int]
    ACCESS_FIELD_NUMBER: _ClassVar[int]
    RULE_FIELD_NUMBER: _ClassVar[int]
    STATE_FIELD_NUMBER: _ClassVar[int]
    REASON_FIELD_NUMBER: _ClassVar[int]
    DECIDED_BY_FIELD_NUMBER: _ClassVar[int]
    SCOPE_FIELD_NUMBER: _ClassVar[int]
    CREATED_AT_FIELD_NUMBER: _ClassVar[int]
    UPDATED_AT_FIELD_NUMBER: _ClassVar[int]
    DECIDED_AT_FIELD_NUMBER: _ClassVar[int]
    OWNER_FIELD_NUMBER: _ClassVar[int]
    id: str
    session_id: str
    sandbox_id: str
    container: str
    organization: str
    workspace: str
    project: str
    host: str
    port: int
    binary: str
    protocol: str
    access: str
    rule: SandboxPolicyRule
    state: str
    reason: str
    decided_by: str
    scope: str
    created_at: _timestamp_pb2.Timestamp
    updated_at: _timestamp_pb2.Timestamp
    decided_at: _timestamp_pb2.Timestamp
    owner: str
    def __init__(self, id: _Optional[str] = ..., session_id: _Optional[str] = ..., sandbox_id: _Optional[str] = ..., container: _Optional[str] = ..., organization: _Optional[str] = ..., workspace: _Optional[str] = ..., project: _Optional[str] = ..., host: _Optional[str] = ..., port: _Optional[int] = ..., binary: _Optional[str] = ..., protocol: _Optional[str] = ..., access: _Optional[str] = ..., rule: _Optional[_Union[SandboxPolicyRule, _Mapping]] = ..., state: _Optional[str] = ..., reason: _Optional[str] = ..., decided_by: _Optional[str] = ..., scope: _Optional[str] = ..., created_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., updated_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., decided_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., owner: _Optional[str] = ...) -> None: ...

class AnswerAccessRequest(_message.Message):
    __slots__ = ("context", "session_id", "request_id", "approve", "scope")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    REQUEST_ID_FIELD_NUMBER: _ClassVar[int]
    APPROVE_FIELD_NUMBER: _ClassVar[int]
    SCOPE_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    session_id: str
    request_id: str
    approve: bool
    scope: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., session_id: _Optional[str] = ..., request_id: _Optional[str] = ..., approve: bool = ..., scope: _Optional[str] = ...) -> None: ...

class AnswerAccessResponse(_message.Message):
    __slots__ = ("error", "request")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    REQUEST_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    request: AccessRequestRecord
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., request: _Optional[_Union[AccessRequestRecord, _Mapping]] = ...) -> None: ...

class ListAccessRequestsRequest(_message.Message):
    __slots__ = ("context", "container", "state", "cursor", "limit")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    CONTAINER_FIELD_NUMBER: _ClassVar[int]
    STATE_FIELD_NUMBER: _ClassVar[int]
    CURSOR_FIELD_NUMBER: _ClassVar[int]
    LIMIT_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    container: str
    state: str
    cursor: str
    limit: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., container: _Optional[str] = ..., state: _Optional[str] = ..., cursor: _Optional[str] = ..., limit: _Optional[int] = ...) -> None: ...

class ListAccessRequestsResponse(_message.Message):
    __slots__ = ("error", "items", "cursor")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    ITEMS_FIELD_NUMBER: _ClassVar[int]
    CURSOR_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    items: _containers.RepeatedCompositeFieldContainer[AccessRequestRecord]
    cursor: str
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., items: _Optional[_Iterable[_Union[AccessRequestRecord, _Mapping]]] = ..., cursor: _Optional[str] = ...) -> None: ...

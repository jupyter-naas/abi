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
    __slots__ = ("request_id", "kind")
    REQUEST_ID_FIELD_NUMBER: _ClassVar[int]
    KIND_FIELD_NUMBER: _ClassVar[int]
    request_id: str
    kind: str
    def __init__(self, request_id: _Optional[str] = ..., kind: _Optional[str] = ...) -> None: ...

class AgentSession(_message.Message):
    __slots__ = ("id", "owner", "workspace_id", "profile_id", "state", "created_at", "updated_at", "last_activity_at", "container", "title", "acp_session_id", "agent", "mode", "current_turn_id", "open_requests", "last_seq", "runner", "version", "machine_id", "direct", "environment_id", "repository", "branch")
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
    def __init__(self, id: _Optional[str] = ..., owner: _Optional[str] = ..., workspace_id: _Optional[str] = ..., profile_id: _Optional[str] = ..., state: _Optional[str] = ..., created_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., updated_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., last_activity_at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ..., container: _Optional[str] = ..., title: _Optional[str] = ..., acp_session_id: _Optional[str] = ..., agent: _Optional[_Union[AgentInfo, _Mapping]] = ..., mode: _Optional[str] = ..., current_turn_id: _Optional[str] = ..., open_requests: _Optional[_Iterable[_Union[RequestRef, _Mapping]]] = ..., last_seq: _Optional[int] = ..., runner: _Optional[str] = ..., version: _Optional[int] = ..., machine_id: _Optional[str] = ..., direct: bool = ..., environment_id: _Optional[str] = ..., repository: _Optional[str] = ..., branch: _Optional[str] = ...) -> None: ...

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
    __slots__ = ("type", "text")
    TYPE_FIELD_NUMBER: _ClassVar[int]
    TEXT_FIELD_NUMBER: _ClassVar[int]
    type: str
    text: str
    def __init__(self, type: _Optional[str] = ..., text: _Optional[str] = ...) -> None: ...

class StartRequest(_message.Message):
    __slots__ = ("context", "workspace_id", "profile_id", "title", "prompt", "machine_id", "direct", "repository", "branch")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    WORKSPACE_ID_FIELD_NUMBER: _ClassVar[int]
    PROFILE_ID_FIELD_NUMBER: _ClassVar[int]
    TITLE_FIELD_NUMBER: _ClassVar[int]
    PROMPT_FIELD_NUMBER: _ClassVar[int]
    MACHINE_ID_FIELD_NUMBER: _ClassVar[int]
    DIRECT_FIELD_NUMBER: _ClassVar[int]
    REPOSITORY_FIELD_NUMBER: _ClassVar[int]
    BRANCH_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    workspace_id: str
    profile_id: str
    title: str
    prompt: _containers.RepeatedCompositeFieldContainer[ContentBlock]
    machine_id: str
    direct: bool
    repository: str
    branch: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., workspace_id: _Optional[str] = ..., profile_id: _Optional[str] = ..., title: _Optional[str] = ..., prompt: _Optional[_Iterable[_Union[ContentBlock, _Mapping]]] = ..., machine_id: _Optional[str] = ..., direct: bool = ..., repository: _Optional[str] = ..., branch: _Optional[str] = ...) -> None: ...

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

class ResumeRequest(_message.Message):
    __slots__ = ("context", "session_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    session_id: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., session_id: _Optional[str] = ...) -> None: ...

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
    __slots__ = ("workspace_id", "state", "cursor", "limit")
    WORKSPACE_ID_FIELD_NUMBER: _ClassVar[int]
    STATE_FIELD_NUMBER: _ClassVar[int]
    CURSOR_FIELD_NUMBER: _ClassVar[int]
    LIMIT_FIELD_NUMBER: _ClassVar[int]
    workspace_id: str
    state: str
    cursor: str
    limit: int
    def __init__(self, workspace_id: _Optional[str] = ..., state: _Optional[str] = ..., cursor: _Optional[str] = ..., limit: _Optional[int] = ...) -> None: ...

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
    __slots__ = ("name", "description", "program", "model", "tools", "prompt", "mode", "runs", "secrets", "env")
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
    def __init__(self, name: _Optional[str] = ..., description: _Optional[str] = ..., program: _Optional[str] = ..., model: _Optional[str] = ..., tools: _Optional[_Iterable[str]] = ..., prompt: _Optional[str] = ..., mode: _Optional[str] = ..., runs: _Optional[str] = ..., secrets: _Optional[_Mapping[str, str]] = ..., env: _Optional[_Mapping[str, str]] = ...) -> None: ...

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
    __slots__ = ("profile", "usable", "model_offered")
    PROFILE_FIELD_NUMBER: _ClassVar[int]
    USABLE_FIELD_NUMBER: _ClassVar[int]
    MODEL_OFFERED_FIELD_NUMBER: _ClassVar[int]
    profile: AgentProfile
    usable: bool
    model_offered: bool
    def __init__(self, profile: _Optional[_Union[AgentProfile, _Mapping]] = ..., usable: bool = ..., model_offered: bool = ...) -> None: ...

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

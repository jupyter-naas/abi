import datetime

from naas_abi_proto.common.v1 import common_pb2 as _common_pb2
from google.protobuf import timestamp_pb2 as _timestamp_pb2
from google.protobuf.internal import containers as _containers
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from collections.abc import Iterable as _Iterable, Mapping as _Mapping
from typing import ClassVar as _ClassVar, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class NodeFacts(_message.Message):
    __slots__ = ("os", "arch", "node_version", "direct_allowed", "gateway_ready", "open_sessions")
    OS_FIELD_NUMBER: _ClassVar[int]
    ARCH_FIELD_NUMBER: _ClassVar[int]
    NODE_VERSION_FIELD_NUMBER: _ClassVar[int]
    DIRECT_ALLOWED_FIELD_NUMBER: _ClassVar[int]
    GATEWAY_READY_FIELD_NUMBER: _ClassVar[int]
    OPEN_SESSIONS_FIELD_NUMBER: _ClassVar[int]
    os: str
    arch: str
    node_version: str
    direct_allowed: bool
    gateway_ready: bool
    open_sessions: _containers.RepeatedScalarFieldContainer[str]
    def __init__(self, os: _Optional[str] = ..., arch: _Optional[str] = ..., node_version: _Optional[str] = ..., direct_allowed: bool = ..., gateway_ready: bool = ..., open_sessions: _Optional[_Iterable[str]] = ...) -> None: ...

class Heartbeat(_message.Message):
    __slots__ = ("facts", "at")
    FACTS_FIELD_NUMBER: _ClassVar[int]
    AT_FIELD_NUMBER: _ClassVar[int]
    facts: NodeFacts
    at: _timestamp_pb2.Timestamp
    def __init__(self, facts: _Optional[_Union[NodeFacts, _Mapping]] = ..., at: _Optional[_Union[datetime.datetime, _timestamp_pb2.Timestamp, _Mapping]] = ...) -> None: ...

class PingRequest(_message.Message):
    __slots__ = ("context",)
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ...) -> None: ...

class PingResponse(_message.Message):
    __slots__ = ("error", "facts")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    FACTS_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    facts: NodeFacts
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., facts: _Optional[_Union[NodeFacts, _Mapping]] = ...) -> None: ...

class OpenRequest(_message.Message):
    __slots__ = ("context", "session_id", "owner", "command", "args", "env", "cwd", "image", "network_policy", "credentials", "direct", "tty", "cols", "rows")
    class EnvEntry(_message.Message):
        __slots__ = ("key", "value")
        KEY_FIELD_NUMBER: _ClassVar[int]
        VALUE_FIELD_NUMBER: _ClassVar[int]
        key: str
        value: str
        def __init__(self, key: _Optional[str] = ..., value: _Optional[str] = ...) -> None: ...
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    OWNER_FIELD_NUMBER: _ClassVar[int]
    COMMAND_FIELD_NUMBER: _ClassVar[int]
    ARGS_FIELD_NUMBER: _ClassVar[int]
    ENV_FIELD_NUMBER: _ClassVar[int]
    CWD_FIELD_NUMBER: _ClassVar[int]
    IMAGE_FIELD_NUMBER: _ClassVar[int]
    NETWORK_POLICY_FIELD_NUMBER: _ClassVar[int]
    CREDENTIALS_FIELD_NUMBER: _ClassVar[int]
    DIRECT_FIELD_NUMBER: _ClassVar[int]
    TTY_FIELD_NUMBER: _ClassVar[int]
    COLS_FIELD_NUMBER: _ClassVar[int]
    ROWS_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    session_id: str
    owner: str
    command: str
    args: _containers.RepeatedScalarFieldContainer[str]
    env: _containers.ScalarMap[str, str]
    cwd: str
    image: str
    network_policy: bytes
    credentials: _containers.RepeatedScalarFieldContainer[str]
    direct: bool
    tty: bool
    cols: int
    rows: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., session_id: _Optional[str] = ..., owner: _Optional[str] = ..., command: _Optional[str] = ..., args: _Optional[_Iterable[str]] = ..., env: _Optional[_Mapping[str, str]] = ..., cwd: _Optional[str] = ..., image: _Optional[str] = ..., network_policy: _Optional[bytes] = ..., credentials: _Optional[_Iterable[str]] = ..., direct: bool = ..., tty: bool = ..., cols: _Optional[int] = ..., rows: _Optional[int] = ...) -> None: ...

class OpenResponse(_message.Message):
    __slots__ = ("error", "process_id", "output_inbox", "direct", "cwd")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    PROCESS_ID_FIELD_NUMBER: _ClassVar[int]
    OUTPUT_INBOX_FIELD_NUMBER: _ClassVar[int]
    DIRECT_FIELD_NUMBER: _ClassVar[int]
    CWD_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    process_id: str
    output_inbox: str
    direct: bool
    cwd: str
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., process_id: _Optional[str] = ..., output_inbox: _Optional[str] = ..., direct: bool = ..., cwd: _Optional[str] = ...) -> None: ...

class InputRequest(_message.Message):
    __slots__ = ("context", "process_id", "data", "eof")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    PROCESS_ID_FIELD_NUMBER: _ClassVar[int]
    DATA_FIELD_NUMBER: _ClassVar[int]
    EOF_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    process_id: str
    data: bytes
    eof: bool
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., process_id: _Optional[str] = ..., data: _Optional[bytes] = ..., eof: bool = ...) -> None: ...

class InputResponse(_message.Message):
    __slots__ = ("error",)
    ERROR_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ...) -> None: ...

class KillRequest(_message.Message):
    __slots__ = ("context", "process_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    PROCESS_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    process_id: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., process_id: _Optional[str] = ...) -> None: ...

class KillResponse(_message.Message):
    __slots__ = ("error",)
    ERROR_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ...) -> None: ...

class ResizeRequest(_message.Message):
    __slots__ = ("context", "process_id", "cols", "rows")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    PROCESS_ID_FIELD_NUMBER: _ClassVar[int]
    COLS_FIELD_NUMBER: _ClassVar[int]
    ROWS_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    process_id: str
    cols: int
    rows: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., process_id: _Optional[str] = ..., cols: _Optional[int] = ..., rows: _Optional[int] = ...) -> None: ...

class ResizeResponse(_message.Message):
    __slots__ = ("error",)
    ERROR_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ...) -> None: ...

class StatusRequest(_message.Message):
    __slots__ = ("context", "process_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    PROCESS_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    process_id: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., process_id: _Optional[str] = ...) -> None: ...

class StatusResponse(_message.Message):
    __slots__ = ("error", "running", "exit_status", "stderr_tail")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    RUNNING_FIELD_NUMBER: _ClassVar[int]
    EXIT_STATUS_FIELD_NUMBER: _ClassVar[int]
    STDERR_TAIL_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    running: bool
    exit_status: int
    stderr_tail: str
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., running: bool = ..., exit_status: _Optional[int] = ..., stderr_tail: _Optional[str] = ...) -> None: ...

class CloseSessionRequest(_message.Message):
    __slots__ = ("context", "session_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    session_id: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., session_id: _Optional[str] = ...) -> None: ...

class CloseSessionResponse(_message.Message):
    __slots__ = ("error",)
    ERROR_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ...) -> None: ...

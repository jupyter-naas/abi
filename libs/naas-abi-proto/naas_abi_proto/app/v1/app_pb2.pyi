from naas_abi_proto.common.v1 import common_pb2 as _common_pb2
from google.protobuf.internal import containers as _containers
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from collections.abc import Iterable as _Iterable, Mapping as _Mapping
from typing import ClassVar as _ClassVar, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class Header(_message.Message):
    __slots__ = ("name", "value")
    NAME_FIELD_NUMBER: _ClassVar[int]
    VALUE_FIELD_NUMBER: _ClassVar[int]
    name: str
    value: str
    def __init__(self, name: _Optional[str] = ..., value: _Optional[str] = ...) -> None: ...

class HttpRequest(_message.Message):
    __slots__ = ("context", "app", "method", "path", "query", "headers", "body", "root_path", "user_id", "principal_id", "principal_kind", "principal_name", "body_follows", "body_inbox", "max_body_bytes", "workspace_id", "platform_files", "org_files")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    APP_FIELD_NUMBER: _ClassVar[int]
    METHOD_FIELD_NUMBER: _ClassVar[int]
    PATH_FIELD_NUMBER: _ClassVar[int]
    QUERY_FIELD_NUMBER: _ClassVar[int]
    HEADERS_FIELD_NUMBER: _ClassVar[int]
    BODY_FIELD_NUMBER: _ClassVar[int]
    ROOT_PATH_FIELD_NUMBER: _ClassVar[int]
    USER_ID_FIELD_NUMBER: _ClassVar[int]
    PRINCIPAL_ID_FIELD_NUMBER: _ClassVar[int]
    PRINCIPAL_KIND_FIELD_NUMBER: _ClassVar[int]
    PRINCIPAL_NAME_FIELD_NUMBER: _ClassVar[int]
    BODY_FOLLOWS_FIELD_NUMBER: _ClassVar[int]
    BODY_INBOX_FIELD_NUMBER: _ClassVar[int]
    MAX_BODY_BYTES_FIELD_NUMBER: _ClassVar[int]
    WORKSPACE_ID_FIELD_NUMBER: _ClassVar[int]
    PLATFORM_FILES_FIELD_NUMBER: _ClassVar[int]
    ORG_FILES_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    app: str
    method: str
    path: str
    query: str
    headers: _containers.RepeatedCompositeFieldContainer[Header]
    body: bytes
    root_path: str
    user_id: str
    principal_id: str
    principal_kind: str
    principal_name: str
    body_follows: bool
    body_inbox: str
    max_body_bytes: int
    workspace_id: str
    platform_files: str
    org_files: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., app: _Optional[str] = ..., method: _Optional[str] = ..., path: _Optional[str] = ..., query: _Optional[str] = ..., headers: _Optional[_Iterable[_Union[Header, _Mapping]]] = ..., body: _Optional[bytes] = ..., root_path: _Optional[str] = ..., user_id: _Optional[str] = ..., principal_id: _Optional[str] = ..., principal_kind: _Optional[str] = ..., principal_name: _Optional[str] = ..., body_follows: bool = ..., body_inbox: _Optional[str] = ..., max_body_bytes: _Optional[int] = ..., workspace_id: _Optional[str] = ..., platform_files: _Optional[str] = ..., org_files: _Optional[str] = ...) -> None: ...

class HttpResponse(_message.Message):
    __slots__ = ("error", "status", "headers", "body", "body_follows", "body_inbox")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    STATUS_FIELD_NUMBER: _ClassVar[int]
    HEADERS_FIELD_NUMBER: _ClassVar[int]
    BODY_FIELD_NUMBER: _ClassVar[int]
    BODY_FOLLOWS_FIELD_NUMBER: _ClassVar[int]
    BODY_INBOX_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    status: int
    headers: _containers.RepeatedCompositeFieldContainer[Header]
    body: bytes
    body_follows: bool
    body_inbox: str
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., status: _Optional[int] = ..., headers: _Optional[_Iterable[_Union[Header, _Mapping]]] = ..., body: _Optional[bytes] = ..., body_follows: bool = ..., body_inbox: _Optional[str] = ...) -> None: ...

class BodyPull(_message.Message):
    __slots__ = ("sequence", "cancel")
    SEQUENCE_FIELD_NUMBER: _ClassVar[int]
    CANCEL_FIELD_NUMBER: _ClassVar[int]
    sequence: int
    cancel: bool
    def __init__(self, sequence: _Optional[int] = ..., cancel: bool = ...) -> None: ...

class BodyChunk(_message.Message):
    __slots__ = ("error", "sequence", "data", "last")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    SEQUENCE_FIELD_NUMBER: _ClassVar[int]
    DATA_FIELD_NUMBER: _ClassVar[int]
    LAST_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    sequence: int
    data: bytes
    last: bool
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., sequence: _Optional[int] = ..., data: _Optional[bytes] = ..., last: bool = ...) -> None: ...

class WebSocketOpen(_message.Message):
    __slots__ = ("context", "app", "path", "query", "headers", "root_path", "user_id", "principal_id", "principal_kind", "principal_name", "workspace_id", "subprotocols", "frames_inbox")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    APP_FIELD_NUMBER: _ClassVar[int]
    PATH_FIELD_NUMBER: _ClassVar[int]
    QUERY_FIELD_NUMBER: _ClassVar[int]
    HEADERS_FIELD_NUMBER: _ClassVar[int]
    ROOT_PATH_FIELD_NUMBER: _ClassVar[int]
    USER_ID_FIELD_NUMBER: _ClassVar[int]
    PRINCIPAL_ID_FIELD_NUMBER: _ClassVar[int]
    PRINCIPAL_KIND_FIELD_NUMBER: _ClassVar[int]
    PRINCIPAL_NAME_FIELD_NUMBER: _ClassVar[int]
    WORKSPACE_ID_FIELD_NUMBER: _ClassVar[int]
    SUBPROTOCOLS_FIELD_NUMBER: _ClassVar[int]
    FRAMES_INBOX_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    app: str
    path: str
    query: str
    headers: _containers.RepeatedCompositeFieldContainer[Header]
    root_path: str
    user_id: str
    principal_id: str
    principal_kind: str
    principal_name: str
    workspace_id: str
    subprotocols: _containers.RepeatedScalarFieldContainer[str]
    frames_inbox: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., app: _Optional[str] = ..., path: _Optional[str] = ..., query: _Optional[str] = ..., headers: _Optional[_Iterable[_Union[Header, _Mapping]]] = ..., root_path: _Optional[str] = ..., user_id: _Optional[str] = ..., principal_id: _Optional[str] = ..., principal_kind: _Optional[str] = ..., principal_name: _Optional[str] = ..., workspace_id: _Optional[str] = ..., subprotocols: _Optional[_Iterable[str]] = ..., frames_inbox: _Optional[str] = ...) -> None: ...

class WebSocketAccepted(_message.Message):
    __slots__ = ("error", "accepted", "subprotocol", "headers", "frames_inbox", "close_code", "close_reason")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    ACCEPTED_FIELD_NUMBER: _ClassVar[int]
    SUBPROTOCOL_FIELD_NUMBER: _ClassVar[int]
    HEADERS_FIELD_NUMBER: _ClassVar[int]
    FRAMES_INBOX_FIELD_NUMBER: _ClassVar[int]
    CLOSE_CODE_FIELD_NUMBER: _ClassVar[int]
    CLOSE_REASON_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    accepted: bool
    subprotocol: str
    headers: _containers.RepeatedCompositeFieldContainer[Header]
    frames_inbox: str
    close_code: int
    close_reason: str
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., accepted: bool = ..., subprotocol: _Optional[str] = ..., headers: _Optional[_Iterable[_Union[Header, _Mapping]]] = ..., frames_inbox: _Optional[str] = ..., close_code: _Optional[int] = ..., close_reason: _Optional[str] = ...) -> None: ...

class WebSocketFrame(_message.Message):
    __slots__ = ("text", "data", "more", "close", "close_code", "close_reason")
    TEXT_FIELD_NUMBER: _ClassVar[int]
    DATA_FIELD_NUMBER: _ClassVar[int]
    MORE_FIELD_NUMBER: _ClassVar[int]
    CLOSE_FIELD_NUMBER: _ClassVar[int]
    CLOSE_CODE_FIELD_NUMBER: _ClassVar[int]
    CLOSE_REASON_FIELD_NUMBER: _ClassVar[int]
    text: bool
    data: bytes
    more: bool
    close: bool
    close_code: int
    close_reason: str
    def __init__(self, text: bool = ..., data: _Optional[bytes] = ..., more: bool = ..., close: bool = ..., close_code: _Optional[int] = ..., close_reason: _Optional[str] = ...) -> None: ...

class FramePull(_message.Message):
    __slots__ = ("sequence", "cancel", "hold")
    SEQUENCE_FIELD_NUMBER: _ClassVar[int]
    CANCEL_FIELD_NUMBER: _ClassVar[int]
    HOLD_FIELD_NUMBER: _ClassVar[int]
    sequence: int
    cancel: bool
    hold: bool
    def __init__(self, sequence: _Optional[int] = ..., cancel: bool = ..., hold: bool = ...) -> None: ...

class FrameBatch(_message.Message):
    __slots__ = ("error", "sequence", "frames")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    SEQUENCE_FIELD_NUMBER: _ClassVar[int]
    FRAMES_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    sequence: int
    frames: _containers.RepeatedCompositeFieldContainer[WebSocketFrame]
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., sequence: _Optional[int] = ..., frames: _Optional[_Iterable[_Union[WebSocketFrame, _Mapping]]] = ...) -> None: ...

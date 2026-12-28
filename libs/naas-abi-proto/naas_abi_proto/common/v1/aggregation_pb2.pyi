from google.protobuf.internal import containers as _containers
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from collections.abc import Iterable as _Iterable, Mapping as _Mapping
from typing import ClassVar as _ClassVar, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class Scalar(_message.Message):
    __slots__ = ("string_value", "int_value", "float_value", "bool_value", "datetime_value")
    STRING_VALUE_FIELD_NUMBER: _ClassVar[int]
    INT_VALUE_FIELD_NUMBER: _ClassVar[int]
    FLOAT_VALUE_FIELD_NUMBER: _ClassVar[int]
    BOOL_VALUE_FIELD_NUMBER: _ClassVar[int]
    DATETIME_VALUE_FIELD_NUMBER: _ClassVar[int]
    string_value: str
    int_value: int
    float_value: float
    bool_value: bool
    datetime_value: str
    def __init__(self, string_value: _Optional[str] = ..., int_value: _Optional[int] = ..., float_value: _Optional[float] = ..., bool_value: bool = ..., datetime_value: _Optional[str] = ...) -> None: ...

class FieldPath(_message.Message):
    __slots__ = ("keys",)
    KEYS_FIELD_NUMBER: _ClassVar[int]
    keys: _containers.RepeatedScalarFieldContainer[str]
    def __init__(self, keys: _Optional[_Iterable[str]] = ...) -> None: ...

class GroupKey(_message.Message):
    __slots__ = ("path", "since", "step_seconds")
    PATH_FIELD_NUMBER: _ClassVar[int]
    SINCE_FIELD_NUMBER: _ClassVar[int]
    STEP_SECONDS_FIELD_NUMBER: _ClassVar[int]
    path: FieldPath
    since: str
    step_seconds: int
    def __init__(self, path: _Optional[_Union[FieldPath, _Mapping]] = ..., since: _Optional[str] = ..., step_seconds: _Optional[int] = ...) -> None: ...

class Grouping(_message.Message):
    __slots__ = ("by", "latest", "quantile_of", "quantile")
    BY_FIELD_NUMBER: _ClassVar[int]
    LATEST_FIELD_NUMBER: _ClassVar[int]
    QUANTILE_OF_FIELD_NUMBER: _ClassVar[int]
    QUANTILE_FIELD_NUMBER: _ClassVar[int]
    by: _containers.RepeatedCompositeFieldContainer[GroupKey]
    latest: FieldPath
    quantile_of: FieldPath
    quantile: float
    def __init__(self, by: _Optional[_Iterable[_Union[GroupKey, _Mapping]]] = ..., latest: _Optional[_Union[FieldPath, _Mapping]] = ..., quantile_of: _Optional[_Union[FieldPath, _Mapping]] = ..., quantile: _Optional[float] = ...) -> None: ...

class Group(_message.Message):
    __slots__ = ("keys", "count", "latest", "quantile")
    KEYS_FIELD_NUMBER: _ClassVar[int]
    COUNT_FIELD_NUMBER: _ClassVar[int]
    LATEST_FIELD_NUMBER: _ClassVar[int]
    QUANTILE_FIELD_NUMBER: _ClassVar[int]
    keys: _containers.RepeatedCompositeFieldContainer[Scalar]
    count: int
    latest: str
    quantile: Scalar
    def __init__(self, keys: _Optional[_Iterable[_Union[Scalar, _Mapping]]] = ..., count: _Optional[int] = ..., latest: _Optional[str] = ..., quantile: _Optional[_Union[Scalar, _Mapping]] = ...) -> None: ...

class Groups(_message.Message):
    __slots__ = ("groups",)
    GROUPS_FIELD_NUMBER: _ClassVar[int]
    groups: _containers.RepeatedCompositeFieldContainer[Group]
    def __init__(self, groups: _Optional[_Iterable[_Union[Group, _Mapping]]] = ...) -> None: ...

class Aggregation(_message.Message):
    __slots__ = ("groupings", "truncated")
    GROUPINGS_FIELD_NUMBER: _ClassVar[int]
    TRUNCATED_FIELD_NUMBER: _ClassVar[int]
    groupings: _containers.RepeatedCompositeFieldContainer[Groups]
    truncated: bool
    def __init__(self, groupings: _Optional[_Iterable[_Union[Groups, _Mapping]]] = ..., truncated: bool = ...) -> None: ...

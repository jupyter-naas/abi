"""Lossless conversion of portable document values to their protobuf contract."""

import math
from datetime import datetime, timezone
from typing import Any

from naas_abi_proto.document.v1 import document_pb2 as pb


def _set_value(target: pb.Value, value: Any) -> None:
    """Writes ``value`` into ``target``, in place: a document has many small values, and
    a message made for each one and then copied costs twice the time."""
    kind = type(value)
    if kind is str:
        if "\x00" in value:
            raise ValueError("Document strings cannot contain NUL")
        target.string_value = value
    elif value is None:
        target.null_value = True
    elif kind is bool:
        target.bool_value = value
    elif kind is int:
        target.int_value = value
    elif kind is float and math.isfinite(value):
        target.float_value = value
    elif kind is bytes:
        target.bytes_value = value
    elif isinstance(value, datetime):
        if value.utcoffset() is None:
            raise ValueError("Document datetimes must be timezone-aware")
        target.datetime_value = value.astimezone(timezone.utc).isoformat()
    elif isinstance(value, list):
        target.list_value.SetInParent()  # an empty list is a list too
        for item in value:
            _set_value(target.list_value.items.add(), item)
    elif isinstance(value, dict):
        target.object_value.SetInParent()
        _set_data(target.object_value, value)
    else:
        raise ValueError(f"Unsupported document value: {type(value).__name__}")


def _set_data(target: pb.Data, data: dict[str, Any]) -> None:
    if not isinstance(data, dict) or any(
        not isinstance(k, str) or "\x00" in k for k in data
    ):
        raise ValueError("Document data requires string keys without NUL")
    fields = target.fields
    for key, value in data.items():
        _set_value(fields[key], value)


def encode_value(value: Any) -> pb.Value:
    encoded = pb.Value()
    _set_value(encoded, value)
    return encoded


def decode_value(value: pb.Value) -> Any:
    kind = value.WhichOneof("kind")
    if kind is None:
        raise ValueError("Document value has no kind")
    if kind == "null_value":
        return None
    if kind == "datetime_value":
        result = datetime.fromisoformat(value.datetime_value)
        if result.utcoffset() is None:
            raise ValueError("Document datetimes must be timezone-aware")
        return result.astimezone(timezone.utc)
    if kind == "list_value":
        return [decode_value(v) for v in value.list_value.items]
    if kind == "object_value":
        return decode_data(value.object_value)
    return getattr(value, kind)


def encode_data(data: dict[str, Any]) -> pb.Data:
    encoded = pb.Data()
    _set_data(encoded, data)
    return encoded


def decode_data(data: pb.Data) -> dict[str, Any]:
    return {k: decode_value(v) for k, v in data.fields.items()}

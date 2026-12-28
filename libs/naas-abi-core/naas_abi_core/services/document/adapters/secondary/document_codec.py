"""Portable JSON values with tagged dates/bytes and canonical object keys."""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime
from decimal import Decimal
from enum import IntEnum
from functools import lru_cache
from typing import Any, cast

from naas_abi_core.services.document.DocumentPort import MAX_SAFE_INTEGER, Value


class ValueKind(IntEnum):
    NULL = 0
    BOOL = 1
    NUMBER = 2
    STRING = 3
    DATETIME = 4
    BYTES = 5
    ARRAY = 6
    OBJECT = 7


def bytes_sort_key(value: bytes) -> str:
    return value.hex()


def encoded_bytes_sort_key(value: str | None) -> str:
    return bytes_sort_key(base64.b64decode(value, validate=True)) if value else ""


def value_sort_parts(value: Value) -> tuple[int, int | float, str]:
    if value is None:
        return (ValueKind.NULL, 0, "")
    if isinstance(value, bool):
        return (ValueKind.BOOL, int(value), "")
    if isinstance(value, (int, float)):
        return (ValueKind.NUMBER, value, "")
    if isinstance(value, str):
        return (ValueKind.STRING, 0, value)
    if isinstance(value, datetime):
        return (ValueKind.DATETIME, 0, encode(value)["$v"])
    if isinstance(value, bytes):
        return (ValueKind.BYTES, 0, bytes_sort_key(value))
    return (ValueKind.ARRAY if isinstance(value, list) else ValueKind.OBJECT, 0, "")


def storage_key(key: str) -> str:
    return "$" + key if key.startswith("$") else key


def encode(value: Value) -> Any:
    if isinstance(value, datetime):
        return {
            "$t": "datetime",
            "$v": value.astimezone(UTC).isoformat(timespec="microseconds"),
        }
    if isinstance(value, bytes):
        return {"$t": "bytes", "$v": base64.b64encode(value).decode("ascii")}
    if isinstance(value, float) and value == 0.0:
        # PostgreSQL's `numeric` type has no negative-zero representation, so
        # normalize -0.0 to 0.0 here to keep both backends round-trip identical.
        return 0.0
    if isinstance(value, list):
        return [encode(item) for item in value]
    if isinstance(value, dict):
        return {storage_key(key): encode(item) for key, item in value.items()}
    return value


def _is_port_integer(value: int, portable: bool) -> bool:
    if portable:
        return -MAX_SAFE_INTEGER <= value <= MAX_SAFE_INTEGER
    return -(2**63) <= value < 2**63


def decode(value: Any, portable: bool = False) -> Value:
    """Read a stored value. ``portable`` is for a collection with a partition
    key, whose integers are within ±(2**53 - 1)."""
    # JSONB expands exponent-form floats into integer text. Integers outside
    # the port's range cannot originate from the port, so make them floats
    # again. For example, JSONB writes the float 1e18 as 1000000000000000000:
    # it reads back as a float, and a partitioned collection takes it again.
    if type(value) is int and not _is_port_integer(value, portable):
        return float(value)
    if isinstance(value, float) and value.is_integer():
        integer = int(Decimal(str(value)))
        if _is_port_integer(integer, portable) and integer != value:
            return integer
    if isinstance(value, dict):
        if value.get("$t") == "datetime":
            return datetime.fromisoformat(value["$v"])
        if value.get("$t") == "bytes":
            return base64.b64decode(value["$v"], validate=True)
        return {
            key[1:] if key.startswith("$$") else key: decode(item, portable)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [decode(item, portable) for item in value]
    return cast(Value, value)


def dumps(value: Any) -> str:
    """Canonical object serialization for equality, indexes, and cursors."""
    return json.dumps(
        value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


@lru_cache(maxsize=8)
def sqlite_field(raw: str | None, key: str) -> str | None:
    """Look up a literal key, including quotes/backslashes on older SQLite.

    One statement asks for the same field of a row several times (rank, value,
    order): the last few answers are kept, so the row is parsed once per field.
    Only an object has fields: None for the field of anything else."""
    data = None if raw is None else json.loads(raw)
    return dumps(data[key]) if isinstance(data, dict) and key in data else None


def equality_key(value: Any) -> Any:
    """Match JSONB equality: numeric 1 == 1.0, but true != 1, recursively."""
    if isinstance(value, float) and value.is_integer():
        return int(Decimal(str(value)))
    if isinstance(value, list):
        return [equality_key(item) for item in value]
    if isinstance(value, dict):
        return {key: equality_key(item) for key, item in value.items()}
    return value


# What ``sqlite_json_key`` starts with for every date.
DATE_KEY = dumps({"$t": "datetime", "$v": ""}).removesuffix('"}')


def sqlite_json_key(raw: str | None) -> str | None:
    if raw is None or raw == "null":
        return None
    return dumps(equality_key(json.loads(raw)))


def sqlite_numeric_text(raw: str) -> str:
    """Preserve JSON decimal numbers without SQLite REAL conversion."""
    return str(json.loads(raw))


def compare_numeric_text(left: str, right: str) -> int:
    a, b = Decimal(left), Decimal(right)
    return (a > b) - (a < b)


def sqlite_legacy_json_key(raw: str | None) -> str | None:
    """Keep old expression indexes usable until ensure_collection rebuilds them."""
    if raw is None or raw == "null":
        return None

    def binary_integer(token: str) -> int | float:
        value = float(token)
        return int(value) if value.is_integer() else value

    return dumps(json.loads(raw, parse_float=binary_integer))

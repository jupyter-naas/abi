"""EventBridge-style dict filters translated to SQLite JSON1 SQL.

A filter is a dict whose keys are dotted paths into the stored event JSON
and whose values are one of:

- a scalar (equals)
- a list (IN)
- an operator dict, e.g. ``{"gte": 5}``, ``{"prefix": "user-"}``,
  ``{"in": [...]}``, ``{"exists": False}``, ``{"ne": "x"}``

Multiple keys are AND-joined. The whole thing is a small declarative
subset of EventBridge's content-filter language, with keys of its own:

- ``"$or": [filter, ...]``: any of the filters (each one a whole filter, its
  keys AND-joined); an empty list matches nothing, an empty filter everything;
- ``"$and": [filter, ...]``: all of them, for filters whose keys would clash
  in one dict (two ``$or``); an empty list matches everything;
- ``"$not": filter``: what the filter does not match, an event without the key
  included (a missing value never matches, so its negation does);
- ``"$type"``: the event's type IRI (the stored column, not the payload), with
  a scalar, a list or the ``eq``, ``ne``, ``in``, ``prefix``, ``suffix`` and
  ``contains`` operators, compared exactly (case and wildcards included).

Path safety: keys are restricted to ``[A-Za-z0-9_.\\-]+`` so they cannot
break out of the SQL string. Values are always parameterized.
"""

from __future__ import annotations

import re
from typing import Any

_PATH_RE = re.compile(r"^[A-Za-z0-9_\-]+(?:\.[A-Za-z0-9_\-]+)*$")

_NUMERIC_OPS = {"gt", "gte", "lt", "lte"}


class FilterError(ValueError):
    """Raised when a filter dict is malformed."""


def path_parts(key: str) -> list[str]:
    """The keys along a dotted filter path; raises ``FilterError`` if invalid."""
    if not _PATH_RE.match(key):
        raise FilterError(
            f"Invalid filter path {key!r}: must match {_PATH_RE.pattern}"
        )
    return key.split(".")


def _path_to_json_path(key: str) -> str:
    path_parts(key)
    return "$." + key


def _extractor(column: str, key: str) -> str:
    """SQLite JSON1 extractor for a dotted path key."""
    return f"{column} ->> '{_path_to_json_path(key)}'"


OR = "$or"
AND = "$and"
NOT = "$not"
TYPE = "$type"
_TYPE_OPS = {"eq", "ne", "in", "prefix", "suffix", "contains"}


def branches(value: Any, key: str = OR) -> list[dict[str, Any]]:
    """The filters of an ``$or`` or ``$and``; raises ``FilterError`` unless a list
    of dicts."""
    if not isinstance(value, list) or not all(isinstance(b, dict) for b in value):
        raise FilterError(f"{key} takes a list of filters, not {value!r}")
    return value


def negated(value: Any) -> dict[str, Any]:
    """The filter of a ``$not``; raises ``FilterError`` unless a dict."""
    if not isinstance(value, dict):
        raise FilterError(f"{NOT} takes a filter, not {value!r}")
    return value


def type_ops(value: Any) -> list[tuple[str, Any]]:
    """A ``$type`` value as (operator, operand) pairs; raises ``FilterError`` on
    an operator a type does not take."""
    if isinstance(value, dict):
        for op in value:
            if op not in _TYPE_OPS:
                raise FilterError(f"{TYPE} does not take the operator {op!r}")
        return list(value.items())
    if isinstance(value, list):
        return [("in", value)]
    return [("eq", value)]


def build_where(
    filter: dict[str, Any],
    column: str = "payload",
    type_column: str = "event_type",
) -> tuple[str, list]:
    """Translate a filter dict to (SQL WHERE fragment, params list).

    The SQL fragment does NOT include the leading "WHERE" or "AND". The
    caller composes it into a larger query. ``$type`` reads ``type_column``.

    Returns ("", []) if the filter is empty.
    """
    if not filter:
        return "", []
    return _where(filter, column, type_column)


def _where(filter: dict[str, Any], column: str, type_column: str) -> tuple[str, list]:
    if not filter:
        return "1 = 1", []

    clauses: list[str] = []
    params: list[Any] = []

    for key, value in filter.items():
        if key == OR:
            parts = []
            for branch in branches(value):
                sql, branch_params = _where(branch, column, type_column)
                parts.append(f"({sql})")
                params.extend(branch_params)
            clauses.append("(" + " OR ".join(parts) + ")" if parts else "0 = 1")
            continue
        if key == AND:
            for branch in branches(value, AND):
                sql, branch_params = _where(branch, column, type_column)
                clauses.append(f"({sql})")
                params.extend(branch_params)
            continue
        if key == NOT:
            sql, inner = _where(negated(value), column, type_column)
            # A missing value is NULL in SQL and "no match" in memory: NOT of NULL
            # must read as a match, as the in-memory matcher has it.
            clauses.append(f"NOT COALESCE(({sql}), 0)")
            params.extend(inner)
            continue
        if key == TYPE:
            for op, operand in type_ops(value):
                _emit_type_op(type_column, op, operand, clauses, params)
            continue

        ext = _extractor(column, key)

        if isinstance(value, dict):
            # Operator dict: one or more {op: value} pairs, AND-joined.
            for op, opval in value.items():
                _emit_op(ext, op, opval, clauses, params)

        elif isinstance(value, list):
            if not value:
                # `key IN ()` is always false — mark as never-matches.
                clauses.append("0 = 1")
            else:
                placeholders = ",".join("?" for _ in value)
                clauses.append(f"{ext} IN ({placeholders})")
                params.extend(str(v) for v in value)

        elif value is None:
            clauses.append(f"{ext} IS NULL")

        else:
            clauses.append(f"{ext} = ?")
            params.append(_param(value))

    return " AND ".join(clauses), params


def _emit_type_op(
    column: str, op: str, val: Any, clauses: list[str], params: list[Any]
) -> None:
    """The type column, compared exactly: SQLite's LIKE ignores case and reads
    ``_`` as a wildcard, so prefixes and suffixes compare substrings instead."""
    if op == "eq":
        clauses.append(f"{column} = ?")
        params.append(str(val))
    elif op == "ne":
        clauses.append(f"{column} != ?")
        params.append(str(val))
    elif op == "in":
        if not isinstance(val, list) or not val:
            clauses.append("0 = 1")
        else:
            clauses.append(f"{column} IN ({','.join('?' for _ in val)})")
            params.extend(str(v) for v in val)
    elif not str(val):
        clauses.append("1 = 1")
    elif op == "prefix":
        clauses.append(f"substr({column}, 1, ?) = ?")
        params.extend([len(str(val)), str(val)])
    elif op == "suffix":
        clauses.append(f"substr({column}, -?) = ?")
        params.extend([len(str(val)), str(val)])
    else:  # contains
        clauses.append(f"instr({column}, ?) > 0")
        params.append(str(val))


def _emit_op(ext: str, op: str, val: Any, clauses: list[str], params: list[Any]) -> None:
    if op == "gte":
        clauses.append(f"CAST({ext} AS REAL) >= ?")
        params.append(val)
    elif op == "gt":
        clauses.append(f"CAST({ext} AS REAL) > ?")
        params.append(val)
    elif op == "lte":
        clauses.append(f"CAST({ext} AS REAL) <= ?")
        params.append(val)
    elif op == "lt":
        clauses.append(f"CAST({ext} AS REAL) < ?")
        params.append(val)
    elif op == "ne":
        clauses.append(f"{ext} != ?")
        params.append(_param(val))
    elif op == "eq":
        clauses.append(f"{ext} = ?")
        params.append(_param(val))
    elif op == "in":
        if not isinstance(val, list) or not val:
            clauses.append("0 = 1")
        else:
            placeholders = ",".join("?" for _ in val)
            clauses.append(f"{ext} IN ({placeholders})")
            params.extend(str(v) for v in val)
    elif op == "prefix":
        clauses.append(f"{ext} LIKE ?")
        params.append(f"{val}%")
    elif op == "suffix":
        clauses.append(f"{ext} LIKE ?")
        params.append(f"%{val}")
    elif op == "contains":
        clauses.append(f"{ext} LIKE ?")
        params.append(f"%{val}%")
    elif op == "exists":
        if val:
            clauses.append(f"{ext} IS NOT NULL")
        else:
            clauses.append(f"{ext} IS NULL")
    else:
        raise FilterError(f"Unknown filter operator: {op!r}")


def _param(value: Any) -> Any:
    """Coerce a scalar to a SQLite-bindable form (matching JSON1 ->> output)."""
    if isinstance(value, bool):
        # JSON1 ->> renders booleans as 1/0 strings? Actually as the JSON literal "true"/"false".
        # Use the string form so equality compares the same way.
        return "true" if value else "false"
    if value is None:
        return None
    # JSON1's ->> always returns text for non-null scalars; equality works
    # naturally when we pass a string. For numbers, ->> returns the numeric
    # text representation, so str() lines up.
    return str(value)


# ---------------------------------------------------------------------------
# In-memory matcher — same semantics, for live subscriber filtering
# ---------------------------------------------------------------------------


def matches(data: dict, filter: dict[str, Any], event_type: str | None = None) -> bool:
    """Evaluate the filter against an already-deserialized event dict.

    ``$type`` reads ``event_type``, else the payload's own ``_class_uri``."""
    if not filter:
        return True
    for key, expected in filter.items():
        if key == OR:
            if not any(matches(data, b, event_type) for b in branches(expected)):
                return False
        elif key == AND:
            if not all(matches(data, b, event_type) for b in branches(expected, AND)):
                return False
        elif key == NOT:
            if matches(data, negated(expected), event_type):
                return False
        elif key == TYPE:
            actual = event_type if event_type is not None else data.get("_class_uri")
            for op, operand in type_ops(expected):
                if not _match_op(actual, op, operand):
                    return False
        else:
            path_parts(key)
            actual = _walk_path(data, key)
            if not _match_value(actual, expected):
                return False
    return True


def _walk_path(data: Any, key: str) -> Any:
    cur = data
    for part in key.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
    return cur


def _match_value(actual: Any, expected: Any) -> bool:
    if isinstance(expected, dict):
        for op, val in expected.items():
            if not _match_op(actual, op, val):
                return False
        return True
    if isinstance(expected, list):
        return actual in expected
    if expected is None:
        return actual is None
    # Normalize for string-coerced storage compatibility.
    return str(actual) == str(expected) if actual is not None else False


def _match_op(actual: Any, op: str, val: Any) -> bool:
    if op == "exists":
        return (actual is not None) is bool(val)
    if actual is None:
        # null doesn't satisfy any other operator (consistent with SQL).
        return False
    if op == "eq":
        return str(actual) == str(val)
    if op == "ne":
        return str(actual) != str(val)
    if op == "in":
        return actual in (val or [])
    if op in _NUMERIC_OPS:
        try:
            a = float(actual)
            b = float(val)
        except (TypeError, ValueError):
            return False
        return {"gt": a > b, "gte": a >= b, "lt": a < b, "lte": a <= b}[op]
    if op == "prefix":
        return isinstance(actual, str) and actual.startswith(str(val))
    if op == "suffix":
        return isinstance(actual, str) and actual.endswith(str(val))
    if op == "contains":
        return isinstance(actual, str) and str(val) in actual
    raise FilterError(f"Unknown filter operator: {op!r}")

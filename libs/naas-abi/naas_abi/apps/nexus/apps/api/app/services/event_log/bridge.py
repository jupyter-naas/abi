"""Activity ↔ Permissions in the pages (#1869, S7 of
docs/adr/20261209_activity_permissions_bridge.md): what each action emits, and what
authorized an event.

Pure functions over the catalogs and the stored records, as ``summary`` is:

- ``emits``: the actions of some services, each with the event types it names
  (``ActionSpec.events``, the reverse of ``abi:realizesAction``), and those types with how
  many the log holds and when the last one was (``EventService.event_types``: one
  ``GROUP BY`` over the log's ``(event_type, seq)`` index, the Types tab's read). Access ›
  Core Services and Modules read it once per page.
- ``authorization_records``: IAM's records of a call (``abi:ActionPerformed``,
  ``abi:ActionDenied``, #1865) of an event's trace, the one that authorized it first: an
  action the event's type realizes, then the same span. Activity's inspector reads them
  as "Authorized by".

The catalogs are the engine's (IAM's own, the kernel services', ``module``) and Nexus's
``nexus``: what this process imports. A module's own ``iam_catalog.yaml`` (none in this
repository) is not walked for on a request.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from datetime import timedelta
from functools import lru_cache
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.event_log.summary import (
    ABI_NAMESPACE,
    InvalidFrameError,
    _parse,
    label_of,
    service_of,
)
from naas_abi_core.services.iam.catalog import ActionCatalog

ACTION_PERFORMED = f"{ABI_NAMESPACE}ActionPerformed"
ACTION_DENIED = f"{ABI_NAMESPACE}ActionDenied"
AUTHORIZATION_TYPES = (ACTION_PERFORMED, ACTION_DENIED)
# An action record is noted when IAM decides and recorded when the call returns: the
# window read around the event's time, either side (a streamed call can last minutes).
AUTHORIZATION_WINDOW = timedelta(hours=1)
# At most this many records of one trace are read, and this many answered.
MAX_TRACE_RECORDS = 200
MAX_RECORDS = 10

MATCH_ACTION = "action"  # an action the event's type realizes
MATCH_SPAN = "span"  # another action, in the event's span
MATCH_TRACE = "trace"  # another action of the same call


@lru_cache(maxsize=1)
def platform_catalogs() -> tuple[ActionCatalog, ...]:
    """The engine's catalogs and Nexus's, by service."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.catalog import NEXUS_CATALOG
    from naas_abi_core.services.iam.action_types import engine_catalogs

    return tuple(sorted((*engine_catalogs(), NEXUS_CATALOG), key=lambda c: c.service))


def actions_of(
    catalogs: Iterable[ActionCatalog], services: Iterable[str] | None = None
) -> list[dict[str, Any]]:
    """The actions of ``services`` (every one when None), by service then name, each with
    its level, resource types and the event types it names."""
    wanted = {s.strip() for s in services or () if s and s.strip()} or None
    out: list[dict[str, Any]] = []
    for catalog in sorted(catalogs, key=lambda c: c.service):
        if wanted is not None and catalog.service not in wanted:
            continue
        for spec in sorted(catalog.actions, key=lambda a: a.name):
            out.append(
                {
                    "action": catalog.qualified(spec.name),
                    "service": catalog.service,
                    "name": spec.name,
                    "level": spec.level,
                    "resource_types": list(spec.resource_types),
                    "events": list(spec.events),
                }
            )
    return out


def realizing_actions(catalogs: Iterable[ActionCatalog]) -> dict[str, tuple[str, ...]]:
    """Each event type with the actions that name it (``abi:realizesAction``'s values)."""
    found: dict[str, list[str]] = {}
    for catalog in catalogs:
        for spec in catalog.actions:
            for event_type in spec.events:
                found.setdefault(event_type, []).append(catalog.qualified(spec.name))
    return {event_type: tuple(sorted(set(names))) for event_type, names in found.items()}


def emits(
    catalogs: Iterable[ActionCatalog],
    services: Iterable[str] | None,
    stored: Iterable[Any],
    *,
    counted: bool = True,
) -> dict[str, Any]:
    """The actions of ``services`` and the event types they emit, each type with its count
    and last one in the log (``stored``: ``event_type``, ``count``, ``last_timestamp``; a type
    not stored has none). ``counted`` False: the log could not be read."""
    actions = actions_of(catalogs, services)
    summaries = {s.event_type: s for s in stored}
    types = []
    for event_type in sorted({e for a in actions for e in a["events"]}):
        summary = summaries.get(event_type)
        types.append(
            {
                "event_type": event_type,
                "label": label_of(event_type),
                "service": service_of(event_type),
                "count": int(summary.count) if summary else 0,
                "last_at": (summary.last_timestamp or None) if summary else None,
            }
        )
    return {"actions": actions, "types": types, "counted": counted}


def authorization_filter(trace_id: str) -> dict[str, Any]:
    """IAM's action records of one trace."""
    return {
        "$and": [
            {"$type": {"in": list(AUTHORIZATION_TYPES)}},
            {"trace_id": {"in": [trace_id]}},
        ]
    }


def authorization_window(at: str | None) -> tuple[str | None, str | None]:
    """The times read around an event's (``AUTHORIZATION_WINDOW`` either side), or no bound
    without one. ``InvalidFrameError`` for a time that cannot be read."""
    if not at:
        return None, None
    moment = _parse(at)
    return (
        (moment - AUTHORIZATION_WINDOW).isoformat(),
        (moment + AUTHORIZATION_WINDOW).isoformat(),
    )


def _payload(raw: Any) -> Mapping[str, Any]:
    if isinstance(raw, Mapping):
        return raw
    try:
        decoded = json.loads(raw) if raw is not None else {}
    except (TypeError, ValueError):
        return {}
    return decoded if isinstance(decoded, dict) else {}


def _text(value: Any) -> str | None:
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return str(value)
    return None


def _record(row: Any) -> dict[str, Any] | None:
    data = _payload(row.payload)
    action = _text(data.get("action_name"))
    if not action:
        return None
    index = data.get("statement_index")
    return {
        "uri": row.id,
        "type": row.event_type,
        "decision": "allowed" if row.event_type == ACTION_PERFORMED else "denied",
        "action": action,
        "action_class": _text(data.get("action_class")),
        "access_level": _text(data.get("access_level")),
        "resource": _text(data.get("resource_name")),
        "outcome": _text(data.get("outcome")),
        "reason": _text(data.get("decision_reason")),
        "policy_id": _text(data.get("policy_id")),
        "statement_index": index
        if isinstance(index, int) and not isinstance(index, bool)
        else None,
        "statement_sid": _text(data.get("statement_sid")),
        "decided_by": _text(data.get("decided_by")),
        "policy_scope": _text(data.get("policy_scope")),
        "principal_id": _text(data.get("principal_id")),
        "actor_id": _text(data.get("actor_id")),
        "trace_id": _text(data.get("trace_id")),
        "span_id": _text(data.get("span_id")),
        "at": _text(data.get("created_at")) or row.timestamp,
    }


def authorization_records(
    rows: Iterable[Any],
    realizes: Sequence[str],
    span_id: str | None = None,
    *,
    limit: int = MAX_RECORDS,
) -> list[dict[str, Any]]:
    """IAM's records among ``rows`` (stored ``ActionPerformed`` / ``ActionDenied`` of one
    trace), the most likely to have authorized the event first: an action its type
    ``realizes`` (``MATCH_ACTION``), then one in its span (``MATCH_SPAN``), then the rest of
    the call (``MATCH_TRACE``); within each, the same span first, then the newest."""
    wanted = set(realizes)
    span = (span_id or "").strip() or None
    ranked: list[tuple[tuple[int, int, str], dict[str, Any]]] = []
    for row in rows:
        record = _record(row)
        if record is None:
            continue
        same_span = span is not None and record["span_id"] == span
        if record["action"] in wanted:
            record["match"] = MATCH_ACTION
        elif same_span:
            record["match"] = MATCH_SPAN
        else:
            record["match"] = MATCH_TRACE
        rank = (0 if record["match"] == MATCH_ACTION else 1, 0 if same_span else 1, record["at"])
        ranked.append((rank, record))
    # Best first: the lowest ranks, then the newest time.
    ranked.sort(key=lambda item: item[0][2], reverse=True)
    ranked.sort(key=lambda item: item[0][:2])
    return [record for _, record in ranked[:limit]]


__all__ = [
    "ACTION_DENIED",
    "ACTION_PERFORMED",
    "AUTHORIZATION_TYPES",
    "AUTHORIZATION_WINDOW",
    "InvalidFrameError",
    "MATCH_ACTION",
    "MATCH_SPAN",
    "MATCH_TRACE",
    "MAX_RECORDS",
    "MAX_TRACE_RECORDS",
    "actions_of",
    "authorization_filter",
    "authorization_records",
    "authorization_window",
    "emits",
    "platform_catalogs",
    "realizing_actions",
]

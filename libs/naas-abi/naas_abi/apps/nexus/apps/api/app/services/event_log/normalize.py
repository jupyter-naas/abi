"""One stored event as every activity read model sees it (#2136).

The EventService log is the journal of record; Activity (the administrator's raw
inspector) and Analytics (scoped, durable projections) both read it. This module is the
contract they share for one stored record (``StoredEvent``: id, type IRI, seq, timestamp,
JSON payload), built on the Activity helpers (``summary``) so both name an event's type,
service and workspace the same way:

- **key**: the record's own id (the instance IRI the log stores, unique), so a replayed
  record is recognized and counted once;
- **time**: the log's publication time (``StoredEvent.timestamp``), never a value the
  payload carries: one clock for every type. The tracker's browser time stays in its own
  rollups (pages, sessions);
- **type**, **kind** and **label**: the type IRI; for the tracker's envelope
  (``AnalyticsEventRecorded``) its ``event_name`` as the UI subtype, and for IAM's
  records (``ActionPerformed``/``ActionDenied``) the action they decided; a readable
  label of the type (or subtype);
- **service**: ``summary.service_of``, with the native Nexus namespace as ``nexus``;
- **category**: ``interaction`` (the tracker's UI facts), ``access`` (IAM's decisions),
  ``system`` (the kernel's technical effects: graphs, documents, keys, caches, module
  registrations) or ``activity`` (every other type, a module's unknown one included);
- **outcome**: ``denied`` (an IAM refusal, or a ``denied``/``not_found`` outcome),
  ``failure`` (a ``failed`` outcome, a ``...Error`` type) or ``success``;
- **user**: the person the event is attributed to (``attribute``), or None;
- **scope**: the workspace (``summary.event_workspace``) and organization it happened in,
  as recorded then (a workspace moved later keeps its history);
- **page**: the tracker's page path, its only display metadata. Nothing else of the
  payload leaves the log: no free text, credential, trace or another person's id.

Attribution is the type's, never "any field named user_id":

- the tracker's envelope (``telemetry``): its ``user_id``, which the ingest stamps from
  the caller's session (``POST /api/analytics/events``, appended as ``api``);
- a sign-in, sign-out or Nexus session (``identity``): its ``user_id``, when a
  first-party account (``api``, ``engine``) or that person appended it;
- any other type (``actor``): the person the call was made for, when the log stamped one
  (``actor_id`` equal to ``actor_user_id``: ``EventService`` stamps both from the call's
  user). A service account's own work, a call with no user, or an event whose only person
  is its subject (an administrator's change of another account: ``target_user_id``)
  is attributed to no one, so it never counts as that subject's activity.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from naas_abi.apps.nexus.apps.api.app.services.event_log.summary import (
    ABI_NAMESPACE,
    event_workspace,
    is_error_type,
    label_of,
    service_of,
)

NEXUS_NAMESPACE = "http://ontology.naas.ai/nexus/"
TRACKER_TYPE = f"{ABI_NAMESPACE}nexus/analytics/AnalyticsEventRecorded"
ACTION_PERFORMED = f"{ABI_NAMESPACE}ActionPerformed"
ACTION_DENIED = f"{ABI_NAMESPACE}ActionDenied"
ACCESS_TYPES = (ACTION_PERFORMED, ACTION_DENIED)
SIGN_IN = f"{ABI_NAMESPACE}identity/SignIn"
SIGN_OUT = f"{ABI_NAMESPACE}identity/SignOut"
OPEN_SESSION = f"{NEXUS_NAMESPACE}OpenSession"
IDENTITY_TYPES = (SIGN_IN, SIGN_OUT, OPEN_SESSION)
FIRST_PARTY_ACCOUNTS = ("api", "engine")

# The kernel services whose events are the technical effects of other work.
SYSTEM_SERVICES = frozenset(
    {
        "bus",
        "cache",
        "discovery",
        "document",
        "keyvalue",
        "secret",
        "triple_store",
        "triple_store_snapshot",
        "vector_store",
    }
)

Category = Literal["interaction", "activity", "access", "system"]
Outcome = Literal["success", "denied", "failure"]
Attribution = Literal["telemetry", "identity", "actor", "none"]
CATEGORIES: tuple[Category, ...] = ("interaction", "activity", "access", "system")
OUTCOMES: tuple[Outcome, ...] = ("success", "denied", "failure")
# What a person's activity shows unless asked: their own actions, without IAM's decision
# records or the kernel's technical effects (both still one filter away).
DEFAULT_CATEGORIES: tuple[Category, ...] = ("interaction", "activity")

_DENIED = frozenset({"denied", "not_found", "refused", "forbidden"})
_FAILED = frozenset({"failed", "failure", "error"})
_CONTROL = re.compile(r"[\x00-\x1f\x7f\ud800-\udfff]")
_WORDS = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|[_\-\s]+")
# Column widths of the projection (``analytics_activity_events``).
KEY_SIZE = 255
TYPE_SIZE = 255
KIND_SIZE = 128
LABEL_SIZE = 160
SERVICE_SIZE = 64
ID_SIZE = 128
PATH_SIZE = 512


@dataclass(frozen=True)
class NormalizedEvent:
    key: str
    seq: int
    event_type: str
    kind: str
    label: str
    service: str
    category: Category
    outcome: Outcome
    timestamp: datetime  # naive UTC
    user_id: str | None
    attribution: Attribution
    workspace_id: str | None
    organization_id: str | None
    page_path: str | None

    @property
    def type_key(self) -> str:
        """The filter value of the event's type: its IRI, ``IRI|kind`` for a subtype."""
        return type_key(self.event_type, self.kind)


def type_key(event_type: str, kind: str | None) -> str:
    return f"{event_type}|{kind}" if kind else event_type


def split_type_key(value: str) -> tuple[str, str]:
    """``(IRI, kind)`` of a filter value (``kind`` empty for a whole type)."""
    event_type, _, kind = value.partition("|")
    return event_type, kind


def _text(value: Any, size: int) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = _CONTROL.sub("", value).strip()
    return cleaned[:size] or None


def humanize(name: str) -> str:
    """``CreateWorkspace`` → ``Create workspace``; ``page_viewed`` → ``Page viewed``."""
    words = [w for w in _WORDS.split(name.strip()) if w]
    if not words:
        return name
    first, *rest = words
    return " ".join([first[:1].upper() + first[1:], *(w.lower() for w in rest)])


def payload_of(raw: bytes | str | Mapping[str, Any] | None) -> dict[str, Any]:
    if isinstance(raw, Mapping):
        return dict(raw)
    if raw is None:
        return {}
    try:
        decoded = json.loads(raw)
    except (TypeError, ValueError, RecursionError):
        return {}
    return decoded if isinstance(decoded, dict) else {}


def parse_time(value: Any) -> datetime | None:
    """An ISO 8601 time as naive UTC (a naive one is UTC); None if unreadable."""
    if not isinstance(value, str) or not value:
        return None
    try:
        moment = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except (ValueError, OverflowError):
        return None
    if moment.tzinfo is None:
        return moment
    try:
        return moment.astimezone(UTC).replace(tzinfo=None)
    except (ValueError, OverflowError, OSError):
        return None


def analytics_service_of(event_type: str) -> str:
    if event_type.startswith(NEXUS_NAMESPACE):
        return "nexus"
    return service_of(event_type)


def category_of(event_type: str) -> Category:
    if event_type == TRACKER_TYPE:
        return "interaction"
    if event_type in ACCESS_TYPES:
        return "access"
    if analytics_service_of(event_type) in SYSTEM_SERVICES:
        return "system"
    return "activity"


def outcome_of(event_type: str, payload: Mapping[str, Any]) -> Outcome:
    if event_type == ACTION_DENIED:
        return "denied"
    outcome = payload.get("outcome")
    if isinstance(outcome, str):
        value = outcome.strip().lower()
        if value in _DENIED:
            return "denied"
        if value in _FAILED:
            return "failure"
    if is_error_type(event_type):
        return "failure"
    return "success"


def _action(payload: Mapping[str, Any]) -> str | None:
    """IAM's record names its action ``service:Name`` (``nexus:CreateConversation``)."""
    return _text(payload.get("action_name"), KIND_SIZE)


def kind_of(event_type: str, payload: Mapping[str, Any]) -> str:
    if event_type == TRACKER_TYPE:
        return _text(payload.get("event_name"), KIND_SIZE) or ""
    if event_type in ACCESS_TYPES:
        return _action(payload) or ""
    return ""


# Types whose own name reads badly as a fact: a sign-in is the identity check, the
# session the Nexus session it opened.
LABELS = {
    SIGN_IN: "Sign-in",
    SIGN_OUT: "Signed out",
    OPEN_SESSION: "Session opened",
}


def label_for(event_type: str, kind: str) -> str:
    """A readable name: the subtype's for the tracker (``Page viewed``) and for IAM's
    records (``Create conversation``), else the type's own (``Create workspace``)."""
    if event_type in LABELS:
        return LABELS[event_type]
    if kind and event_type == TRACKER_TYPE:
        return humanize(kind)[:LABEL_SIZE]
    if kind and event_type in ACCESS_TYPES:
        return humanize(kind.rpartition(":")[2])[:LABEL_SIZE]
    return humanize(label_of(event_type))[:LABEL_SIZE]


def attribute(event_type: str, payload: Mapping[str, Any]) -> tuple[str | None, Attribution]:
    """The person ``payload`` (a stored event of ``event_type``) is attributed to."""
    actor = _text(payload.get("actor_id"), ID_SIZE)
    actor_user = _text(payload.get("actor_user_id"), ID_SIZE)
    if event_type == TRACKER_TYPE:
        user = _text(payload.get("user_id"), ID_SIZE)
        return (user, "telemetry") if user else (None, "none")
    if event_type in IDENTITY_TYPES:
        user = _text(payload.get("user_id"), ID_SIZE)
        if user and (actor is None or actor in FIRST_PARTY_ACCOUNTS or actor == user):
            return user, "identity"
        return None, "none"
    if actor and actor_user and actor == actor_user and actor not in FIRST_PARTY_ACCOUNTS:
        return actor, "actor"
    return None, "none"


_ORG_STEP = re.compile(r"(?:^|/|:)nexus:organization/([^/]+)")
_WORKSPACE_STEP = re.compile(r"(?:^|/)nexus:workspace/([^/]+)")


def _resource_scope(event_type: str, payload: Mapping[str, Any]) -> tuple[str | None, str | None]:
    """IAM's records name the resource they decided on (``abi:nexus:organization/<org>/
    nexus:workspace/<ws>/...``): its workspace and organization, for those records only
    (IAM writes the name; no caller chooses it)."""
    if event_type not in ACCESS_TYPES:
        return None, None
    name = _text(payload.get("resource_name"), 2048) or ""
    workspace = _WORKSPACE_STEP.search(name)
    organization = _ORG_STEP.search(name)
    return (
        workspace.group(1)[:ID_SIZE] if workspace else None,
        organization.group(1)[:ID_SIZE] if organization else None,
    )


def _organization(payload: Mapping[str, Any]) -> str | None:
    from naas_abi.apps.nexus.apps.api.app.services.iam.names import org_of

    for key in ("target_organization_id", "organization_id"):
        value = _text(payload.get(key), ID_SIZE)
        if value:
            return value
    container = _text(payload.get("actor_container"), 1024)
    if container:
        try:
            return org_of(container)
        except Exception:  # noqa: BLE001 - an unreadable container names no organization
            return None
    return None


# What the ingest stamps on the tracker's envelope. The tracker may send any other
# property (``extra="allow"``): none of them is read, so a browser cannot name a
# workspace, an organization or an actor the ingest did not check.
TRACKER_FIELDS = ("event_name", "user_id", "workspace_id", "organization_id", "page_path")


def tracker_fields(data: Mapping[str, Any]) -> dict[str, Any]:
    """The envelope's stamped columns; on records whose columns are empty (before
    #1533), the same keys of the payload it holds verbatim."""
    inner = payload_of(data.get("payload_json"))
    found: dict[str, Any] = {}
    for name in TRACKER_FIELDS:
        value = data.get(name)
        if value in (None, ""):
            value = inner.get(name)
        if value not in (None, ""):
            found[name] = value
    return found


def normalize(record: Any, payload: Mapping[str, Any] | None = None) -> NormalizedEvent | None:
    """``record`` (a ``StoredEvent``: ``id``, ``event_type``, ``seq``, ``timestamp``,
    ``payload``) as the read models take it; None for one without an id, a type or a
    readable time."""
    key = _text(getattr(record, "id", None), KEY_SIZE)
    event_type = _text(getattr(record, "event_type", None), TYPE_SIZE)
    timestamp = parse_time(getattr(record, "timestamp", None))
    if not key or not event_type or timestamp is None:
        return None
    data = payload if payload is not None else payload_of(getattr(record, "payload", None))
    if event_type == TRACKER_TYPE:
        data = tracker_fields(data)
    kind = kind_of(event_type, data)
    user, how = attribute(event_type, data)
    seq = getattr(record, "seq", 0)
    resource_workspace, resource_organization = _resource_scope(event_type, data)
    return NormalizedEvent(
        key=key,
        seq=seq if isinstance(seq, int) else 0,
        event_type=event_type,
        kind=kind,
        label=label_for(event_type, kind),
        service=analytics_service_of(event_type)[:SERVICE_SIZE],
        category=category_of(event_type),
        outcome=outcome_of(event_type, data),
        timestamp=timestamp,
        user_id=user,
        attribution=how,
        workspace_id=_text(event_workspace(data), ID_SIZE) or resource_workspace,
        organization_id=_organization(data) or resource_organization,
        page_path=(_text(data.get("page_path"), PATH_SIZE) if event_type == TRACKER_TYPE else None),
    )


__all__ = [
    "ACCESS_TYPES",
    "CATEGORIES",
    "DEFAULT_CATEGORIES",
    "OUTCOMES",
    "TRACKER_TYPE",
    "NormalizedEvent",
    "analytics_service_of",
    "attribute",
    "category_of",
    "humanize",
    "label_for",
    "normalize",
    "outcome_of",
    "split_type_key",
    "type_key",
]

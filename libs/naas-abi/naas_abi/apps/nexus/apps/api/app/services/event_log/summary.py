"""The event log over a frame of time, as the Activity page's Overview and Types read it.

Pure functions over the stored records (``StoredEvent``: type IRI, ISO timestamp and the JSON
payload), so a frame is summed without rebuilding an event instance per record:

- ``frame_of``: the frame a request names (its start and end, at most ``MAX_FRAME``);
- ``summarize``: its figures (events, actors, errors), the events per service along a
  timeline, the most active actors and the types seen;
- ``type_rows``: every event type, registered or stored, with its service, count and last one.

An event's **service** is the first segment of its type IRI under the ABI namespace
(``.../abi/bus/BusError`` is ``bus``), except IAM's action records (``abi:ActionPerformed``,
``abi:ActionDenied``, #1865), which are ``iam``'s; a type with none is ``platform``. An **error** is a type
whose name ends in ``Error``. Its **actor** is the IAM principal id of whom it happened for,
as the activity log names its actors (``actor_id``, #1864: the user, else the service
account); on events recorded before, ``actor_user_id``, else ``user_id``. Its **workspace** is the one it is about (``target_workspace_id``), else
its container's (``actor_container``), else the id events recorded before container paths
(``actor_workspace_id``, then ``workspace_id``).

The summary also lists the frame's actors and workspaces (``facets``): the choices the
Events tab's filters offer, read from the frame rather than from the page of events shown.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

ABI_NAMESPACE = "http://ontology.naas.ai/abi/"
PLATFORM_SERVICE = "platform"
# Types without a service segment that still belong to a service: IAM's action records (#1865).
SERVICE_OF_TYPE: dict[str, str] = {
    f"{ABI_NAMESPACE}ActionPerformed": "iam",
    f"{ABI_NAMESPACE}ActionDenied": "iam",
}
# The widest frame the page offers (48 h), with room for a custom one.
MAX_FRAME = timedelta(days=7)
DEFAULT_FRAME = timedelta(hours=24)
# At most this many events are summed per frame; past it the summary says it is partial.
MAX_SUMMARY_EVENTS = 50_000
# The timeline has at most this many buckets: their width is the smallest step that fits.
MAX_BUCKETS = 48
BUCKET_STEPS = (60, 300, 600, 900, 1800, 3600, 7200, 10800, 21600)
TOP_ACTORS = 8
# The facets list at most this many actors and workspaces, the most active first.
MAX_FACET_CHOICES = 200
# The actor's keys, the first present wins: ``actor_id`` (#1864), then the older forms.
ACTOR_KEYS = ("actor_id", "actor_user_id", "user_id")
WORKSPACE_KEYS = ("target_workspace_id", "actor_container", "actor_workspace_id", "workspace_id")


class InvalidFrameError(ValueError):
    """The frame's bounds cannot be read, or end before they start."""


@dataclass(frozen=True)
class Frame:
    since: datetime
    until: datetime

    @property
    def since_iso(self) -> str:
        return self.since.isoformat()

    @property
    def until_iso(self) -> str:
        return self.until.isoformat()


def _parse(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise InvalidFrameError(f"Not an ISO 8601 time: {value!r}") from exc
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def frame_of(since: str | None, until: str | None, now: datetime | None = None) -> Frame:
    """The frame ``since``..``until`` (UTC). Without ``until`` it ends now; without ``since`` it
    starts ``DEFAULT_FRAME`` before its end. A frame wider than ``MAX_FRAME`` is cut to its
    last ``MAX_FRAME``."""
    end = _parse(until) if until else (now or datetime.now(UTC)).astimezone(UTC)
    start = _parse(since) if since else end - DEFAULT_FRAME
    if start >= end:
        raise InvalidFrameError("The frame must start before it ends")
    if end - start > MAX_FRAME:
        start = end - MAX_FRAME
    return Frame(since=start, until=end)


def bucket_seconds(frame: Frame) -> int:
    """The timeline's bucket width: the smallest step that keeps it within ``MAX_BUCKETS``."""
    span = (frame.until - frame.since).total_seconds()
    for step in BUCKET_STEPS:
        if span / step <= MAX_BUCKETS:
            return step
    return BUCKET_STEPS[-1]


def service_of(event_type: str) -> str:
    """``bus`` for ``http://ontology.naas.ai/abi/bus/BusError``; ``iam`` for IAM's action
    records (``SERVICE_OF_TYPE``); ``platform`` without a segment."""
    if event_type in SERVICE_OF_TYPE:
        return SERVICE_OF_TYPE[event_type]
    if event_type.startswith(ABI_NAMESPACE):
        segments = event_type[len(ABI_NAMESPACE) :].split("/")
        if len(segments) > 1 and segments[0]:
            return segments[0]
    return PLATFORM_SERVICE


def label_of(event_type: str) -> str:
    """The type's own name: the last segment of its IRI."""
    return event_type.rstrip("/").rsplit("/", 1)[-1].rsplit("#", 1)[-1]


def is_error_type(event_type: str) -> bool:
    return label_of(event_type).endswith("Error")


def actor_of(payload: Mapping[str, Any]) -> str | None:
    for key in ACTOR_KEYS:
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _text(value: Any) -> str | None:
    return (value.strip() or None) if isinstance(value, str) else None


def event_workspace(payload: Mapping[str, Any]) -> str | None:
    """The workspace an event is about or happened in (the order of ``WORKSPACE_KEYS``)."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.names import workspace_of

    target, container_key, actor_workspace, legacy = WORKSPACE_KEYS
    container = _text(payload.get(container_key))
    return (
        _text(payload.get(target))
        or (workspace_of(container) if container else None)
        or _text(payload.get(actor_workspace))
        or _text(payload.get(legacy))
    )


def _choices(counts: Counter[str], key: str) -> list[dict[str, Any]]:
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:MAX_FACET_CHOICES]
    return [{key: value, "count": count} for value, count in ranked]


def _payload(raw: bytes | str | Mapping[str, Any] | None) -> Mapping[str, Any]:
    if isinstance(raw, Mapping):
        return raw
    if raw is None:
        return {}
    try:
        decoded = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return decoded if isinstance(decoded, dict) else {}


def _floor(at: datetime, since: datetime, step: int) -> datetime:
    return since + timedelta(seconds=((at - since).total_seconds() // step) * step)


def summarize(
    rows: Iterable[Any],
    frame: Frame,
    *,
    limit: int = MAX_SUMMARY_EVENTS,
) -> dict[str, Any]:
    """The frame's figures from its stored records (``event_type``, ``timestamp``, ``payload``),
    at most ``limit`` of them (``truncated`` says so)."""
    step = bucket_seconds(frame)
    per_bucket: dict[datetime, Counter[str]] = {}
    services: Counter[str] = Counter()
    types: Counter[str] = Counter()
    type_last: dict[str, str] = {}
    actors: Counter[str] = Counter()
    actor_last: dict[str, str] = {}
    workspaces: Counter[str] = Counter()
    total = errors = 0
    truncated = False
    for row in rows:
        if total >= limit:
            truncated = True
            break
        try:
            at = _parse(row.timestamp)
        except InvalidFrameError:
            continue
        if at < frame.since or at > frame.until:
            continue
        total += 1
        event_type = row.event_type
        service = service_of(event_type)
        services[service] += 1
        types[event_type] += 1
        if row.timestamp > type_last.get(event_type, ""):
            type_last[event_type] = row.timestamp
        if is_error_type(event_type):
            errors += 1
        per_bucket.setdefault(_floor(at, frame.since, step), Counter())[service] += 1
        payload = _payload(row.payload)
        workspace = event_workspace(payload)
        if workspace:
            workspaces[workspace] += 1
        actor = actor_of(payload)
        if actor:
            actors[actor] += 1
            if row.timestamp > actor_last.get(actor, ""):
                actor_last[actor] = row.timestamp

    timeline = []
    at = frame.since
    while at < frame.until:
        timeline.append({"at": at.isoformat(), "counts": dict(per_bucket.get(at, Counter()))})
        at += timedelta(seconds=step)

    return {
        "since": frame.since_iso,
        "until": frame.until_iso,
        "bucket_seconds": step,
        "total": total,
        "actors": len(actors),
        "errors": errors,
        "truncated": truncated,
        "services": [
            {"service": name, "count": count}
            for name, count in sorted(services.items(), key=lambda item: (-item[1], item[0]))
        ],
        "timeline": timeline,
        "top_actors": [
            {"actor": actor, "count": count, "last_at": actor_last[actor]}
            for actor, count in sorted(actors.items(), key=lambda item: (-item[1], item[0]))[
                :TOP_ACTORS
            ]
        ],
        "types": [
            {
                "event_type": event_type,
                "label": label_of(event_type),
                "service": service_of(event_type),
                "count": count,
                "last_at": type_last[event_type],
            }
            for event_type, count in sorted(types.items(), key=lambda item: (-item[1], item[0]))
        ],
        "facets": {
            "actors": _choices(actors, "actor"),
            "workspaces": _choices(workspaces, "workspace"),
        },
    }


def type_rows(
    registered: Mapping[str, str],
    stored: Iterable[Any],
) -> list[dict[str, Any]]:
    """Every event type: the registered ones (IRI → label), with none stored yet, and the stored
    ones (``event_type``, ``count``, ``last_timestamp``), registered or not. Sorted by label."""
    counts = {s.event_type: s for s in stored}
    rows = []
    for event_type in sorted(set(registered) | set(counts)):
        summary = counts.get(event_type)
        rows.append(
            {
                "uri": event_type,
                "label": registered.get(event_type) or label_of(event_type),
                "service": service_of(event_type),
                "count": summary.count if summary else 0,
                "last_at": (summary.last_timestamp or None) if summary else None,
                "registered": event_type in registered,
            }
        )
    rows.sort(key=lambda row: (row["label"].lower(), row["uri"]))
    return rows


__all__ = [
    "Frame",
    "InvalidFrameError",
    "MAX_SUMMARY_EVENTS",
    "actor_of",
    "bucket_seconds",
    "event_workspace",
    "frame_of",
    "is_error_type",
    "label_of",
    "service_of",
    "summarize",
    "type_rows",
]

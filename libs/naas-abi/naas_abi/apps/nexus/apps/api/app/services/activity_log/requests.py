"""The request log over a frame of time, as the Requests page reads it (#1873).

The activity log keeps each actor's ``http.request`` events apart (``ActivityLogService``:
one log per actor, paged by ``seq``). The Requests page reads them across actors, in one
stream ordered by time (``query_across``, #1916: a range of the log's time index, never a
read of each actor's log):

- ``read_requests``: a frame's requests, from every actor or one;
- ``summarize_requests``: its figures (requests, errors, error rate, p95, actors), the
  requests per status class along a timeline, and the actors, most requests first;
- ``recent_requests``: the newest requests of every actor, merged, a page at a time, narrowed
  to an actor or a search; the cursor is the last row's (time, actor, seq);
- ``request_view``: one request as the page shows it, its recorded credentials left out
  (``redact_recorded``).

An **error** is a response of 500 or more; a **client error** one from 400 to 499. ``trace_id``
is read from the request's attributes (``HttpActivityLogMiddleware``, #1864): the key its
spans and its ``LogProcess`` events share; requests recorded before carry none.
"""

from __future__ import annotations

import base64
import json
import math
import time
from collections import Counter
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.activity_log.actors import actor_kind
from naas_abi.apps.nexus.apps.api.app.services.activity_log.HttpActivityLogMiddleware import (
    redact_recorded,
)
from naas_abi.apps.nexus.apps.api.app.services.event_log.summary import (
    Frame,
    bucket_seconds,
)
from naas_abi_core.services.activity_log.ActivityLogPort import ActivityLogQuery

REQUEST_TYPE = "http.request"
# At most this many requests are summed per frame; past it the summary says it is partial.
MAX_SUMMARY_REQUESTS = 100_000
# The actors a summary lists, most requests first.
MAX_ACTORS = 200
# A search reads at most this many requests of the frame, newest first.
SEARCH_SCAN = 20_000
# A read of the log gives up after this many seconds: a shorter frame reads less.
READ_SECONDS = 30.0
STATUS_CLASSES = ("2xx", "3xx", "4xx", "5xx", "other")

Cursor = tuple[str, str, int]


class InvalidCursorError(ValueError):
    """A page cursor that does not read back."""


def _utc_iso(at: datetime) -> str:
    return (at if at.tzinfo else at.replace(tzinfo=UTC)).astimezone(UTC).isoformat()


def _status(attributes: dict[str, Any]) -> int | None:
    try:
        return int(attributes.get("status_code"))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _duration(attributes: dict[str, Any]) -> float | None:
    value = attributes.get("duration_ms")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if math.isfinite(value) else None


def status_class(status: int | None) -> str:
    if status is None or not 200 <= status < 600:
        return "other"
    return f"{status // 100}xx"


def is_error(status: int | None) -> bool:
    return status is not None and status >= 500


def request_view(event: Any) -> dict[str, Any]:
    """One request: who, when, method, path, status, duration, its ids and its attributes."""
    attributes = redact_recorded(dict(event.attributes or {}))
    method = attributes.get("method")
    trace = attributes.get("trace_id")
    return {
        "id": f"{event.actor_id}/{event.seq}",
        "actor": event.actor_id,
        "actor_kind": actor_kind(event.actor_id),
        "seq": event.seq,
        "at": _utc_iso(event.timestamp),
        "method": method.upper() if isinstance(method, str) else None,
        "path": attributes.get("path"),
        "status": _status(attributes),
        "duration_ms": _duration(attributes),
        "correlation_id": event.correlation_id,
        "trace_id": trace if isinstance(trace, str) and trace else None,
        "attributes": attributes,
    }


def _query(frame: Frame, **extra: Any) -> ActivityLogQuery:
    return ActivityLogQuery(event_type=REQUEST_TYPE, since=frame.since, until=frame.until, **extra)


def _in_time(events: Iterable[Any]) -> Iterator[Any]:
    """``events``, until ``READ_SECONDS`` have passed: then ``TimeoutError``."""
    deadline = time.monotonic() + READ_SECONDS
    for event in events:
        if time.monotonic() > deadline:
            raise TimeoutError(f"The request log was not read in {READ_SECONDS:g} s")
        yield event


def read_requests(
    log: Any, frame: Frame, *, actor: str | None = None, limit: int | None = None
) -> Iterator[Any]:
    """The frame's requests of every actor (or one) in one stream, oldest first, at most
    ``limit``: one read of the log's time index (``query_across``), not one per actor."""
    query = _query(frame, limit=limit)
    with log.query_across(query, actors=[actor] if actor else None) as events:
        yield from _in_time(events)


def requests_since(log: Any, since: datetime, limit: int) -> list[dict[str, Any]]:
    """The requests of every actor at or after ``since``, oldest first, at most ``limit``, as
    the page shows them (the live tail's read)."""
    query = ActivityLogQuery(event_type=REQUEST_TYPE, since=since, limit=limit)
    with log.query_across(query) as events:
        return [request_view(event) for event in events]


def _p95(durations: list[float]) -> float | None:
    """The nearest-rank 95th percentile."""
    if not durations:
        return None
    ordered = sorted(durations)
    return ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)]


def _floor(at: datetime, since: datetime, step: int) -> datetime:
    return since + timedelta(seconds=((at - since).total_seconds() // step) * step)


def summarize_requests(
    events: Iterable[Any], frame: Frame, *, limit: int = MAX_SUMMARY_REQUESTS
) -> dict[str, Any]:
    """The frame's figures from its requests, at most ``limit`` (``truncated`` says so)."""
    step = bucket_seconds(frame)
    per_bucket: dict[datetime, Counter[str]] = {}
    classes: Counter[str] = Counter()
    durations: list[float] = []
    actors: dict[str, dict[str, Any]] = {}
    actor_durations: dict[str, list[float]] = {}
    total = errors = client_errors = 0
    truncated = False
    for event in events:
        at = event.timestamp if event.timestamp.tzinfo else event.timestamp.replace(tzinfo=UTC)
        if at < frame.since or at > frame.until:
            continue
        if total >= limit:
            truncated = True
            break
        total += 1
        attributes = event.attributes or {}
        status = _status(attributes)
        kind = status_class(status)
        classes[kind] += 1
        per_bucket.setdefault(_floor(at, frame.since, step), Counter())[kind] += 1
        failed = is_error(status)
        errors += failed
        client_errors += kind == "4xx"
        duration = _duration(attributes)
        row = actors.setdefault(
            event.actor_id,
            {
                "actor": event.actor_id,
                "kind": actor_kind(event.actor_id),
                "count": 0,
                "errors": 0,
                "last_at": "",
            },
        )
        row["count"] += 1
        row["errors"] += failed
        row["last_at"] = max(row["last_at"], _utc_iso(at))
        if duration is not None:
            durations.append(duration)
            actor_durations.setdefault(event.actor_id, []).append(duration)

    timeline = []
    at = frame.since
    while at < frame.until:
        timeline.append({"at": at.isoformat(), "counts": dict(per_bucket.get(at, Counter()))})
        at += timedelta(seconds=step)

    ranked = sorted(actors.values(), key=lambda row: (-row["count"], row["actor"]))[:MAX_ACTORS]
    for row in ranked:
        row["p95_ms"] = _p95(actor_durations.get(row["actor"], []))
    return {
        "since": frame.since_iso,
        "until": frame.until_iso,
        "bucket_seconds": step,
        "total": total,
        "errors": errors,
        "client_errors": client_errors,
        "error_rate": errors / total if total else 0.0,
        "p95_ms": _p95(durations),
        "actors": len(actors),
        "truncated": truncated,
        "classes": [
            {"status_class": name, "count": classes[name]}
            for name in STATUS_CLASSES
            if classes[name]
        ],
        "timeline": timeline,
        "top_actors": ranked,
    }


def _key(view: dict[str, Any]) -> Cursor:
    return (view["at"], view["actor"], view["seq"] if view["seq"] is not None else -1)


def cursor_of(view: dict[str, Any]) -> str:
    raw = json.dumps(list(_key(view)), separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def parse_cursor(value: str) -> Cursor:
    try:
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        at, actor, seq = json.loads(raw)
        datetime.fromisoformat(at)
    except (ValueError, TypeError) as exc:
        raise InvalidCursorError("This page cursor cannot be read") from exc
    if not isinstance(actor, str) or not isinstance(seq, int):
        raise InvalidCursorError("This page cursor cannot be read")
    return (at, actor, seq)


def matches(view: dict[str, Any], q: str) -> bool:
    """A search over what a row shows: method, path, status, actor and the request's ids."""
    needle = q.strip().lower()
    if not needle:
        return True
    fields = (
        view["method"],
        view["path"],
        view["status"],
        view["actor"],
        view["correlation_id"],
        view["trace_id"],
    )
    return any(needle in str(field).lower() for field in fields if field is not None)


def recent_requests(
    log: Any,
    *,
    frame: Frame,
    limit: int,
    before: Cursor | None = None,
    actor: str | None = None,
    q: str = "",
) -> tuple[list[dict[str, Any]], str | None]:
    """The newest requests of the frame across actors (or of one), below ``before``, and the
    cursor of the next page (None when this one is the last).

    One stream of the log, newest first (``query_across``), read until the page is full and
    one older request is seen. A search reads at most ``SEARCH_SCAN`` requests: past them,
    the cursor resumes below the last one read."""
    q = q.strip()
    until = frame.until
    if before is not None:
        until = min(until, datetime.fromisoformat(before[0]))
    if until < frame.since:
        return [], None
    query = _query(Frame(since=frame.since, until=until), newest_first=True)
    rows: list[dict[str, Any]] = []
    last_read: dict[str, Any] | None = None
    more = False
    with log.query_across(query, actors=[actor] if actor else None) as events:
        for read, event in enumerate(_in_time(events)):
            if len(rows) == limit or (q and read >= SEARCH_SCAN):
                more = True
                break
            view = request_view(event)
            last_read = view
            # The cursor's instant is read again: the rows at or above the cursor are left.
            if before is not None and _key(view) >= before:
                continue
            if q and not matches(view, q):
                continue
            rows.append(view)
    if not more:
        return rows, None
    resume = rows[-1] if len(rows) == limit else last_read
    return rows, (cursor_of(resume) if resume is not None else None)


__all__ = [
    "InvalidCursorError",
    "MAX_SUMMARY_REQUESTS",
    "REQUEST_TYPE",
    "cursor_of",
    "is_error",
    "matches",
    "parse_cursor",
    "read_requests",
    "recent_requests",
    "request_view",
    "requests_since",
    "status_class",
    "summarize_requests",
]

"""The request log over a frame of time, as the Requests page reads it (#1873).

The activity log keeps each actor's ``http.request`` events apart (``ActivityLogService``:
one log per actor, paged by ``seq``). The Requests page reads them across actors, in one
stream ordered by time (``query_across``, #1916: a range of the log's time index, never a
read of each actor's log):

- ``summarize_requests``: a frame's figures (requests, errors, error rate, p95, actors), the
  requests per status class along a timeline, and the actors, most requests first, computed
  by the log itself (``aggregate``, #2312): no request is read here;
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
from naas_abi_core.utils.aggregation import Grouping, Key, fold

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


def _status(code: Any) -> int | None:
    try:
        return int(code)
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
        "status": _status(attributes.get("status_code")),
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


def requests_since(log: Any, since: datetime, limit: int) -> list[dict[str, Any]]:
    """The requests of every actor at or after ``since``, oldest first, at most ``limit``, as
    the page shows them (the live tail's read)."""
    query = ActivityLogQuery(event_type=REQUEST_TYPE, since=since, limit=limit)
    with log.query_across(query) as events:
        return [request_view(event) for event in events]


def _figures(frame: Frame, step: int) -> tuple[Grouping, ...]:
    """What a summary sums: all the requests, then per step and status, per actor, and per
    actor and status."""
    at, actor = ("timestamp",), Key(("actor_id",))
    status = Key(("attributes", "status_code"))
    duration = ("attributes", "duration_ms")
    return (
        Grouping(quantile_of=duration, quantile=0.95),
        Grouping(by=(Key(at, since=frame.since, step_seconds=step), status)),
        Grouping(by=(actor,), latest=at, quantile_of=duration, quantile=0.95),
        Grouping(by=(actor, status)),
    )


def summarize_requests(
    log: Any, frame: Frame, *, actor: str | None = None, limit: int = MAX_SUMMARY_REQUESTS
) -> dict[str, Any]:
    """The frame's figures, over every actor or one, from its oldest ``limit`` requests
    (``truncated`` says so). The log computes them where it stores the requests
    (``aggregate``): no request is read here. Without a log, an empty frame's."""
    step = bucket_seconds(frame)
    figures = _figures(frame, step)
    if log is None:
        summed = fold((), figures, limit)
    else:
        summed = log.aggregate(figures, _query(frame, limit=limit), [actor] if actor else None)
    everything, per_step, per_actor, actor_statuses = summed.groupings

    per_bucket: dict[datetime, Counter[str]] = {}
    classes: Counter[str] = Counter()
    errors = 0
    for group in per_step:
        at, code = group.keys
        status = _status(code)
        kind = status_class(status)
        classes[kind] += group.count
        per_bucket.setdefault(at, Counter())[kind] += group.count
        errors += group.count if is_error(status) else 0
    timeline = []
    at = frame.since
    while at < frame.until:
        timeline.append({"at": at.isoformat(), "counts": dict(per_bucket.get(at, Counter()))})
        at += timedelta(seconds=step)

    failed: Counter[Any] = Counter()
    for group in actor_statuses:
        name, code = group.keys
        failed[name] += group.count if is_error(_status(code)) else 0
    ranked = sorted(per_actor, key=lambda group: (-group.count, group.keys))[:MAX_ACTORS]
    total = sum(group.count for group in everything)
    return {
        "since": frame.since_iso,
        "until": frame.until_iso,
        "bucket_seconds": step,
        "total": total,
        "errors": errors,
        "client_errors": classes["4xx"],
        "error_rate": errors / total if total else 0.0,
        "p95_ms": everything[0].quantile if everything else None,
        "actors": len(per_actor),
        "truncated": summed.truncated,
        "classes": [
            {"status_class": name, "count": classes[name]}
            for name in STATUS_CLASSES
            if classes[name]
        ],
        "timeline": timeline,
        "top_actors": [
            {
                "actor": group.keys[0],
                "kind": actor_kind(group.keys[0]),
                "count": group.count,
                "errors": failed[group.keys[0]],
                "last_at": _utc_iso(group.latest),
                "p95_ms": group.quantile,
            }
            for group in ranked
        ],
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
    "recent_requests",
    "request_view",
    "requests_since",
    "status_class",
    "summarize_requests",
]

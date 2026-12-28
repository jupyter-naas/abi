from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from naas_abi.apps.nexus.apps.api.app.services.activity_log import requests as requests_module
from naas_abi.apps.nexus.apps.api.app.services.activity_log.requests import (
    InvalidCursorError,
    cursor_of,
    parse_cursor,
    recent_requests,
    request_view,
    requests_since,
    summarize_requests,
)
from naas_abi.apps.nexus.apps.api.app.services.event_log.summary import frame_of
from naas_abi_core.services.activity_log.ActivityLogPort import (
    ActivityEvent,
    ActivityLogQuery,
    across_filters,
    aggregated_events,
    paged_events,
    timeline_key,
)

T0 = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)


def request(actor: str, minutes: float, seq: int, **attributes) -> ActivityEvent:
    attributes.setdefault("method", "GET")
    attributes.setdefault("path", "/api/things")
    attributes.setdefault("status_code", 200)
    attributes.setdefault("duration_ms", 10)
    return ActivityEvent(
        actor_id=actor,
        event_type="http.request",
        timestamp=T0 + timedelta(minutes=minutes),
        correlation_id=f"req-{actor}-{seq}",
        attributes=attributes,
        seq=seq,
    )


class FakeLog:
    """The activity log's read surface (``list_actors``, ``query``, ``query_stream``,
    ``query_across``, ``aggregate``) over a list; ``query_across`` reads every actor at once, by time, as the
    document store does."""

    def __init__(self, events: list[ActivityEvent]) -> None:
        self.events = events
        self.queries: list[tuple[str, ActivityLogQuery | None]] = []
        self.across: list[tuple[ActivityLogQuery, list[str] | None]] = []

    def aggregate(self, groupings, query: ActivityLogQuery | None = None, actors=None):
        return aggregated_events(self.query_across, groupings, query, actors)

    @contextmanager
    def query_across(self, query: ActivityLogQuery | None = None, actors=None):
        q = across_filters(query)
        self.across.append((q, None if actors is None else list(actors)))
        rows = [e for e in self.events if actors is None or e.actor_id in actors]
        if q.event_type:
            rows = [e for e in rows if e.event_type == q.event_type]
        if q.since:
            rows = [e for e in rows if e.timestamp >= q.since]
        if q.until:
            rows = [e for e in rows if e.timestamp <= q.until]
        rows.sort(key=timeline_key, reverse=q.newest_first)
        yield iter(rows[: q.limit] if q.limit is not None else rows)

    def list_actors(self) -> list[str]:
        return sorted({e.actor_id for e in self.events})

    def query(self, actor_id: str, query: ActivityLogQuery | None = None) -> list[ActivityEvent]:
        self.queries.append((actor_id, query))
        q = query or ActivityLogQuery()
        rows = [e for e in self.events if e.actor_id == actor_id]
        if q.event_type:
            rows = [e for e in rows if e.event_type == q.event_type]
        if q.since:
            rows = [e for e in rows if e.timestamp >= q.since]
        if q.until:
            rows = [e for e in rows if e.timestamp <= q.until]
        if q.before_seq is not None:
            rows = [e for e in rows if (e.seq or 0) < q.before_seq]
        if q.after_seq is not None:
            rows = [e for e in rows if (e.seq or 0) > q.after_seq]
        rows.sort(key=lambda e: e.seq or 0, reverse=q.newest_first)
        return rows[: q.limit] if q.limit else rows

    @contextmanager
    def query_stream(self, actor_id: str, query: ActivityLogQuery | None = None):
        yield paged_events(self.query, actor_id, query)


FRAME = frame_of((T0 - timedelta(hours=1)).isoformat(), (T0 + timedelta(hours=1)).isoformat())


def test_a_request_reads_as_its_method_path_status_and_duration_its_credentials_left_out():
    event = request(
        "usr_01m7n7jahhzzy69mb88pe3f0vp",
        1,
        7,
        method="post",
        status_code=201,
        duration_ms=42,
        request_body={"password": "hunter2", "name": "x"},
    )
    view = request_view(event)
    assert view["id"] == "usr_01m7n7jahhzzy69mb88pe3f0vp/7"
    assert (view["method"], view["path"], view["status"], view["duration_ms"]) == (
        "POST",
        "/api/things",
        201,
        42,
    )
    assert view["actor_kind"] == "user"
    assert view["correlation_id"] == "req-usr_01m7n7jahhzzy69mb88pe3f0vp-7"
    assert view["trace_id"] is None
    assert view["at"] == (T0 + timedelta(minutes=1)).isoformat()
    assert "hunter2" not in str(view["attributes"])


def test_a_request_names_its_trace_once_it_carries_one():
    assert request_view(request("svc", 1, 1, trace_id="abc123"))["trace_id"] == "abc123"


def test_the_frame_sums_requests_errors_p95_and_actors_with_a_timeline_by_status_class():
    events = [request("alice", 1 + i, i, duration_ms=10 * (i + 1)) for i in range(18)]
    events += [request("bob", 5, 1, status_code=503, duration_ms=900)]
    events += [request("bob", 6, 2, status_code=404, duration_ms=5)]
    events += [request("bob", 200, 3)]  # outside the frame
    summary = summarize_requests(FakeLog(events), FRAME)
    assert summary["total"] == 20
    assert summary["errors"] == 1
    assert summary["client_errors"] == 1
    assert summary["error_rate"] == pytest.approx(0.05)
    assert summary["p95_ms"] == 180
    assert summary["actors"] == 2
    assert {c["status_class"]: c["count"] for c in summary["classes"]} == {
        "2xx": 18,
        "5xx": 1,
        "4xx": 1,
    }
    assert sum(sum(bucket["counts"].values()) for bucket in summary["timeline"]) == 20
    assert [a["actor"] for a in summary["top_actors"]] == ["alice", "bob"]
    bob = summary["top_actors"][1]
    assert (bob["count"], bob["errors"], bob["kind"]) == (2, 1, "service")


def test_a_frame_past_the_limit_says_its_figures_are_partial():
    events = [request("alice", 1, i) for i in range(5)]
    summary = summarize_requests(FakeLog(events), FRAME, limit=3)
    assert summary["truncated"] is True
    assert summary["total"] == 3


def test_an_empty_frame_has_no_error_rate_and_no_p95():
    summary = summarize_requests(None, FRAME)
    assert (summary["total"], summary["error_rate"], summary["p95_ms"]) == (0, 0.0, None)


def test_the_figures_are_asked_of_the_log_over_every_actor_or_one():
    log = FakeLog([request("alice", 1, 1), request("bob", 2, 1), request("bob", 300, 2)])
    assert summarize_requests(log, FRAME)["total"] == 2
    assert summarize_requests(log, FRAME, actor="bob")["total"] == 1
    assert summarize_requests(log, FRAME, actor="carol")["total"] == 0
    # One question over the frame's requests each time, never one per actor (#1916).
    assert log.queries == []
    assert [actors for _, actors in log.across] == [None, ["bob"], ["carol"]]
    assert all(
        (q.event_type, q.since, q.until) == ("http.request", FRAME.since, FRAME.until)
        for q, _ in log.across
    )


def test_a_status_or_a_duration_that_is_not_a_number_is_counted_apart():
    log = FakeLog(
        [
            request("alice", 1, 1, status_code="503", duration_ms=None),
            request("alice", 2, 2, status_code=None, duration_ms="12"),
            request("alice", 3, 3, status_code="broken", duration_ms=True),
            request("alice", 4, 4, status_code=204.0, duration_ms=7.5),
            request("alice", 4, 5, status_code=101),
        ]
    )
    summary = summarize_requests(log, FRAME)
    assert {c["status_class"]: c["count"] for c in summary["classes"]} == {
        "2xx": 1,
        "5xx": 1,
        "other": 3,
    }
    (alice,) = summary["top_actors"]
    assert (alice["errors"], alice["p95_ms"]) == (1, 10)
    assert alice["last_at"] == (T0 + timedelta(minutes=4)).isoformat()


def test_recent_requests_merge_every_actor_newest_first_and_page_on():
    log = FakeLog(
        [request("alice", m, s) for s, m in enumerate([1, 3, 5], start=1)]
        + [request("bob", m, s) for s, m in enumerate([2, 4, 6], start=1)]
    )
    rows, cursor = recent_requests(log, frame=FRAME, limit=4)
    assert [(r["actor"], r["seq"]) for r in rows] == [
        ("bob", 3),
        ("alice", 3),
        ("bob", 2),
        ("alice", 2),
    ]
    assert cursor is not None
    older, last = recent_requests(log, frame=FRAME, limit=4, before=parse_cursor(cursor))
    assert [(r["actor"], r["seq"]) for r in older] == [("bob", 1), ("alice", 1)]
    assert last is None


def test_requests_at_the_same_instant_are_neither_lost_nor_repeated_across_pages():
    log = FakeLog([request("alice", 1, 1), request("bob", 1, 1), request("carol", 1, 1)])
    first, cursor = recent_requests(log, frame=FRAME, limit=2)
    second, _ = recent_requests(log, frame=FRAME, limit=2, before=parse_cursor(cursor))
    assert sorted(r["actor"] for r in first + second) == ["alice", "bob", "carol"]


def test_recent_requests_narrow_to_an_actor_and_a_search():
    log = FakeLog(
        [
            request("alice", 1, 1, path="/api/files"),
            request("alice", 2, 2, path="/api/chat"),
            request("bob", 3, 1, path="/api/files", status_code=500),
        ]
    )
    rows, _ = recent_requests(log, frame=FRAME, limit=10, q="files")
    assert [(r["actor"], r["path"]) for r in rows] == [
        ("bob", "/api/files"),
        ("alice", "/api/files"),
    ]
    rows, _ = recent_requests(log, frame=FRAME, limit=10, q="500")
    assert [r["actor"] for r in rows] == ["bob"]
    rows, _ = recent_requests(log, frame=FRAME, limit=10, actor="alice")
    assert [r["seq"] for r in rows] == [2, 1]


def test_a_cursor_reads_back_and_a_bad_one_is_refused():
    view = request_view(request("a|b", 1, 3))
    assert parse_cursor(cursor_of(view)) == (view["at"], "a|b", 3)
    with pytest.raises(InvalidCursorError):
        parse_cursor("nonsense")


def test_recent_requests_read_one_stream_and_stop_once_the_page_is_full():
    log = FakeLog([request(f"actor{n}", n, 1) for n in range(30)])
    rows, cursor = recent_requests(log, frame=FRAME, limit=5)
    assert [r["actor"] for r in rows] == [f"actor{n}" for n in range(29, 24, -1)]
    assert cursor is not None
    assert log.queries == [] and len(log.across) == 1
    assert log.across[0][0].newest_first


def test_recent_requests_follow_the_time_of_arrival_not_an_actor_s_seq():
    """A slow request is recorded after quicker ones that arrived later: newest first is by
    the time each one arrived, across actors and within one."""
    log = FakeLog([request("alice", 5, 1), request("bob", 3, 1), request("alice", 1, 2)])
    rows, _ = recent_requests(log, frame=FRAME, limit=10)
    assert [(r["actor"], r["seq"]) for r in rows] == [("alice", 1), ("bob", 1), ("alice", 2)]


def test_a_search_reads_a_bounded_number_of_requests_and_resumes_below_the_last_one_read(
    monkeypatch,
):
    monkeypatch.setattr(requests_module, "SEARCH_SCAN", 4)
    events = [request("alice", m, s, path="/api/chat") for s, m in enumerate(range(10, 4, -1))]
    events += [request("alice", 1, 99, path="/api/files")]
    log = FakeLog(events)
    rows, cursor = recent_requests(log, frame=FRAME, limit=10, q="files")
    assert rows == [] and cursor is not None
    # The next page starts below the fourth request read (minute 7), not at the top again.
    assert parse_cursor(cursor)[0] == request_view(request("alice", 7, 3))["at"]
    rows, cursor = recent_requests(
        log, frame=FRAME, limit=10, q="files", before=parse_cursor(cursor)
    )
    assert [r["seq"] for r in rows] == [99] and cursor is None


def test_the_requests_since_a_time_are_read_oldest_first_as_the_page_shows_them():
    log = FakeLog([request("alice", 1, 1), request("bob", 2, 1), request("alice", 3, 2)])
    rows = requests_since(log, T0 + timedelta(minutes=2), 10)
    assert [r["id"] for r in rows] == ["bob/1", "alice/2"]
    assert requests_since(log, T0, 1)[0]["id"] == "alice/1"


def test_a_read_gives_up_once_its_time_has_passed(monkeypatch) -> None:
    log = FakeLog([request("usr_a", m, m) for m in range(1, 4)])
    frame = frame_of("2026-12-08T09:00:00Z", "2026-12-08T11:00:00Z")
    assert len(recent_requests(log, frame=frame, limit=5)[0]) == 3

    monkeypatch.setattr(requests_module, "READ_SECONDS", -1.0)
    with pytest.raises(TimeoutError):
        recent_requests(log, frame=frame, limit=2)

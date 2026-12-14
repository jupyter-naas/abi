from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from naas_abi_core.services.activity_log.ActivityLogPort import (
    ActivityEvent,
    ActivityLogQuery,
    merged_actors,
)
from pydantic import ValidationError


def test_activity_event_minimal_construction():
    event = ActivityEvent(actor_id="user:abc", event_type="http.request")
    assert event.actor_id == "user:abc"
    assert event.event_type == "http.request"
    assert event.correlation_id is None
    assert event.attributes == {}
    assert event.timestamp.tzinfo is not None


def test_activity_event_default_timestamp_is_utc_now():
    before = datetime.now(UTC)
    event = ActivityEvent(actor_id="x", event_type="y")
    after = datetime.now(UTC)
    assert before <= event.timestamp <= after


def test_activity_event_accepts_full_payload():
    ts = datetime(2026, 5, 19, 12, 0, 0, tzinfo=UTC)
    event = ActivityEvent(
        actor_id="user:123",
        event_type="http.request",
        timestamp=ts,
        correlation_id="req-abc",
        attributes={"method": "GET", "path": "/foo", "status": 200},
    )
    assert event.timestamp == ts
    assert event.correlation_id == "req-abc"
    assert event.attributes["status"] == 200


def test_activity_event_rejects_unknown_fields():
    with pytest.raises(ValidationError):
        ActivityEvent(actor_id="x", event_type="y", unexpected="oops")  # type: ignore[call-arg]


def test_activity_log_query_defaults():
    q = ActivityLogQuery()
    assert q.event_type is None
    assert q.since is None
    assert q.until is None
    assert q.limit is None


def test_activity_log_query_rejects_unknown_fields():
    with pytest.raises(ValidationError):
        ActivityLogQuery(foo="bar")  # type: ignore[call-arg]


def test_merged_actors_holds_one_actor_stream_open_at_a_time():
    """The default ``query_across`` reads the actors in turn: a remote store
    bounds the streams one caller holds open."""
    start = datetime(2026, 1, 1, tzinfo=UTC)
    logs = {
        actor: [
            ActivityEvent(
                actor_id=actor,
                event_type="x",
                timestamp=start + timedelta(seconds=seq * 3 + offset),
                seq=seq,
            )
            for seq in range(4)
        ]
        for offset, actor in enumerate(("a", "b", "c"))
    }
    open_now, most = [0], [0]

    @contextmanager
    def stream(actor, query):
        open_now[0] += 1
        most[0] = max(most[0], open_now[0])
        try:
            yield iter(logs[actor])
        finally:
            open_now[0] -= 1

    newest = ActivityLogQuery(newest_first=True, limit=4)
    with merged_actors(stream, list(logs), newest) as events:
        assert [(e.actor_id, e.seq) for e in events] == [
            ("c", 3),
            ("b", 3),
            ("a", 3),
            ("c", 2),
        ]
    with merged_actors(stream, ["b", "a"], ActivityLogQuery()) as events:
        assert [(e.actor_id, e.seq) for e in events][:3] == [
            ("a", 0),
            ("b", 0),
            ("a", 1),
        ]
    assert most[0] == 1

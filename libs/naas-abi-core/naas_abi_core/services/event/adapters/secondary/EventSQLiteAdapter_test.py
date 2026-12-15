"""Tests for EventSQLiteAdapter."""

from __future__ import annotations

import datetime
import json
import threading

import pytest

from naas_abi_core.services.event.adapters.secondary.EventSQLiteAdapter import (
    EventSQLiteAdapter,
)
from naas_abi_core.services.event.EventPort import EventQueryTimeoutError, NewEvent
from naas_abi_core.services.event.tests.event__secondary_adapter__generic_test import (
    EventStorageContract,
)


def _ts(offset_seconds: int = 0) -> str:
    return (
        datetime.datetime(2026, 1, 1, 0, 0, 0)
        + datetime.timedelta(seconds=offset_seconds)
    ).isoformat()


# ---------------------------------------------------------------------------
# durability
# ---------------------------------------------------------------------------


def test_events_persist_across_reopens(tmp_path):
    db = str(tmp_path / "events.sqlite")
    a1 = EventSQLiteAdapter(db)
    a1.append("urn:e1", "urn:Type:A", _ts(0), b"payload")
    a1.close()

    a2 = EventSQLiteAdapter(db)
    try:
        rows = a2.query()
        assert [r.id for r in rows] == ["urn:e1"]
        assert rows[0].payload == b"payload"
    finally:
        a2.close()


# ---------------------------------------------------------------------------
# reads beside writes (#1862)
# ---------------------------------------------------------------------------


def _fill(adapter: EventSQLiteAdapter, count: int) -> None:
    batch = [
        NewEvent(
            f"urn:e{i}",
            "urn:Type:A",
            _ts(i),
            json.dumps({"actor_id": f"user-{i % 7}", "note": "x" * 64}).encode(),
        )
        for i in range(count)
    ]
    for start in range(0, count, 5000):
        adapter.append_many(batch[start : start + 5000])


def test_an_append_does_not_wait_for_a_read_in_progress(tmp_path):
    adapter = EventSQLiteAdapter(str(tmp_path / "events.sqlite"))
    try:
        _fill(adapter, 10)
        reading, release = threading.Event(), threading.Event()

        def long_read() -> None:
            with adapter._reading() as conn:
                cursor = conn.execute("SELECT seq FROM events ORDER BY seq")
                cursor.fetchone()
                reading.set()
                release.wait(10)

        reader = threading.Thread(target=long_read)
        reader.start()
        assert reading.wait(5)
        appended: list[int] = []
        writer = threading.Thread(
            target=lambda: appended.append(
                adapter.append("urn:late", "urn:Type:A", _ts(99), b"{}").seq
            )
        )
        writer.start()
        writer.join(5)
        try:
            assert appended == [11], "the append waited for the read"
        finally:
            release.set()
            reader.join(5)
    finally:
        adapter.close()


def test_a_read_does_not_wait_for_a_write_in_progress(tmp_path):
    adapter = EventSQLiteAdapter(str(tmp_path / "events.sqlite"))
    try:
        _fill(adapter, 3)
        rows: list[int] = []
        with adapter._lock:  # a write holding the writer
            reader = threading.Thread(target=lambda: rows.append(len(adapter.query())))
            reader.start()
            reader.join(5)
        assert rows == [3], "the read waited for the write"
    finally:
        adapter.close()


def test_a_read_past_its_deadline_raises_query_timeout(tmp_path):
    adapter = EventSQLiteAdapter(
        str(tmp_path / "events.sqlite"), read_timeout_seconds=1e-9
    )
    try:
        _fill(adapter, 20_000)
        with pytest.raises(EventQueryTimeoutError):
            adapter.query(search="no such text")
        # The connection is usable again, and writes never had a deadline.
        adapter._read_timeout = None
        assert len(adapter.query(limit=2)) == 2
        assert adapter.append("urn:after", "urn:Type:A", _ts(1), b"{}").seq == 20_001
    finally:
        adapter.close()


def test_since_timestamp_is_exact_when_timestamps_are_out_of_seq_order(tmp_path):
    adapter = EventSQLiteAdapter(str(tmp_path / "events.sqlite"))
    try:
        adapter.append("urn:a", "urn:Type:A", _ts(10), b"{}")
        adapter.append("urn:b", "urn:Type:A", _ts(5), b"{}")
        adapter.append("urn:c", "urn:Type:A", _ts(20), b"{}")
        assert [r.id for r in adapter.query(since_timestamp=_ts(8))] == [
            "urn:a",
            "urn:c",
        ]
        assert [r.id for r in adapter.query(since_timestamp=_ts(5))] == [
            "urn:a",
            "urn:b",
            "urn:c",
        ]
        assert adapter.query(since_timestamp=_ts(21)) == []
    finally:
        adapter.close()


def test_a_windows_first_seq_is_looked_up_once_and_an_empty_window_fills(tmp_path):
    adapter = EventSQLiteAdapter(str(tmp_path / "events.sqlite"))
    try:
        assert adapter.query(since_timestamp=_ts(10)) == []
        adapter.append("urn:a", "urn:Type:A", _ts(20), b"{}")
        assert [r.id for r in adapter.query(since_timestamp=_ts(10))] == ["urn:a"]
        looked_up: list[str] = []
        adapter._reading = _counting(adapter._reading, looked_up)
        adapter.append("urn:b", "urn:Type:A", _ts(30), b"{}")
        with adapter.query_stream(since_timestamp=_ts(10)) as rows:
            assert [r.id for r in rows] == ["urn:a", "urn:b"]
        # max_seq, then one page: the window's first seq was not looked up again.
        assert len(looked_up) == 2
    finally:
        adapter.close()


def _counting(reading, calls: list[str]):
    def counted():
        calls.append("read")
        return reading()

    return counted


def test_read_settings_are_checked():
    with pytest.raises(ValueError):
        EventSQLiteAdapter(":memory:", read_timeout_seconds=0)
    with pytest.raises(ValueError):
        EventSQLiteAdapter(":memory:", read_connections=0)


def test_an_in_memory_log_reads_through_its_one_connection():
    adapter = EventSQLiteAdapter(":memory:")
    try:
        adapter.append("urn:a", "urn:Type:A", _ts(0), b"{}")
        assert [r.id for r in adapter.query()] == ["urn:a"]
        assert adapter.max_seq() == 1
    finally:
        adapter.close()


class TestEventSQLiteAdapter(EventStorageContract):
    @pytest.fixture
    def adapter(self, tmp_path):
        adapter = EventSQLiteAdapter(str(tmp_path / "contract.sqlite"))
        yield adapter
        adapter.close()

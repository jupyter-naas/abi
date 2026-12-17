from __future__ import annotations

import uuid
from contextlib import contextmanager

import pytest
from naas_abi.apps.nexus.apps.api.app.services.files.recents import (
    OBJECT_DELETED,
    OBJECT_PUT,
    recent_files,
)
from naas_abi_core.services.event import EventCodec
from naas_abi_core.services.event.adapters.secondary.EventSQLiteAdapter import EventSQLiteAdapter
from naas_abi_core.services.object_storage.ontologies.modules.ObjectStorageEventOntology import (  # noqa: E501
    ObjectDeleted,
    ObjectPut,
)

ROOT = "naas_abi/workspace-drive/ws-1"


class EventLog:
    """The event service's ``query_stored_stream`` over a real SQLite log."""

    def __init__(self, path: str) -> None:
        self.adapter = EventSQLiteAdapter(path)
        self.minute = 0
        self.reads: list[int] = []

    def put(self, prefix: str, key: str, size: int = 1) -> None:
        self._append(OBJECT_PUT, ObjectPut(prefix=prefix, key=key, size_bytes=size))

    def delete(self, prefix: str, key: str) -> None:
        self._append(OBJECT_DELETED, ObjectDeleted(prefix=prefix, key=key))

    def _append(self, event_type: str, event) -> None:
        self.minute += 1
        self.adapter.append(
            event_id=f"urn:test:{uuid.uuid4()}",
            event_type=event_type,
            timestamp=f"2026-12-17T10:{self.minute:02d}:00+00:00",
            payload=EventCodec.serialize(event),
        )

    @contextmanager
    def query_stored_stream(self, *, filter=None, newest_first=False, limit=None):
        rows = self.adapter.query(json_filter=filter, newest_first=newest_first, limit=limit)
        self.reads.append(len(rows))
        yield iter(rows)


@pytest.fixture
def log(tmp_path) -> EventLog:
    return EventLog(str(tmp_path / "events.db"))


def test_the_newest_writes_first_each_file_once(log) -> None:
    log.put(ROOT, "old.txt")
    log.put(f"{ROOT}/a", "mid.txt", size=7)
    log.put(f"{ROOT}/a/b", "new.txt")
    log.put(ROOT, "old.txt")  # written again: now the newest
    found = list(recent_files(log, ROOT))
    assert [f.path for f in found] == [
        f"{ROOT}/old.txt",
        f"{ROOT}/a/b/new.txt",
        f"{ROOT}/a/mid.txt",
    ]
    assert found[2].size == 7
    assert found[0].modified is not None and found[0].modified.minute == 4


def test_a_deleted_file_is_gone_until_written_again(log) -> None:
    log.put(ROOT, "gone.txt")
    log.put(ROOT, "back.txt")
    log.delete(ROOT, "gone.txt")
    log.delete(ROOT, "back.txt")
    log.put(ROOT, "back.txt")
    assert [f.path for f in recent_files(log, ROOT)] == [f"{ROOT}/back.txt"]


def test_a_move_shows_the_new_path_only(log) -> None:
    log.put(f"{ROOT}/x", "plan.xlsx")
    log.put(f"{ROOT}/y", "plan.xlsx")
    log.delete(f"{ROOT}/x", "plan.xlsx")
    assert [f.path for f in recent_files(log, ROOT)] == [f"{ROOT}/y/plan.xlsx"]


def test_other_drives_hidden_files_and_folder_markers_are_left_out(log) -> None:
    log.put("naas_abi/workspace-drive/ws-10", "other.txt")
    log.put("naas_abi/workspace-drive/ws-2", "other.txt")
    log.put("naas_abi/my-drive/u1", "mine.txt")
    log.put(f"{ROOT}/.hidden", "secret.txt")
    log.put(f"{ROOT}/docs", ".nexus_folder")
    log.put(f"{ROOT}/docs", "kept.md")
    assert [f.path for f in recent_files(log, ROOT)] == [f"{ROOT}/docs/kept.md"]


def test_the_log_is_read_at_most_scan_events_and_no_further_than_needed(log) -> None:
    for i in range(30):
        log.put(ROOT, f"f{i:02d}.txt")
    found = recent_files(log, ROOT, scan=25)
    first = [next(found).path for _ in range(3)]
    assert first == [f"{ROOT}/f29.txt", f"{ROOT}/f28.txt", f"{ROOT}/f27.txt"]
    assert log.reads == [25]
    assert len(list(found)) == 22


def test_an_empty_log_gives_nothing(log) -> None:
    assert list(recent_files(log, ROOT)) == []

"""The recently changed files of a workspace's Workspace Files, read from the object
storage's own log, not from a listing of the storage.

``ObjectStorageService`` publishes ``ObjectPut`` and ``ObjectDeleted`` (its ``prefix``
and ``key``) on every write, whoever writes: the Files routes, an app, an agent, a
job. The event service keeps them (Postgres: the last days, older ones are archived).
The newest events under the workspace's drive give its recent files: each path once,
at its latest event; a path whose latest event is a deletion is gone. Hidden files
(a segment starting with ".") and folder markers are left out.

Reads at most ``SCAN_LIMIT`` events, newest first, and stops as soon as it has
enough files.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from naas_abi_core.services.object_storage.ontologies.modules.ObjectStorageEventOntology import (  # noqa: E501
    ObjectDeleted,
    ObjectPut,
)

OBJECT_PUT = str(ObjectPut._class_uri)
OBJECT_DELETED = str(ObjectDeleted._class_uri)
# The most a caller is given, and the events one read goes through at most.
MAX_RECENTS = 20
SCAN_LIMIT = 1000


class EventLog(Protocol):
    def query_stored_stream(
        self, *, filter: dict | None = None, newest_first: bool = False, limit: int | None = None
    ) -> Any: ...


@dataclass(frozen=True)
class RecentFile:
    path: str
    size: int | None
    modified: datetime | None


def recents_filter(root: str) -> dict[str, Any]:
    """The log's filter for the writes and deletions of the objects under ``root``
    (the drive's own prefix, or one below it: never another drive's ``root-10``)."""
    return {
        "$type": [OBJECT_PUT, OBJECT_DELETED],
        "$or": [{"prefix": root}, {"prefix": {"prefix": f"{root}/"}}],
    }


def _hidden(path: str, root: str) -> bool:
    below = path[len(root) :].strip("/")
    return any(part.startswith(".") for part in below.split("/"))


def _modified(timestamp: str) -> datetime | None:
    try:
        return datetime.fromisoformat(timestamp)
    except (TypeError, ValueError):
        return None


def recent_files(events: EventLog, root: str, *, scan: int = SCAN_LIMIT) -> Iterator[RecentFile]:
    """The files under ``root`` by their latest write, newest first, as long as the
    caller reads (it stops when it has what it needs, so a filter it applies, such as
    IAM's, can ask for more)."""
    root = root.strip("/")
    seen: set[str] = set()
    with events.query_stored_stream(
        filter=recents_filter(root), newest_first=True, limit=scan
    ) as rows:
        for row in rows:
            try:
                payload = json.loads(row.payload)
            except (TypeError, ValueError):
                continue
            prefix = str(payload.get("prefix") or "").strip("/")
            key = str(payload.get("key") or "").strip("/")
            if not key or (prefix != root and not prefix.startswith(f"{root}/")):
                continue
            path = f"{prefix}/{key}"
            if path in seen:
                continue
            seen.add(path)
            if row.event_type == OBJECT_DELETED or _hidden(path, root):
                continue
            size = payload.get("size_bytes")
            yield RecentFile(
                path=path,
                size=size if isinstance(size, int) else None,
                modified=_modified(row.timestamp),
            )

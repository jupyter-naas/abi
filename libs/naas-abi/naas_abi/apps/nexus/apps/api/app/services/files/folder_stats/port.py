"""A folder's size and file count, computed on demand and cached (#1786 S3 step 1).

Object storage has no folders: a folder is a prefix and a ``.nexus_folder`` marker,
so its size is the sum of the objects under it. ``FilesService.folder_stats`` counts
them in one bounded listing; ``FolderStatsService`` keeps the answer for a short TTL
in a cache shared by the API's processes, and computes a few folders at a time.

``FolderStatsCachePort`` is that cache, keyed by the folder's storage path (the
view's root and the path in it: two views of one folder, Workspace Files and System
Files, share its entry, so a write through either drops it for both). Every write
of the Files service drops the entry of the path it wrote and of each ancestor
(``path_and_ancestors``).

Adapters: the engine's key-value service (``keyvalue.py``: Redis in production, a
dict in memory locally) and an in-process store (``memory.py``: tests, and an API
with no key-value service). Synchronous: called from worker threads by the service,
inline by the Files service's writes. A cache that fails is never a failure of the
caller: both callers log it and go on as on a miss.
"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from collections.abc import Iterable
from datetime import datetime

from naas_abi.apps.nexus.apps.api.app.services.files.files__schema import FolderStats


class FolderStatsCachePort(ABC):
    @abstractmethod
    def get(self, path: str) -> FolderStats | None:
        """The answer kept for ``path`` (a storage path), None when there is none
        (never computed, expired or dropped)."""

    @abstractmethod
    def put(self, path: str, stats: FolderStats, ttl_seconds: int) -> None:
        """Keep ``stats`` for ``path`` for ``ttl_seconds``."""

    @abstractmethod
    def invalidate(self, paths: Iterable[str]) -> None:
        """Drop the answers kept for ``paths``; a path with none is skipped."""


class NoFolderStatsCache(FolderStatsCachePort):
    """Keeps nothing: a Files service built without a cache (tools, tests)."""

    def get(self, path: str) -> FolderStats | None:
        return None

    def put(self, path: str, stats: FolderStats, ttl_seconds: int) -> None:
        return None

    def invalidate(self, paths: Iterable[str]) -> None:
        return None


def path_and_ancestors(path: str) -> list[str]:
    """``a/b/c`` → ``["a/b/c", "a/b", "a", ""]``: the folders whose size a write at
    ``path`` changes (``""`` is the store's root, System Files' view)."""
    parts = [part for part in path.strip("/").split("/") if part]
    found = ["/".join(parts[:depth]) for depth in range(len(parts), 0, -1)]
    found.append("")
    return found


def stats_to_json(stats: FolderStats) -> str:
    return json.dumps(
        {
            "file_count": stats.file_count,
            "total_bytes": stats.total_bytes,
            "truncated": stats.truncated,
            "computed_at": stats.computed_at.isoformat(),
        }
    )


def stats_from_json(text: str | bytes) -> FolderStats | None:
    """The stats of a kept answer; None for one this release cannot read."""
    try:
        data = json.loads(text)
        return FolderStats(
            file_count=int(data["file_count"]),
            total_bytes=int(data["total_bytes"]),
            truncated=bool(data["truncated"]),
            computed_at=datetime.fromisoformat(data["computed_at"]),
        )
    except (ValueError, TypeError, KeyError):
        return None

"""Folder stats kept in this process (tests, and an API with no key-value service).

One process only: with several API workers each keeps its own answers, and a write
in one does not drop another's (they expire after the TTL). Production uses the
key-value service (``keyvalue.py``).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterable

from naas_abi.apps.nexus.apps.api.app.services.files.files__schema import FolderStats
from naas_abi.apps.nexus.apps.api.app.services.files.folder_stats.port import (
    FolderStatsCachePort,
)


class InMemoryFolderStatsCache(FolderStatsCachePort):
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: dict[str, tuple[FolderStats, float]] = {}

    def get(self, path: str) -> FolderStats | None:
        with self._lock:
            entry = self._entries.get(path)
            if entry is None:
                return None
            stats, expires = entry
            if self._clock() >= expires:
                del self._entries[path]
                return None
            return stats

    def put(self, path: str, stats: FolderStats, ttl_seconds: int) -> None:
        with self._lock:
            self._entries[path] = (stats, self._clock() + ttl_seconds)

    def invalidate(self, paths: Iterable[str]) -> None:
        with self._lock:
            for path in paths:
                self._entries.pop(path, None)

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)

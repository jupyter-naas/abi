"""The storage quota of a workspace's files (``usage_limits.workspace_storage_bytes``).

What a drive holds is walked (``FilesService.total_bytes``: one listing and one
stat a file) at most once every ``ttl_seconds`` per drive and process; what this
process writes meanwhile is added to it. A write that would take the drive past
its quota is refused (``StorageQuotaExceededError``, 413). Several processes, or
writes that replace a file, can pass the quota by what was written within one
window: the quota is a bound against filling the disk, not an accounting (#904, Bn12).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

from naas_abi.apps.nexus.apps.api.app.services.files.files__schema import (
    StorageQuotaExceededError,
)
from naas_abi.apps.nexus.apps.api.app.services.files.service import FilesService


class DriveUsage:
    def __init__(
        self, ttl_seconds: float = 60.0, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.ttl_seconds = ttl_seconds
        self._clock = clock
        self._lock = threading.Lock()
        # drive root -> (walked at, bytes then, bytes written since)
        self._known: dict[str, tuple[float, int, int]] = {}

    def used(self, files: FilesService, root: str) -> int:
        now = self._clock()
        with self._lock:
            known = self._known.get(root)
        if known is not None and now - known[0] < self.ttl_seconds:
            return known[1] + known[2]
        walked = files.total_bytes(root)
        with self._lock:
            self._known[root] = (now, walked, 0)
            if len(self._known) > 10_000:
                self._known.pop(next(iter(self._known)))
        return walked

    def add(self, root: str, size: int) -> None:
        with self._lock:
            known = self._known.get(root)
            if known is not None:
                self._known[root] = (known[0], known[1], known[2] + max(0, size))


USAGE = DriveUsage()


def ensure_room(files: FilesService, root: str, adding: int, quota: int) -> None:
    """Refuse a write of ``adding`` bytes to the drive ``root`` that would take it
    past ``quota`` bytes (0: no quota); else count them."""
    if quota <= 0:
        return
    if USAGE.used(files, root) + max(0, adding) > quota:
        raise StorageQuotaExceededError(quota)
    USAGE.add(root, adding)

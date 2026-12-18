"""``JobClaimsPort`` in one process (and the store two runners share in a test)."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

from naas_abi.apps.nexus.apps.api.app.services.coordination.port import JobClaimsPort


class MemoryJobClaims(JobClaimsPort):
    def __init__(self, *, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._last: dict[str, float] = {}
        self._lock = threading.Lock()

    async def claim(self, name: str, every_seconds: float) -> bool:
        with self._lock:
            now = self._clock()
            last = self._last.get(name)
            if last is not None and now - last < every_seconds:
                return False
            self._last[name] = now
            return True

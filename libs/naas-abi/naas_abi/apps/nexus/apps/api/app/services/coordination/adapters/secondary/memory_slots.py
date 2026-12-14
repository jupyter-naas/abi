"""``SlotsPort`` in one process: leases in a dict, under a lock, with the same TTLs as
the shared adapter (``clock`` is the test's)."""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable

from naas_abi.apps.nexus.apps.api.app.services.coordination.port import Lease, SlotsPort


class MemorySlots(SlotsPort):
    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        # pool -> slot -> (token, expires at)
        self._held: dict[str, dict[int, tuple[str, float]]] = {}

    def _live(self, pool: str, now: float) -> dict[int, tuple[str, float]]:
        slots = self._held.setdefault(pool, {})
        for slot in [s for s, (_, until) in slots.items() if until <= now]:
            del slots[slot]
        return slots

    def acquire(self, pool: str, size: int, ttl_seconds: int) -> Lease | None:
        now = self._clock()
        with self._lock:
            slots = self._live(pool, now)
            for slot in range(size):
                if slot not in slots:
                    token = uuid.uuid4().hex
                    slots[slot] = (token, now + ttl_seconds)
                    return Lease(pool, slot, token)
        return None

    def renew(self, lease: Lease, ttl_seconds: int) -> bool:
        now = self._clock()
        with self._lock:
            slots = self._live(lease.pool, now)
            held = slots.get(lease.slot)
            if held is None or held[0] != lease.token:
                return False
            slots[lease.slot] = (lease.token, now + ttl_seconds)
            return True

    def release(self, lease: Lease) -> None:
        with self._lock:
            slots = self._held.get(lease.pool, {})
            held = slots.get(lease.slot)
            if held is not None and held[0] == lease.token:
                del slots[lease.slot]
            if not slots:
                self._held.pop(lease.pool, None)

    def held(self, pool: str, size: int) -> int:
        now = self._clock()
        with self._lock:
            slots = self._live(pool, now)
            count = sum(1 for slot in slots if slot < size)
            if not slots:
                self._held.pop(pool, None)
            return count

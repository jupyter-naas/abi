"""``SlotsPort`` on the engine's key-value store (Redis in production).

Slot ``i`` of a pool is the key ``nexus/coordination/slots/<pool>/<i>``: taken with
``set_if_not_exists`` and a TTL (atomic), given back with
``delete_if_value_matches`` (only by its holder), renewed by its holder. A process
that dies leaves its keys to expire. Pools are small (a few slots), so ``held``
reads each slot's key.

It takes the key-value *adapter* (``IKeyValueAdapter``, ``KeyValueService.adapter``):
these keys are Nexus's own bookkeeping, never a user's data, so they are neither
authorized for a caller nor recorded as events, one per download.
"""

from __future__ import annotations

import uuid
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.coordination.port import Lease, SlotsPort
from naas_abi_core.services.keyvalue.KeyValuePorts import KVNotFoundError

PREFIX = "nexus/coordination/slots/"


class KeyValueSlots(SlotsPort):
    def __init__(self, kv: Any, *, prefix: str = PREFIX) -> None:
        self._kv = kv
        self._prefix = prefix

    def _key(self, pool: str, slot: int) -> str:
        return f"{self._prefix}{pool}/{slot}"

    def acquire(self, pool: str, size: int, ttl_seconds: int) -> Lease | None:
        token = uuid.uuid4().hex
        for slot in range(size):
            if self._kv.set_if_not_exists(self._key(pool, slot), token.encode(), ttl=ttl_seconds):
                return Lease(pool, slot, token)
        return None

    def renew(self, lease: Lease, ttl_seconds: int) -> bool:
        key = self._key(lease.pool, lease.slot)
        try:
            if self._kv.get(key) != lease.token.encode():
                return False
        except KVNotFoundError:
            return False
        self._kv.set(key, lease.token.encode(), ttl=ttl_seconds)
        return True

    def release(self, lease: Lease) -> None:
        self._kv.delete_if_value_matches(self._key(lease.pool, lease.slot), lease.token.encode())

    def held(self, pool: str, size: int) -> int:
        return sum(1 for slot in range(size) if self._kv.exists(self._key(pool, slot)))

"""Folder stats in the engine's key-value service: Redis in production (shared by
every API process), a dict in memory with the ``python`` adapter locally.

An entry is ``nexus:files:stats:v1:<storage path>``, its JSON, with the store's own
TTL. The answers are Nexus's own, not the caller's: every call runs as the ``api``
service account (``as_service_account``), whose key-value rights IAM does not
narrow, and never under the user who asked (they were authorized on the folder).

A key is dropped only when it exists (``exists`` then ``delete``): a write drops the
entries of every ancestor, most of them absent, and the service logs an error event
for each missing key it is asked to delete.
"""

from __future__ import annotations

from collections.abc import Iterable

from naas_abi.apps.nexus.apps.api.app.services.files.files__schema import FolderStats
from naas_abi.apps.nexus.apps.api.app.services.files.folder_stats.port import (
    FolderStatsCachePort,
    stats_from_json,
    stats_to_json,
)
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.keyvalue.KeyValuePorts import KVNotFoundError
from naas_abi_core.services.keyvalue.KeyValueService import KeyValueService

KEY_PREFIX = "nexus:files:stats:v1:"
SERVICE_ACCOUNT = "api"


def stats_key(path: str) -> str:
    return f"{KEY_PREFIX}{path}"


class KeyValueFolderStatsCache(FolderStatsCachePort):
    def __init__(self, kv: KeyValueService) -> None:
        self._kv = kv

    def get(self, path: str) -> FolderStats | None:
        with as_service_account(SERVICE_ACCOUNT):
            try:
                raw = self._kv.get(stats_key(path))
            except KVNotFoundError:
                return None
        return stats_from_json(raw)

    def put(self, path: str, stats: FolderStats, ttl_seconds: int) -> None:
        with as_service_account(SERVICE_ACCOUNT):
            self._kv.set(stats_key(path), stats_to_json(stats).encode(), ttl=ttl_seconds)

    def invalidate(self, paths: Iterable[str]) -> None:
        with as_service_account(SERVICE_ACCOUNT):
            for path in paths:
                key = stats_key(path)
                if not self._kv.exists(key):
                    continue
                try:
                    self._kv.delete(key)
                except KVNotFoundError:
                    pass  # expired or dropped in between

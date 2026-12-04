"""The folder sizes of this API process: one cache, one service (#1786 S3).

``folder_stats_cache`` is the engine's key-value service (``KeyValueFolderStatsCache``:
Redis in production, so every API process reads the answers the others computed and
sees the entries a write in any of them dropped). Without one (a standalone Nexus, a
test) it is a store of this process (``InMemoryFolderStatsCache``).

``folder_stats_service`` is built on it with ``files.stats`` of the settings, on
first use. A test installs its own with ``use_folder_stats``.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager

from naas_abi.apps.nexus.apps.api.app.core import config as nexus_config
from naas_abi.apps.nexus.apps.api.app.services.files.files__schema import FolderStatsLimits
from naas_abi.apps.nexus.apps.api.app.services.files.folder_stats.adapters.secondary.keyvalue import (  # noqa: E501
    KeyValueFolderStatsCache,
)
from naas_abi.apps.nexus.apps.api.app.services.files.folder_stats.adapters.secondary.memory import (  # noqa: E501
    InMemoryFolderStatsCache,
)
from naas_abi.apps.nexus.apps.api.app.services.files.folder_stats.port import (
    FolderStatsCachePort,
)
from naas_abi.apps.nexus.apps.api.app.services.files.folder_stats.service import (
    FolderStatsService,
)
from naas_abi_core import logger

_LOCK = threading.Lock()
_CACHE: FolderStatsCachePort | None = None
_SERVICE: FolderStatsService | None = None


def _engine_cache() -> FolderStatsCachePort | None:
    try:
        from naas_abi import ABIModule

        kv = ABIModule.get_instance().engine.services.kv
    except Exception:  # noqa: BLE001 - no engine, or no key-value service configured
        return None
    return KeyValueFolderStatsCache(kv)


def folder_stats_cache() -> FolderStatsCachePort:
    """The process's cache: the engine's key-value service, else memory."""
    global _CACHE
    with _LOCK:
        if _CACHE is None:
            _CACHE = _engine_cache()
            if _CACHE is None:
                logger.warning(
                    "Folder sizes: no key-value service, answers are kept in this process only"
                )
                _CACHE = InMemoryFolderStatsCache()
        return _CACHE


def stats_limits() -> FolderStatsLimits:
    """``files.stats`` of the settings, read at call time."""
    return FolderStatsLimits(max_objects=nexus_config.settings.files.stats.max_objects)


def folder_stats_service() -> FolderStatsService:
    """The process's service (a FastAPI dependency of the stats routes)."""
    global _SERVICE
    cache = folder_stats_cache()
    with _LOCK:
        if _SERVICE is None:
            config = nexus_config.settings.files.stats
            _SERVICE = FolderStatsService(
                cache, ttl_seconds=config.ttl_seconds, max_concurrent=config.max_concurrent
            )
        return _SERVICE


@contextmanager
def use_folder_stats(service: FolderStatsService) -> Iterator[None]:
    """Install ``service`` and its cache as this process's for a block (tests)."""
    global _CACHE, _SERVICE
    with _LOCK:
        previous = (_CACHE, _SERVICE)
        _CACHE, _SERVICE = service.cache, service
    try:
        yield
    finally:
        with _LOCK:
            _CACHE, _SERVICE = previous

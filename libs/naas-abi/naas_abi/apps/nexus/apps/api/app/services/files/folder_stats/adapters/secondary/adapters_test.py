"""Both folder stats caches keep an answer for its TTL, drop what they are told to,
and skip what they do not hold (#1786 S3)."""

from __future__ import annotations

import time
from datetime import UTC, datetime

import pytest
from naas_abi.apps.nexus.apps.api.app.services.files.files__schema import FolderStats
from naas_abi.apps.nexus.apps.api.app.services.files.folder_stats.adapters.secondary.keyvalue import (  # noqa: E501
    KeyValueFolderStatsCache,
    stats_key,
)
from naas_abi.apps.nexus.apps.api.app.services.files.folder_stats.adapters.secondary.memory import (  # noqa: E501
    InMemoryFolderStatsCache,
)
from naas_abi.apps.nexus.apps.api.app.services.files.folder_stats.port import (
    FolderStatsCachePort,
    NoFolderStatsCache,
    path_and_ancestors,
)
from naas_abi_core.services.keyvalue.adapters.secondary.PythonAdapter import PythonAdapter
from naas_abi_core.services.keyvalue.KeyValueService import KeyValueService

STATS = FolderStats(
    file_count=3_410,
    total_bytes=1_288_490_189,
    truncated=False,
    computed_at=datetime(2026, 12, 4, 15, 0, tzinfo=UTC),
)


class _Clock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture(params=["memory", "keyvalue"])
def cache(request) -> FolderStatsCachePort:
    if request.param == "memory":
        return InMemoryFolderStatsCache()
    return KeyValueFolderStatsCache(KeyValueService(PythonAdapter()))


def test_an_answer_is_kept_and_read_back(cache) -> None:
    cache.put("naas_abi/workspace-drive/ws-1/docs", STATS, ttl_seconds=60)

    assert cache.get("naas_abi/workspace-drive/ws-1/docs") == STATS
    assert cache.get("naas_abi/workspace-drive/ws-1") is None


def test_dropping_paths_drops_their_answers_and_skips_the_missing_ones(cache) -> None:
    cache.put("a/b", STATS, ttl_seconds=60)
    cache.put("a", STATS, ttl_seconds=60)
    cache.put("other", STATS, ttl_seconds=60)

    cache.invalidate(path_and_ancestors("a/b/c.txt"))

    assert cache.get("a/b") is None
    assert cache.get("a") is None
    assert cache.get("other") == STATS


def test_the_memory_cache_forgets_an_answer_after_its_ttl() -> None:
    clock = _Clock()
    cache = InMemoryFolderStatsCache(clock=clock)
    cache.put("docs", STATS, ttl_seconds=300)

    clock.now += 299
    assert cache.get("docs") == STATS
    clock.now += 1
    assert cache.get("docs") is None


def test_the_key_value_cache_gives_the_store_its_ttl() -> None:
    kv = KeyValueService(PythonAdapter())
    cache = KeyValueFolderStatsCache(kv)

    cache.put("docs", STATS, ttl_seconds=300)

    assert 0 < (kv.get_ttl(stats_key("docs")) or 0) <= 300


def test_the_key_value_cache_expires_with_the_store() -> None:
    cache = KeyValueFolderStatsCache(KeyValueService(PythonAdapter()))
    cache.put("docs", STATS, ttl_seconds=1)

    time.sleep(1.1)

    assert cache.get("docs") is None


def test_an_entry_this_release_cannot_read_is_a_miss() -> None:
    kv = KeyValueService(PythonAdapter())
    kv.set(stats_key("docs"), b'{"file_count": "many"}')

    assert KeyValueFolderStatsCache(kv).get("docs") is None


def test_no_cache_keeps_nothing() -> None:
    cache = NoFolderStatsCache()
    cache.put("docs", STATS, ttl_seconds=60)
    cache.invalidate(["docs"])

    assert cache.get("docs") is None


def test_a_path_and_its_ancestors_up_to_the_root_of_the_store() -> None:
    assert path_and_ancestors("naas_abi/workspace-drive/ws-1/docs/a.txt") == [
        "naas_abi/workspace-drive/ws-1/docs/a.txt",
        "naas_abi/workspace-drive/ws-1/docs",
        "naas_abi/workspace-drive/ws-1",
        "naas_abi/workspace-drive",
        "naas_abi",
        "",
    ]
    assert path_and_ancestors("") == [""]

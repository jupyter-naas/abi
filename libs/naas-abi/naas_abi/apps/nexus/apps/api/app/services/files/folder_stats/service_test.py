"""``FolderStatsService``: a cached answer costs no storage call, two requests for one
folder list it once, an API process lists a few folders at a time, and every listing
runs off the event loop (#1786 S3)."""

from __future__ import annotations

import asyncio
import threading
import time
from datetime import UTC, datetime

import pytest
from naas_abi.apps.nexus.apps.api.app.services.files.files__schema import (
    FolderStats,
    NotFoundError,
)
from naas_abi.apps.nexus.apps.api.app.services.files.folder_stats.adapters.secondary.memory import (  # noqa: E501
    InMemoryFolderStatsCache,
)
from naas_abi.apps.nexus.apps.api.app.services.files.folder_stats.service import (
    FolderStatsService,
)
from naas_abi.apps.nexus.apps.api.app.services.files.service import FilesService
from naas_abi.apps.nexus.apps.api.app.services.files.service_archive_test import (
    CountingStorage,
    storage,  # noqa: F401 - fixture
)

DRIVE = "naas_abi/workspace-drive/ws-1"


def _seed(storage: CountingStorage, *folders: str) -> None:  # noqa: F811
    for folder in folders or ("docs",):
        storage.inner.put_object(f"{DRIVE}/{folder}", "a.txt", b"abc")
        storage.inner.put_object(f"{DRIVE}/{folder}", "b.txt", b"de")


class _HeldListing:
    """Holds every recursive listing until opened, and counts how many run at once."""

    def __init__(self, storage: CountingStorage) -> None:  # noqa: F811
        self.opened = threading.Event()
        self.lock = threading.Lock()
        self.running = 0
        self.most = 0
        self.calls = 0
        self.threads: set[int] = set()
        real = storage.list_objects_recursive_summaries

        def held(prefix="", max_objects=None, max_bytes=None):
            with self.lock:
                self.calls += 1
                self.running += 1
                self.most = max(self.most, self.running)
                self.threads.add(threading.get_ident())
            try:
                self.opened.wait(5)
                return real(prefix, max_objects, max_bytes)
            finally:
                with self.lock:
                    self.running -= 1

        storage.list_objects_recursive_summaries = held


async def _until(condition, timeout: float = 2.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("never reached")
        await asyncio.sleep(0.01)


@pytest.mark.asyncio
async def test_a_miss_lists_the_folder_and_keeps_the_answer(storage) -> None:  # noqa: F811
    _seed(storage)
    cache = InMemoryFolderStatsCache()
    service = FolderStatsService(cache, ttl_seconds=300, max_concurrent=4)

    stats = await service.stats(FilesService(storage), f"{DRIVE}/docs")

    assert (stats.file_count, stats.total_bytes) == (2, 5)
    assert cache.get(f"{DRIVE}/docs") == stats


@pytest.mark.asyncio
async def test_a_cached_answer_makes_no_storage_call(storage) -> None:  # noqa: F811
    _seed(storage)
    cache = InMemoryFolderStatsCache()
    service = FolderStatsService(cache, ttl_seconds=300, max_concurrent=4)
    first = await service.stats(FilesService(storage), f"{DRIVE}/docs")
    storage.calls.clear()

    again = await service.stats(FilesService(storage), f"{DRIVE}/docs/")

    assert again == first
    assert sum(storage.calls.values()) == 0


@pytest.mark.asyncio
async def test_refresh_lists_again(storage) -> None:  # noqa: F811
    _seed(storage)
    cache = InMemoryFolderStatsCache()
    stale = FolderStats(
        file_count=99, total_bytes=99, truncated=False, computed_at=datetime(2026, 1, 1, tzinfo=UTC)
    )
    cache.put(f"{DRIVE}/docs", stale, ttl_seconds=300)
    service = FolderStatsService(cache, ttl_seconds=300, max_concurrent=4)

    stats = await service.stats(FilesService(storage), f"{DRIVE}/docs", refresh=True)

    assert stats.file_count == 2
    assert cache.get(f"{DRIVE}/docs") == stats


@pytest.mark.asyncio
async def test_concurrent_requests_for_one_folder_list_it_once(storage) -> None:  # noqa: F811
    _seed(storage)
    held = _HeldListing(storage)
    service = FolderStatsService(InMemoryFolderStatsCache(), ttl_seconds=300, max_concurrent=4)

    tasks = [
        asyncio.create_task(service.stats(FilesService(storage), f"{DRIVE}/docs"))
        for _ in range(8)
    ]
    await _until(lambda: held.running == 1)
    await asyncio.sleep(0.05)  # every request has arrived and joined
    held.opened.set()
    results = await asyncio.gather(*tasks)

    assert held.calls == 1
    assert len({id(result) for result in results}) == 1


@pytest.mark.asyncio
async def test_a_process_lists_at_most_max_concurrent_folders_at_once(storage) -> None:  # noqa: F811
    folders = [f"f{index}" for index in range(6)]
    _seed(storage, *folders)
    held = _HeldListing(storage)
    service = FolderStatsService(InMemoryFolderStatsCache(), ttl_seconds=300, max_concurrent=2)

    tasks = [
        asyncio.create_task(service.stats(FilesService(storage), f"{DRIVE}/{folder}"))
        for folder in folders
    ]
    await _until(lambda: held.running == 2)
    await asyncio.sleep(0.1)
    assert held.running == 2  # the others wait, holding no thread
    held.opened.set()
    results = await asyncio.gather(*tasks)

    assert held.most == 2
    assert [result.file_count for result in results] == [2] * 6


@pytest.mark.asyncio
async def test_the_listing_runs_off_the_event_loop_which_stays_responsive(storage) -> None:  # noqa: F811
    _seed(storage)
    held = _HeldListing(storage)
    service = FolderStatsService(InMemoryFolderStatsCache(), ttl_seconds=300, max_concurrent=4)
    loop_thread = threading.get_ident()

    task = asyncio.create_task(service.stats(FilesService(storage), f"{DRIVE}/docs"))
    await _until(lambda: held.running == 1)
    started = time.monotonic()
    await asyncio.sleep(0.01)  # a probe: the loop answers while the listing is held
    probe = time.monotonic() - started
    held.opened.set()
    await task

    assert probe < 0.1
    assert loop_thread not in held.threads


@pytest.mark.asyncio
async def test_a_failure_reaches_every_waiter_and_is_not_kept(storage) -> None:  # noqa: F811
    cache = InMemoryFolderStatsCache()
    service = FolderStatsService(cache, ttl_seconds=300, max_concurrent=4)

    results = await asyncio.gather(
        *(service.stats(FilesService(storage), f"{DRIVE}/nowhere") for _ in range(3)),
        return_exceptions=True,
    )

    assert all(isinstance(result, NotFoundError) for result in results)
    assert len(cache) == 0


@pytest.mark.asyncio
async def test_a_cache_that_fails_is_a_miss(storage) -> None:  # noqa: F811
    _seed(storage)

    class Broken(InMemoryFolderStatsCache):
        def get(self, path):
            raise ConnectionError("redis is gone")

        def put(self, path, stats, ttl_seconds):
            raise ConnectionError("redis is gone")

    service = FolderStatsService(Broken(), ttl_seconds=300, max_concurrent=4)

    stats = await service.stats(FilesService(storage), f"{DRIVE}/docs")

    assert stats.file_count == 2


def test_the_cap_is_positive() -> None:
    with pytest.raises(ValueError):
        FolderStatsService(InMemoryFolderStatsCache(), ttl_seconds=300, max_concurrent=0)


@pytest.mark.asyncio
async def test_a_request_that_goes_away_leaves_the_listing_to_the_others(storage) -> None:  # noqa: F811
    _seed(storage)
    held = _HeldListing(storage)
    cache = InMemoryFolderStatsCache()
    service = FolderStatsService(cache, ttl_seconds=300, max_concurrent=4)

    first = asyncio.create_task(service.stats(FilesService(storage), f"{DRIVE}/docs"))
    await _until(lambda: held.running == 1)
    second = asyncio.create_task(service.stats(FilesService(storage), f"{DRIVE}/docs"))
    await asyncio.sleep(0.02)
    first.cancel()  # its client left
    held.opened.set()
    stats = await second

    assert first.cancelled()
    assert stats.file_count == 2
    assert held.calls == 1
    await _until(lambda: cache.get(f"{DRIVE}/docs") is not None)

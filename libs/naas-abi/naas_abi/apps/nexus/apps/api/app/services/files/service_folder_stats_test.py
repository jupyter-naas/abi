"""A folder's size and file count (#1786 S3): one bounded listing, markers and
prepared archives left out, and every write drops the cached answer of the path it
wrote and of each ancestor."""

from __future__ import annotations

import io
import zipfile
from datetime import UTC, datetime

import pytest
from naas_abi.apps.nexus.apps.api.app.services.files.drives.utils.drive_roots import (
    EXPORTS_ROOT,
)
from naas_abi.apps.nexus.apps.api.app.services.files.files__schema import (
    FolderStats,
    FolderStatsLimits,
    NotFoundError,
)
from naas_abi.apps.nexus.apps.api.app.services.files.folder_stats.adapters.secondary.memory import (  # noqa: E501
    InMemoryFolderStatsCache,
)
from naas_abi.apps.nexus.apps.api.app.services.files.folder_stats.port import (
    path_and_ancestors,
)
from naas_abi.apps.nexus.apps.api.app.services.files.service import FilesService
from naas_abi.apps.nexus.apps.api.app.services.files.service_archive_test import (
    CountingStorage,
    storage,  # noqa: F401 - fixture
)

DRIVE = "naas_abi/workspace-drive/ws-1"
STATS = FolderStats(
    file_count=1, total_bytes=1, truncated=False, computed_at=datetime(2026, 1, 1, tzinfo=UTC)
)


def _service(storage, cache=None, max_objects: int = 10_000) -> FilesService:  # noqa: F811
    return FilesService(
        storage=storage,
        stats_cache=cache,
        stats_limits=FolderStatsLimits(max_objects=max_objects),
    )


def _seed(storage: CountingStorage, root: str = f"{DRIVE}/docs") -> None:  # noqa: F811
    for name, content in {
        "readme.md": b"# docs",  # 6
        "a/one.txt": b"one",  # 3
        "a/b/two.txt": b"two",  # 3
        ".manifest.json": b"{}",  # 2: a system file, counted as the archive holds it
    }.items():
        storage.inner.put_object(root, name, content)
    storage.inner.put_object(root, ".nexus_folder", b"")
    storage.inner.put_object(f"{root}/a", ".nexus_folder", b"")
    storage.inner.put_object(f"{root}/empty", ".nexus_folder", b"")


# -- the counts --------------------------------------------------------------------------


def test_a_folder_counts_its_files_and_bytes_without_markers(storage) -> None:  # noqa: F811
    _seed(storage)

    stats = _service(storage).folder_stats(f"{DRIVE}/docs")

    assert (stats.file_count, stats.total_bytes, stats.truncated) == (4, 14, False)
    assert stats.computed_at.tzinfo is not None


def test_one_listing_whatever_the_depth(storage) -> None:  # noqa: F811
    _seed(storage)
    storage.calls.clear()

    _service(storage).folder_stats(f"{DRIVE}/docs")

    assert storage.calls["list_objects_recursive_summaries"] == 1
    assert storage.calls["get_object_metadata"] == 0
    assert storage.list_calls == 2  # and one check that the folder exists


def test_prepared_archives_are_not_counted(storage) -> None:  # noqa: F811
    storage.inner.put_object(f"{EXPORTS_ROOT}/member", "job.zip", b"z" * 1000)
    storage.inner.put_object("naas_abi/platform-drive", "shared.md", b"12345")

    stats = _service(storage).folder_stats("naas_abi")

    assert (stats.file_count, stats.total_bytes) == (1, 5)


def test_an_empty_folder_is_zero(storage) -> None:  # noqa: F811
    storage.inner.put_object(f"{DRIVE}/empty", ".nexus_folder", b"")

    stats = _service(storage).folder_stats(f"{DRIVE}/empty")

    assert (stats.file_count, stats.total_bytes, stats.truncated) == (0, 0, False)


def test_past_the_cap_the_count_stops_and_says_so(storage) -> None:  # noqa: F811
    for index in range(30):
        storage.inner.put_object(f"{DRIVE}/many", f"f{index:02}.bin", b"xx")

    stats = _service(storage, max_objects=10).folder_stats(f"{DRIVE}/many")

    assert stats.truncated is True
    assert stats.file_count == 10  # "more than 10 files"
    assert stats.total_bytes == 20


def test_at_the_cap_the_count_is_exact(storage) -> None:  # noqa: F811
    for index in range(10):
        storage.inner.put_object(f"{DRIVE}/ten", f"f{index:02}.bin", b"x")

    stats = _service(storage, max_objects=10).folder_stats(f"{DRIVE}/ten")

    assert (stats.file_count, stats.truncated) == (10, False)


def test_markers_do_not_use_up_the_cap(storage) -> None:  # noqa: F811
    for index in range(10):
        storage.inner.put_object(f"{DRIVE}/deep/d{index}", ".nexus_folder", b"")
        storage.inner.put_object(f"{DRIVE}/deep/d{index}", "f.bin", b"x")

    stats = _service(storage, max_objects=10).folder_stats(f"{DRIVE}/deep")

    assert (stats.file_count, stats.truncated) == (10, False)


def test_a_missing_folder_is_not_found(storage) -> None:  # noqa: F811
    with pytest.raises(NotFoundError):
        _service(storage).folder_stats(f"{DRIVE}/nowhere")


def test_an_engine_without_sizes_is_listed_once_and_asked_each_size(storage) -> None:  # noqa: F811
    _seed(storage)
    storage.summaries_supported = False

    stats = _service(storage).folder_stats(f"{DRIVE}/docs")

    assert (stats.file_count, stats.total_bytes) == (4, 14)
    assert storage.calls["list_objects_recursive"] == 1


# -- each write drops the answers of its path and of every ancestor -------------------------


@pytest.fixture
def cached(storage):  # noqa: F811
    """A service whose cache holds an answer for every folder on the way to the drive."""
    _seed(storage)
    cache = InMemoryFolderStatsCache()
    for path in (*path_and_ancestors(f"{DRIVE}/docs/a/b"), f"{DRIVE}/other"):
        cache.put(path, STATS, ttl_seconds=300)
    return _service(storage, cache), cache


def _dropped(cache: InMemoryFolderStatsCache, path: str) -> None:
    for folder in path_and_ancestors(path):
        assert cache.get(folder) is None, folder
    assert cache.get(f"{DRIVE}/other") == STATS  # a sibling keeps its answer


def test_an_upload_drops_its_folder_and_ancestors(cached) -> None:
    service, cache = cached

    service.upload_file("new.txt", f"{DRIVE}/docs/a/b", b"new", "text/plain")

    _dropped(cache, f"{DRIVE}/docs/a/b/new.txt")


def test_creating_and_updating_a_file_drop_their_folder_and_ancestors(cached) -> None:
    service, cache = cached

    service.create_file(f"{DRIVE}/docs/a/b/created.md", "x")
    _dropped(cache, f"{DRIVE}/docs/a/b/created.md")

    cache.put(f"{DRIVE}/docs/a/b", STATS, ttl_seconds=300)
    service.update_file(f"{DRIVE}/docs/a/b/two.txt", "changed", "text/plain")
    _dropped(cache, f"{DRIVE}/docs/a/b/two.txt")


def test_a_new_folder_drops_its_parent_and_ancestors(cached) -> None:
    service, cache = cached

    service.create_folder(f"{DRIVE}/docs/a/b/sub")

    _dropped(cache, f"{DRIVE}/docs/a/b/sub")


def test_a_delete_drops_the_path_and_ancestors(cached) -> None:
    service, cache = cached

    service.delete_path(f"{DRIVE}/docs/a")

    _dropped(cache, f"{DRIVE}/docs/a")


def test_a_move_drops_both_places(cached, storage) -> None:  # noqa: F811
    service, cache = cached
    cache.put(f"{DRIVE}/other", STATS, ttl_seconds=300)
    storage.inner.put_object(f"{DRIVE}/other", ".nexus_folder", b"")

    service.rename(f"{DRIVE}/docs/a/b", f"{DRIVE}/other/b")

    for folder in path_and_ancestors(f"{DRIVE}/docs/a/b"):
        assert cache.get(folder) is None, folder
    assert cache.get(f"{DRIVE}/other") is None


def test_an_extract_drops_the_new_folder_and_ancestors(cached, storage) -> None:  # noqa: F811
    service, cache = cached
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr("inside.txt", "x")
    storage.inner.put_object(f"{DRIVE}/docs/a/b", "pack.zip", buffer.getvalue())

    extracted = service.extract_archive(f"{DRIVE}/docs/a/b/pack.zip")

    _dropped(cache, extracted.path)


def test_a_cache_that_fails_never_fails_a_write(storage) -> None:  # noqa: F811
    class Broken(InMemoryFolderStatsCache):
        def invalidate(self, paths) -> None:
            raise ConnectionError("redis is gone")

    service = _service(storage, Broken())

    info = service.upload_file("up.txt", DRIVE, b"x", "text/plain")

    assert info.path == f"{DRIVE}/up.txt"
    assert storage.inner.get_object(DRIVE, "up.txt") == b"x"

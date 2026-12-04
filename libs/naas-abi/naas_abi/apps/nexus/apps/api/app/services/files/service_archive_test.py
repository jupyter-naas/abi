"""A folder archive: planned with one listing and its limits checked before any
byte, then streamed as it is built, each object read in chunks (#1786)."""

from __future__ import annotations

import io
import os
import zipfile
from collections import Counter

import pytest
from naas_abi.apps.nexus.apps.api.app.services.files.files__schema import (
    ArchiveLimits,
    ArchiveStreamError,
    ArchiveTooLargeError,
    NotFoundError,
)
from naas_abi.apps.nexus.apps.api.app.services.files.service import FilesService
from naas_abi_core.services.object_storage.adapters.secondary.ObjectStorageSecondaryAdapterFS import (  # noqa: E501
    ObjectStorageSecondaryAdapterFS,
)
from naas_abi_core.services.object_storage.ObjectStoragePort import Exceptions
from naas_abi_core.services.object_storage.ObjectStorageService import ObjectStorageService

DRIVE = "naas_abi/platform-drive"


class CountingStorage:
    """The object storage service, counting what the Files service asks of it."""

    def __init__(self, inner: ObjectStorageService) -> None:
        self.inner = inner
        self.calls: Counter[str] = Counter()
        self.reads: list[str] = []
        self.fail_on: str | None = None
        self.summaries_supported = True

    def list_objects(self, prefix="", queue=None):
        self.calls["list_objects"] += 1
        return self.inner.list_objects(prefix, queue)

    def list_objects_recursive(self, prefix="", queue=None):
        self.calls["list_objects_recursive"] += 1
        return self.inner.list_objects_recursive(prefix, queue)

    def list_objects_recursive_summaries(self, prefix="", max_objects=None, max_bytes=None):
        self.calls["list_objects_recursive_summaries"] += 1
        if not self.summaries_supported:
            raise NotImplementedError("an older serving engine")
        return self.inner.list_objects_recursive_summaries(prefix, max_objects, max_bytes)

    def get_object_metadata(self, prefix, key):
        self.calls["get_object_metadata"] += 1
        return self.inner.get_object_metadata(prefix, key)

    def get_object(self, prefix, key):
        self.calls["get_object"] += 1
        self._read(prefix, key)
        return self.inner.get_object(prefix, key)

    def get_object_stream(self, prefix, key):
        self.calls["get_object_stream"] += 1
        self._read(prefix, key)
        return self.inner.get_object_stream(prefix, key)

    def _read(self, prefix, key):
        path = f"{prefix}/{key}"
        self.reads.append(path)
        if self.fail_on and path.endswith(self.fail_on):
            raise OSError("the backend went away")

    def __getattr__(self, name):
        return getattr(self.inner, name)

    @property
    def list_calls(self) -> int:
        return sum(count for name, count in self.calls.items() if name.startswith("list_"))


@pytest.fixture
def storage(tmp_path) -> CountingStorage:
    return CountingStorage(ObjectStorageService(ObjectStorageSecondaryAdapterFS(str(tmp_path))))


def _service(storage, **limits) -> FilesService:
    return FilesService(storage=storage, archive_limits=ArchiveLimits(**limits))


def _seed_tree(storage: CountingStorage, root: str = f"{DRIVE}/docs") -> dict[str, bytes]:
    files = {
        "readme.md": b"# docs",
        "a/one.txt": b"one",
        "a/b/two.txt": b"two",
        "a/b/c/three.txt": b"three",
        ".manifest.json": b"{}",
    }
    for name, content in files.items():
        storage.inner.put_object(root, name, content)
    # Folder markers stay out of the archive, as they always did.
    storage.inner.put_object(root, ".nexus_folder", b"")
    storage.inner.put_object(f"{root}/a", ".nexus_folder", b"")
    storage.inner.put_object(f"{root}/empty", ".nexus_folder", b"")
    return files


def _zip(service: FilesService, path: str) -> tuple[str, dict[str, bytes]]:
    plan = service.plan_folder_archive(path)
    data = b"".join(service.iter_folder_archive(plan))
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        assert zf.testzip() is None
        return plan.filename, {name: zf.read(name) for name in zf.namelist()}


def test_the_archive_holds_every_file_of_nested_folders(storage) -> None:
    files = _seed_tree(storage)

    filename, members = _zip(_service(storage), f"{DRIVE}/docs")

    assert filename == "docs.zip"
    assert members == files  # markers out, system files (.manifest.json) in, as before


def test_the_archive_of_an_empty_folder_is_an_empty_zip(storage) -> None:
    storage.inner.put_object(f"{DRIVE}/nothing", ".nexus_folder", b"")

    filename, members = _zip(_service(storage), f"{DRIVE}/nothing")

    assert filename == "nothing.zip"
    assert members == {}


def test_the_archive_of_a_drive_root(storage) -> None:
    storage.inner.put_object(DRIVE, "top.md", b"top")
    storage.inner.put_object(f"{DRIVE}/sub", "deep.md", b"deep")

    filename, members = _zip(_service(storage), DRIVE)

    assert filename == "platform-drive.zip"
    assert members == {"top.md": b"top", "sub/deep.md": b"deep"}


def test_the_archive_of_the_whole_store(storage) -> None:
    storage.inner.put_object(DRIVE, "top.md", b"top")

    filename, members = _zip(_service(storage), "")

    assert filename == "files.zip"
    assert members == {f"{DRIVE}/top.md": b"top"}


def test_a_missing_folder_is_not_found(storage) -> None:
    with pytest.raises(NotFoundError):
        _service(storage).plan_folder_archive(f"{DRIVE}/missing")


def test_planning_lists_the_tree_once_whatever_its_size(storage) -> None:
    for index in range(60):
        storage.inner.put_object(f"{DRIVE}/big/d{index % 7}/e{index % 3}", f"f{index}.txt", b"x")
    storage.calls.clear()

    plan = _service(storage).plan_folder_archive(f"{DRIVE}/big")

    assert plan.file_count == 60
    assert plan.total_bytes == 60
    # One check that the folder exists, one listing of the tree: not one per child.
    assert storage.list_calls <= 2
    assert storage.calls["list_objects_recursive_summaries"] == 1
    assert storage.calls["get_object_metadata"] == 0


def test_over_max_files_is_refused_before_any_byte(storage) -> None:
    for index in range(50):
        storage.inner.put_object(f"{DRIVE}/many", f"f{index:02}.txt", b"xy")
    storage.calls.clear()

    with pytest.raises(ArchiveTooLargeError) as refused:
        _service(storage, max_files=10, max_bytes=10_000).plan_folder_archive(f"{DRIVE}/many")

    error = refused.value
    assert (error.max_files, error.max_bytes) == (10, 10_000)
    assert error.truncated is True  # the listing stopped: "more than 10 files"
    assert 10 < error.file_count < 50
    assert error.total_bytes == 2 * error.file_count
    assert storage.calls["get_object"] == storage.calls["get_object_stream"] == 0


def test_over_max_bytes_is_refused_before_any_byte(storage) -> None:
    for index in range(20):
        storage.inner.put_object(f"{DRIVE}/heavy", f"f{index:02}.bin", b"x" * 100)

    with pytest.raises(ArchiveTooLargeError) as refused:
        _service(storage, max_files=1_000, max_bytes=550).plan_folder_archive(f"{DRIVE}/heavy")

    error = refused.value
    assert error.truncated is True
    assert error.total_bytes > 550
    assert error.file_count < 20
    assert "more than" in str(error)


def test_at_the_limits_the_archive_is_allowed(storage) -> None:
    for index in range(5):
        storage.inner.put_object(f"{DRIVE}/fits", f"f{index}.bin", b"x" * 10)

    plan = _service(storage, max_files=5, max_bytes=50).plan_folder_archive(f"{DRIVE}/fits")

    assert (plan.file_count, plan.total_bytes) == (5, 50)


def test_the_zip_streams_before_the_last_object_is_read(storage) -> None:
    for index in range(30):
        # Incompressible: 30 x 4 KiB fill more than one chunk of the zip.
        storage.inner.put_object(f"{DRIVE}/stream", f"f{index:02}.bin", os.urandom(4096))
    service = _service(storage)
    plan = service.plan_folder_archive(f"{DRIVE}/stream")

    chunks = service.iter_folder_archive(plan)
    first = next(chunks)

    assert first.startswith(b"PK")
    assert len(storage.reads) < 30
    rest = b"".join(chunks)
    assert len(storage.reads) == 30
    with zipfile.ZipFile(io.BytesIO(first + rest)) as zf:
        assert len(zf.namelist()) == 30


def test_an_object_larger_than_a_chunk_is_read_in_chunks(storage) -> None:
    big = bytes(range(256)) * (5 * FilesService.archive_chunk_size // 256 + 7)
    storage.inner.put_object(f"{DRIVE}/large", "big.bin", big)
    storage.inner.put_object(f"{DRIVE}/large", "small.txt", b"small")
    service = _service(storage)
    plan = service.plan_folder_archive(f"{DRIVE}/large")

    chunks = list(service.iter_folder_archive(plan))

    assert storage.calls["get_object_stream"] == 1  # the big one, never read whole
    assert storage.calls["get_object"] == 1  # the small one: one chunk at most
    assert max(len(chunk) for chunk in chunks) <= 2 * FilesService.archive_chunk_size
    with zipfile.ZipFile(io.BytesIO(b"".join(chunks))) as zf:
        assert zf.read("big.bin") == big
        assert zf.read("small.txt") == b"small"


def test_a_read_failure_ends_the_stream_and_is_logged_with_its_path(storage, caplog) -> None:
    for name in ("a.txt", "b.txt", "c.txt"):
        storage.inner.put_object(f"{DRIVE}/flaky", name, b"x")
    storage.fail_on = "b.txt"
    service = _service(storage)
    plan = service.plan_folder_archive(f"{DRIVE}/flaky")
    logged: list[str] = []
    from naas_abi.apps.nexus.apps.api.app.services.files import service as service_module

    handler = service_module.logger.add(lambda message: logged.append(str(message)))
    try:
        with pytest.raises(ArchiveStreamError) as failed:
            b"".join(service.iter_folder_archive(plan))
    finally:
        service_module.logger.remove(handler)

    assert "Traceback" not in str(failed.value)
    assert any(f"{DRIVE}/flaky/b.txt" in line for line in logged)


def test_an_object_deleted_since_the_listing_is_skipped(storage) -> None:
    for name in ("a.txt", "gone.txt", "c.txt"):
        storage.inner.put_object(f"{DRIVE}/race", name, b"x")
    service = _service(storage)
    plan = service.plan_folder_archive(f"{DRIVE}/race")
    storage.inner.delete_object(f"{DRIVE}/race", "gone.txt")

    data = b"".join(service.iter_folder_archive(plan))

    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        assert sorted(zf.namelist()) == ["a.txt", "c.txt"]


def test_an_engine_without_sizes_still_lists_once(storage) -> None:
    files = _seed_tree(storage)
    storage.summaries_supported = False
    storage.calls.clear()

    filename, members = _zip(_service(storage), f"{DRIVE}/docs")

    assert members == files
    assert storage.calls["list_objects_recursive"] == 1
    assert storage.list_calls <= 3


def test_the_fallback_listing_keeps_the_limits(storage) -> None:
    for index in range(20):
        storage.inner.put_object(f"{DRIVE}/many", f"f{index:02}.txt", b"x")
    storage.summaries_supported = False
    storage.calls.clear()

    with pytest.raises(ArchiveTooLargeError) as refused:
        _service(storage, max_files=5).plan_folder_archive(f"{DRIVE}/many")

    assert refused.value.truncated is True
    assert storage.calls["get_object_metadata"] <= 12  # stopped past the limit


def test_deleting_a_folder_lists_it_once(storage) -> None:
    _seed_tree(storage)
    storage.calls.clear()
    service = _service(storage)

    service.delete_path(f"{DRIVE}/docs")

    assert storage.calls["list_objects_recursive_summaries"] == 1
    assert storage.list_calls <= 2
    for name in ("readme.md", "a/b/two.txt", ".nexus_folder", "empty/.nexus_folder"):
        with pytest.raises(Exceptions.ObjectNotFound):
            storage.inner.get_object(f"{DRIVE}/docs", name)


def test_renaming_a_folder_moves_every_file_and_marker(storage) -> None:
    files = _seed_tree(storage)
    service = _service(storage)

    service.rename(f"{DRIVE}/docs", f"{DRIVE}/moved")

    for name, content in files.items():
        assert storage.inner.get_object(f"{DRIVE}/moved", name) == content
    for folder in ("", "/a", "/empty"):
        assert storage.inner.get_object(f"{DRIVE}/moved{folder}", ".nexus_folder") == b""
    _, members = _zip(service, f"{DRIVE}/moved")
    assert members == files


def test_small_files_slow_to_read_still_stream_steadily(storage, monkeypatch) -> None:
    """Compressible files that each take a while to read (a remote store) fill a
    chunk slowly: what is ready leaves anyway, so the body is never silent."""
    for index in range(10):
        storage.inner.put_object(f"{DRIVE}/slow", f"f{index}.txt", b"x" * 100)
    service = _service(storage)
    monkeypatch.setattr(service, "archive_flush_seconds", 0.0)
    plan = service.plan_folder_archive(f"{DRIVE}/slow")

    chunks = service.iter_folder_archive(plan)
    first = next(chunks)

    assert first.startswith(b"PK")
    assert len(storage.reads) <= 2
    assert len(list(chunks)) >= 5

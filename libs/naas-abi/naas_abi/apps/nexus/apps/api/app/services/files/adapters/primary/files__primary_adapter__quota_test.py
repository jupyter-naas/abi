"""A folder archive holds at most ``archive_max_bytes`` of files, and a workspace's
files at most ``workspace_storage_bytes`` (#904, Bn12).

The real router over a real IAM and a filesystem object storage (the harness of
``files__primary_adapter__iam_test.py``).
"""

# ruff: noqa: F811 - the storage fixture is imported, and named by the tests
from __future__ import annotations

import io
import zipfile

import pytest
from naas_abi.apps.nexus.apps.api.app.core import config
from naas_abi.apps.nexus.apps.api.app.services.files import storage_quota
from naas_abi.apps.nexus.apps.api.app.services.files.adapters.primary.files__primary_adapter__iam_test import (  # noqa: E501
    WS1,
    _client_factory,
    storage,  # noqa: F401 - fixture
    ws,
)
from naas_abi.apps.nexus.apps.api.app.services.files.files__schema import ArchiveTooLargeError
from naas_abi.apps.nexus.apps.api.app.services.files.service import FilesService
from naas_abi.apps.nexus.usage_limits_config import UsageLimitsConfig


@pytest.fixture
def client(team, storage):
    return _client_factory(storage)


@pytest.fixture(autouse=True)
def fresh_usage(monkeypatch):
    monkeypatch.setattr(storage_quota, "USAGE", storage_quota.DriveUsage())


def _quota(monkeypatch, value: int) -> None:
    monkeypatch.setattr(
        config.settings, "usage_limits", UsageLimitsConfig(workspace_storage_bytes=value)
    )


def _upload(http, name: str, size: int, workspace: str = "ws-1"):
    return http.post(
        "/api/files/upload",
        data={"path": "", "workspace_id": workspace},
        files={"file": (name, b"x" * size, "application/octet-stream")},
    )


def test_an_archive_past_its_byte_cap_is_refused_before_it_is_built(storage, monkeypatch) -> None:
    storage.put_object(f"{WS1}/big", "one.bin", b"x" * 600)
    storage.put_object(f"{WS1}/big", "two.bin", b"x" * 600)
    files = FilesService(storage=storage)
    read: list[str] = []
    real = FilesService._open_object_chunks
    monkeypatch.setattr(
        FilesService,
        "_open_object_chunks",
        lambda self, entry: read.append(entry.path) or real(self, entry),
    )

    # The configured cap (``usage_limits.archive_max_bytes``) lowers the limit.
    with pytest.raises(ArchiveTooLargeError) as refused:
        files.stream_folder_archive(f"{WS1}/big", max_bytes=1000)

    assert refused.value.max_bytes == 1000
    assert read == []
    _name, chunks = files.stream_folder_archive(f"{WS1}/big", max_bytes=2000)
    assert zipfile.ZipFile(io.BytesIO(b"".join(chunks))).namelist() == ["one.bin", "two.bin"]


@pytest.mark.asyncio
async def test_the_archive_route_answers_413_past_the_configured_cap(client, monkeypatch) -> None:
    monkeypatch.setattr(config.settings, "usage_limits", UsageLimitsConfig(archive_max_bytes=3))
    async with client("member") as http:
        refused = await http.get("/api/files/archive/", params=ws())
    # readme.md (5 bytes) and docs/a.txt (1 byte): 6 > 3.
    assert refused.status_code == 413


@pytest.mark.asyncio
async def test_an_upload_past_the_workspace_quota_is_refused(client, storage, monkeypatch) -> None:
    # The drive holds 6 bytes (readme.md, docs/a.txt).
    _quota(monkeypatch, 100)
    async with client("member") as http:
        assert (await _upload(http, "fits.bin", 90)).status_code == 200
        refused = await _upload(http, "over.bin", 10)
        assert refused.status_code == 413
        assert "quota" in refused.json()["detail"]
        # Another workspace, and a person's own files, have room of their own.
        mine = await http.post(
            "/api/files/upload",
            data={"path": "", "scope": "my_drive"},
            files={"file": ("mine.bin", b"x" * 50, "application/octet-stream")},
        )
        assert mine.status_code == 200, mine.text


@pytest.mark.asyncio
async def test_writing_a_file_past_the_workspace_quota_is_refused(client, monkeypatch) -> None:
    _quota(monkeypatch, 20)
    async with client("member") as http:
        created = await http.post(
            "/api/files/", json={"path": "new.md", "content": "x" * 30, "workspace_id": "ws-1"}
        )
        updated = await http.put(
            "/api/files/readme.md", params=ws(), json={"path": "readme.md", "content": "x" * 30}
        )
    assert created.status_code == 413
    assert updated.status_code == 413


@pytest.mark.asyncio
async def test_extracting_past_the_workspace_quota_is_refused(client, storage, monkeypatch) -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("inside.txt", "y" * 40)
    storage.put_object(WS1, "pack.zip", buffer.getvalue())
    _quota(monkeypatch, len(buffer.getvalue()) + 10)
    async with client("member") as http:
        refused = await http.post("/api/files/extract/pack.zip", params=ws())
    assert refused.status_code == 413


def test_the_drive_usage_is_walked_at_most_once_a_window(storage) -> None:
    files = FilesService(storage=storage)
    clock = [0.0]
    usage = storage_quota.DriveUsage(ttl_seconds=60, clock=lambda: clock[0])
    walks: list[str] = []
    real = files.total_bytes
    files.total_bytes = lambda root: walks.append(root) or real(root)  # type: ignore[method-assign]

    assert usage.used(files, WS1) == 6
    usage.add(WS1, 10)
    assert usage.used(files, WS1) == 16
    clock[0] = 61
    assert usage.used(files, WS1) == 6  # walked again: what was written is in the walk
    assert walks == [WS1, WS1]


# -- review of #923 ------------------------------------------------------------------


def _zip(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return buffer.getvalue()


@pytest.mark.asyncio
async def test_an_extraction_is_charged_what_it_will_write_not_the_archive(
    client, storage, monkeypatch
) -> None:
    # 2 MB of zeros compress to a few KB: the quota must see the 2 MB.
    packed = _zip({"zeros.bin": b"\0" * (2 * 1024 * 1024)})
    storage.put_object(WS1, "bomb.zip", packed)
    _quota(monkeypatch, 6 + len(packed) + 100 * 1024)
    async with client("member") as http:
        refused = await http.post("/api/files/extract/bomb.zip", params=ws())
    assert refused.status_code == 413
    assert "quota" in refused.json()["detail"]
    assert not any(entry.rstrip("/").endswith("/bomb") for entry in storage.list_objects(WS1))


@pytest.mark.asyncio
async def test_an_extraction_within_the_quota_runs_and_counts(client, storage, monkeypatch) -> None:
    packed = _zip({"a.txt": b"a" * 1000})
    storage.put_object(WS1, "small.zip", packed)
    _quota(monkeypatch, 10 * 1024 * 1024)
    async with client("member") as http:
        assert (await http.post("/api/files/extract/small.zip", params=ws())).status_code == 200
    files = FilesService(storage=storage)
    # The walk taken before, and the 1000 bytes the extraction added.
    assert storage_quota.USAGE.used(files, WS1) == 6 + len(packed) + 1000


@pytest.mark.asyncio
async def test_an_overwrite_is_charged_only_what_it_adds(client, storage, monkeypatch) -> None:
    storage.put_object(WS1, "big.md", b"x" * 50)
    _quota(monkeypatch, 60)  # the drive holds 56 bytes
    async with client("member") as http:
        smaller = await http.put(
            "/api/files/big.md", params=ws(), json={"path": "big.md", "content": "x" * 10}
        )
        same = await http.post(
            "/api/files/upload",
            data={"path": "", "workspace_id": "ws-1"},
            files={"file": ("big.md", b"y" * 12, "text/markdown")},
        )
        grows = await http.put(
            "/api/files/big.md", params=ws(), json={"path": "big.md", "content": "x" * 70}
        )
    assert smaller.status_code == 200
    assert same.status_code == 200
    assert grows.status_code == 413


@pytest.mark.asyncio
async def test_the_quota_walk_runs_off_the_event_loop(client, storage, monkeypatch) -> None:
    import threading

    loop_thread = threading.get_ident()
    walked_in: list[int] = []
    real = FilesService.total_bytes

    def spy(self, path: str) -> int:
        walked_in.append(threading.get_ident())
        return real(self, path)

    monkeypatch.setattr(FilesService, "total_bytes", spy)
    _quota(monkeypatch, 10_000)
    async with client("member") as http:
        assert (await _upload(http, "a.bin", 10)).status_code == 200
    assert walked_in and loop_thread not in walked_in


@pytest.mark.asyncio
async def test_an_archive_that_grows_past_its_cap_answers_413(client, storage, monkeypatch) -> None:
    # The sizes add up within the cap, the bytes read do not: still a 413, never a
    # 200 that breaks off.
    monkeypatch.setattr(config.settings, "usage_limits", UsageLimitsConfig(archive_max_bytes=3))
    monkeypatch.setattr(FilesService, "_size_or_zero", lambda self, path: 0)
    async with client("member") as http:
        refused = await http.get("/api/files/archive/", params=ws())
    assert refused.status_code == 413

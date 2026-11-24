"""A folder archive holds at most ``archive_max_bytes`` of files, and a workspace's
files at most ``workspace_storage_bytes`` (#904, Bn12).

The real router over a real IAM and a filesystem object storage (the harness of
``files__primary_adapter__iam_test.py``).
"""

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
def client(team, storage):  # noqa: F811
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


def test_an_archive_past_its_byte_cap_is_refused_before_it_is_built(storage, monkeypatch) -> None:  # noqa: F811
    storage.put_object(f"{WS1}/big", "one.bin", b"x" * 600)
    storage.put_object(f"{WS1}/big", "two.bin", b"x" * 600)
    files = FilesService(storage=storage)
    files.max_archive_bytes = 1000
    read: list[str] = []
    real = FilesService._read_bytes
    monkeypatch.setattr(
        FilesService, "_read_bytes", lambda self, path: read.append(path) or real(self, path)
    )

    with pytest.raises(ArchiveTooLargeError) as refused:
        files.stream_folder_archive(f"{WS1}/big")

    assert "1200 bytes" in str(refused.value)
    assert read == []
    files.max_archive_bytes = 2000
    _name, chunks = files.stream_folder_archive(f"{WS1}/big")
    assert zipfile.ZipFile(io.BytesIO(b"".join(chunks))).namelist() == ["one.bin", "two.bin"]


@pytest.mark.asyncio
async def test_the_archive_route_answers_413_past_the_configured_cap(client, monkeypatch) -> None:
    monkeypatch.setattr(config.settings, "usage_limits", UsageLimitsConfig(archive_max_bytes=3))
    async with client("member") as http:
        refused = await http.get("/api/files/archive/", params=ws())
    # readme.md (5 bytes) and docs/a.txt (1 byte): 6 > 3.
    assert refused.status_code == 413


@pytest.mark.asyncio
async def test_an_upload_past_the_workspace_quota_is_refused(client, storage, monkeypatch) -> None:  # noqa: F811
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
async def test_extracting_past_the_workspace_quota_is_refused(client, storage, monkeypatch) -> None:  # noqa: F811
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("inside.txt", "y" * 40)
    storage.put_object(WS1, "pack.zip", buffer.getvalue())
    _quota(monkeypatch, len(buffer.getvalue()) + 10)
    async with client("member") as http:
        refused = await http.post("/api/files/extract/pack.zip", params=ws())
    assert refused.status_code == 413


def test_the_drive_usage_is_walked_at_most_once_a_window(storage) -> None:  # noqa: F811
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

"""``/api/files/archives``: a folder archive prepared in the background, asked for
with the rights of a folder download, built by the worker, listed, cancelled and
downloaded by its owner alone (#1786 S2).

The real router over a real IAM and a filesystem object storage (the harness of
``files__primary_adapter__iam_test.py``), the jobs in memory, the worker running.
"""

from __future__ import annotations

import asyncio
import io
import zipfile
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from naas_abi.apps.nexus.apps.api.app.services.files.adapters.primary.files__primary_adapter__iam_test import (  # noqa: E501
    WS1,
    _client_factory,
    storage,  # noqa: F401 - fixture
)
from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.adapters.secondary.in_process_runner import (  # noqa: E501
    InProcessArchiveRunner,
)
from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.adapters.secondary.memory import (  # noqa: E501
    InMemoryArchiveJobStore,
)
from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.adapters.secondary.object_storage_exports import (  # noqa: E501
    ObjectStorageArchiveExports,
)
from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.port import READY, ArchiveJob
from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.runtime import (
    use_archive_jobs,
)
from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.service import (
    ArchiveJobService,
    PreparedArchiveSettings,
)
from naas_abi.apps.nexus.apps.api.app.services.files.files__schema import ArchiveLimits
from naas_abi.apps.nexus.apps.api.app.services.files.service import FilesService


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 4, 9, 0, 0)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest_asyncio.fixture
async def jobs(storage, clock):  # noqa: F811
    for index in range(3):
        storage.put_object(f"{WS1}/docs/deep", f"f{index}.txt", b"x" * 10)
    service = ArchiveJobService(
        InMemoryArchiveJobStore(),
        ObjectStorageArchiveExports(storage),
        FilesService(
            storage=storage,
            archive_limits=ArchiveLimits(max_files=10, max_bytes=1000, prepared=True),
        ),
        PreparedArchiveSettings(max_per_user=2),
        clock=clock,
    )
    runner = InProcessArchiveRunner(service, poll_seconds=0.05)
    await runner.start()
    with use_archive_jobs(service):
        yield service
    await runner.stop()


@pytest.fixture
def client(team, storage, jobs):  # noqa: F811
    return _client_factory(storage)


def ask(path: str = "docs", **extra) -> dict:
    return {"path": path, "workspace_id": "ws-1", "scope": "workspace", **extra}


async def _ready(http, job_id: str) -> dict:
    for _ in range(500):
        found = (await http.get(f"/api/files/archives/{job_id}")).json()
        if found["status"] not in ("pending", "running"):
            return found
        await asyncio.sleep(0.01)
    raise AssertionError("never built")


@pytest.mark.asyncio
async def test_a_reader_prepares_a_folder_and_downloads_its_zip(client) -> None:
    async with client("viewer") as http:
        asked = await http.post("/api/files/archives", json=ask())
        assert asked.status_code == 202
        job = asked.json()
        assert (job["status"], job["filename"], job["file_count"]) == ("pending", "docs.zip", 4)
        assert job["total_bytes"] == 31
        assert job["path"] == f"{WS1}/docs"

        done = await _ready(http, job["id"])
        assert done["status"] == READY
        assert (done["done_files"], done["done_bytes"]) == (4, 31)
        assert done["archive_bytes"] > 0
        expires = datetime.fromisoformat(done["expires_at"])
        assert expires.tzinfo is not None  # UTC, said so
        assert expires - datetime.fromisoformat(done["finished_at"]) == timedelta(hours=24)

        listed = (await http.get("/api/files/archives")).json()["archives"]
        assert [a["id"] for a in listed] == [job["id"]]

        zipped = await http.get(f"/api/files/archives/{job['id']}/download")
        assert zipped.status_code == 200
        assert zipped.headers["content-type"] == "application/zip"
        assert 'filename="docs.zip"' in zipped.headers["content-disposition"]
        assert int(zipped.headers["content-length"]) == done["archive_bytes"]
        with zipfile.ZipFile(io.BytesIO(zipped.content)) as archive:
            assert sorted(archive.namelist()) == [
                "a.txt",
                "deep/f0.txt",
                "deep/f1.txt",
                "deep/f2.txt",
            ]


@pytest.mark.asyncio
async def test_a_person_who_cannot_read_the_folder_cannot_prepare_it(client) -> None:
    async with client("stranger") as http:
        refused = await http.post("/api/files/archives", json=ask())
        assert refused.status_code in (403, 404)
        mine = await http.post("/api/files/archives", json=ask(workspace_id="ws-2"))
        assert mine.status_code in (403, 404)
        assert (await http.get("/api/files/archives")).json() == {"archives": []}


@pytest.mark.asyncio
async def test_a_folder_with_a_hidden_file_is_not_prepared(client, team) -> None:
    """A prepared archive holds every file below the folder: one a policy hides from
    the caller keeps it from being prepared (403); the direct download leaves that
    file out (#904, B2)."""
    team.deny(
        "member",
        ["nexus:GetFile"],
        ["${scope}/nexus:file/workspace/docs/deep/f0.txt"],
        team.workspace("org-1", "ws-1"),
    )
    async with client("member") as http:
        refused = await http.post("/api/files/archives", json=ask())
        assert refused.status_code == 403, refused.text
        assert (await http.get("/api/files/archives")).json() == {"archives": []}
        direct = await http.get("/api/files/archive/docs", params={"workspace_id": "ws-1"})
        assert direct.status_code == 200
        with zipfile.ZipFile(io.BytesIO(direct.content)) as archive:
            assert "deep/f0.txt" not in archive.namelist()
            assert "deep/f1.txt" in archive.namelist()
    async with client("viewer") as http:
        assert (await http.post("/api/files/archives", json=ask())).status_code == 202


@pytest.mark.asyncio
async def test_another_persons_archive_is_not_found(client) -> None:
    async with client("member") as http:
        job = (await http.post("/api/files/archives", json=ask())).json()
        await _ready(http, job["id"])
    async with client("viewer") as http:
        assert (await http.get("/api/files/archives")).json() == {"archives": []}
        for request in (
            http.get(f"/api/files/archives/{job['id']}"),
            http.get(f"/api/files/archives/{job['id']}/download"),
            http.delete(f"/api/files/archives/{job['id']}"),
        ):
            assert (await request).status_code == 404
    async with client("member") as http:
        assert (await http.get(f"/api/files/archives/{job['id']}")).status_code == 200


@pytest.mark.asyncio
async def test_the_download_checks_the_folder_again(client, jobs, storage) -> None:  # noqa: F811
    """Rights change: an archive asked for while its owner could read the folder is
    not handed over once they no longer can."""
    now = jobs.now()
    job = ArchiveJob(
        id="kept",
        user_id="stranger",
        workspace_id="ws-1",
        scope="workspace",
        path=f"{WS1}/docs",
        filename="docs.zip",
        status=READY,
        file_count=1,
        total_bytes=1,
        done_files=1,
        done_bytes=1,
        created_at=now,
        updated_at=now,
        storage_key=jobs.exports.key_for("stranger", "kept"),
        expires_at=now + timedelta(hours=1),
    )
    jobs.exports.write(job.storage_key, iter([b"PK..."]))
    await jobs.store.create(job)
    async with client("stranger") as http:
        assert (await http.get("/api/files/archives/kept")).status_code == 200
        refused = await http.get("/api/files/archives/kept/download")
        assert refused.status_code in (403, 404)
        assert refused.headers["content-type"] == "application/json"


@pytest.mark.asyncio
async def test_past_the_prepared_limits_is_the_413_of_a_folder_download(client, storage) -> None:  # noqa: F811
    for index in range(20):
        storage.put_object(f"{WS1}/big", f"f{index:02}.bin", b"x")
    async with client("member") as http:
        refused = await http.post("/api/files/archives", json=ask("big"))
    assert refused.status_code == 413
    body = refused.json()
    assert (body["code"], body["prepared"], body["max_files"]) == ("archive_too_large", True, 10)
    assert body["detail"].startswith("This folder is too large to prepare as an archive")


@pytest.mark.asyncio
async def test_a_third_archive_in_flight_is_a_429(client, storage) -> None:  # noqa: F811
    # Hold the builds: the reads of the folder wait.
    gate = asyncio.Event()
    read = storage.get_object

    def held(prefix, key):
        if "/docs" in prefix:
            asyncio.run_coroutine_threadsafe(gate.wait(), loop).result(10)
        return read(prefix, key)

    loop = asyncio.get_running_loop()
    storage.get_object = held
    try:
        async with client("member") as http:
            for _ in range(2):
                assert (await http.post("/api/files/archives", json=ask())).status_code == 202
            busy = await http.post("/api/files/archives", json=ask())
            assert busy.status_code == 429
            assert busy.headers["retry-after"] == "10"
            body = busy.json()
            assert (body["code"], body["scope"], body["max_per_user"]) == (
                "archive_busy",
                "user",
                2,
            )
            assert "2 archives being prepared" in body["detail"]
        async with client("viewer") as http:  # another person is not held back
            assert (await http.post("/api/files/archives", json=ask())).status_code == 202
    finally:
        gate.set()


@pytest.mark.asyncio
async def test_cancel_then_remove(client, jobs, storage) -> None:  # noqa: F811
    async with client("member") as http:
        job = (await http.post("/api/files/archives", json=ask())).json()
        done = await _ready(http, job["id"])
        assert done["status"] == READY
        assert (await http.delete(f"/api/files/archives/{job['id']}")).status_code == 204
        assert (await http.get(f"/api/files/archives/{job['id']}")).status_code == 404
        assert (await http.get("/api/files/archives")).json() == {"archives": []}
    assert storage.list_objects_recursive(jobs.exports.root) == []


@pytest.mark.asyncio
async def test_an_expired_archive_is_a_410(client, clock) -> None:
    async with client("member") as http:
        job = (await http.post("/api/files/archives", json=ask())).json()
        await _ready(http, job["id"])
        clock.now += timedelta(hours=25)
        gone = await http.get(f"/api/files/archives/{job['id']}/download")
        assert gone.status_code == 410
        assert gone.json()["code"] == "archive_expired"
        assert (await http.get("/api/files/archives")).json() == {"archives": []}


@pytest.mark.asyncio
async def test_a_job_waiting_is_answered_409(client, jobs) -> None:
    now = jobs.now()
    await jobs.store.create(
        ArchiveJob(
            id="later",
            user_id="member",
            workspace_id="ws-1",
            scope="workspace",
            path=f"{WS1}/docs",
            filename="docs.zip",
            status="running",
            file_count=1,
            total_bytes=1,
            done_files=0,
            done_bytes=0,
            created_at=now,
            updated_at=now,
            storage_key=jobs.exports.key_for("member", "later"),
        )
    )
    async with client("member") as http:
        early = await http.get("/api/files/archives/later/download")
    assert early.status_code == 409
    assert early.json()["code"] == "archive_not_ready"
    assert early.json()["status"] == "running"


def test_times_are_answered_in_utc() -> None:
    from naas_abi.apps.nexus.apps.api.app.services.files.adapters.primary.files__primary_adapter__archive_jobs import (  # noqa: E501
        _utc,
    )

    assert _utc(datetime(2026, 12, 4, 9)) == datetime(2026, 12, 4, 9, tzinfo=UTC)
    assert _utc(None) is None

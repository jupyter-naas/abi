"""``GET /api/files/stats/{path}`` and ``POST /api/files/stats``: a folder's size and
file count, decided by IAM as a read of the folder, each path of a batch on its own,
cached, and computed with no database session held and the event loop free (#1786 S3).

The real router over a real IAM and a filesystem object storage (the harness of
``files__primary_adapter__iam_test.py``).
"""

from __future__ import annotations

import asyncio
import threading
import time
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from naas_abi.apps.nexus.apps.api.app.services.exceptions import (
    register_service_exception_handlers,
)
from naas_abi.apps.nexus.apps.api.app.services.files.adapters.primary import (
    files__primary_adapter__FastAPI as files_api,
)
from naas_abi.apps.nexus.apps.api.app.services.files.adapters.primary.files__primary_adapter__archive_test import (  # noqa: E501
    _calls,
)
from naas_abi.apps.nexus.apps.api.app.services.files.adapters.primary.files__primary_adapter__dependencies import (  # noqa: E501
    get_files_service,
)
from naas_abi.apps.nexus.apps.api.app.services.files.adapters.primary.files__primary_adapter__iam_test import (  # noqa: E501
    WS1,
    _platform_grant,
    storage,  # noqa: F401 - fixture
    ws,
)
from naas_abi.apps.nexus.apps.api.app.services.files.adapters.primary.files__primary_adapter__stats import (  # noqa: E501
    MAX_BATCH_PATHS,
)
from naas_abi.apps.nexus.apps.api.app.services.files.folder_stats.adapters.secondary.memory import (  # noqa: E501
    InMemoryFolderStatsCache,
)
from naas_abi.apps.nexus.apps.api.app.services.files.folder_stats.runtime import (
    folder_stats_service,
)
from naas_abi.apps.nexus.apps.api.app.services.files.folder_stats.service import (
    FolderStatsService,
)
from naas_abi.apps.nexus.apps.api.app.services.files.service import FilesService

PLATFORM = "naas_abi/platform-drive"


@pytest.fixture
def stats() -> FolderStatsService:
    return FolderStatsService(InMemoryFolderStatsCache(), ttl_seconds=300, max_concurrent=4)


def _client_factory(storage, stats: FolderStatsService):  # noqa: F811
    app = FastAPI()
    register_service_exception_handlers(app)
    app.include_router(files_api.router, prefix="/api/files")
    user = {"id": "member"}

    def current_user():
        return SimpleNamespace(id=user["id"])

    app.dependency_overrides[files_api.get_current_user_required] = current_user
    app.dependency_overrides[files_api.get_current_user_released] = current_user
    app.dependency_overrides[get_files_service] = lambda: FilesService(
        storage=storage, stats_cache=stats.cache
    )
    app.dependency_overrides[folder_stats_service] = lambda: stats

    def as_(user_id: str) -> AsyncClient:
        user["id"] = user_id
        return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")

    return as_


@pytest.fixture
def client(team, storage, stats):  # noqa: F811
    return _client_factory(storage, stats)


# -- one folder --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_viewer_reads_a_folders_size(client, storage) -> None:  # noqa: F811
    storage.put_object(f"{WS1}/docs", "b.txt", b"bbbb")
    storage.put_object(f"{WS1}/docs", ".nexus_folder", b"")

    async with client("viewer") as http:
        response = await http.get("/api/files/stats/docs", params=ws())

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"path", "file_count", "total_bytes", "truncated", "computed_at"}
    assert (body["path"], body["file_count"], body["total_bytes"]) == ("docs", 2, 5)
    assert body["truncated"] is False


@pytest.mark.asyncio
async def test_the_root_of_a_view_has_a_size(client) -> None:
    async with client("member") as http:
        response = await http.get("/api/files/stats/", params=ws())

    assert response.status_code == 200
    assert response.json()["file_count"] == 2  # readme.md and docs/a.txt


@pytest.mark.asyncio
async def test_iam_decides_the_size_as_a_read(client) -> None:
    async with client("stranger") as http:
        assert (await http.get("/api/files/stats/docs", params=ws())).status_code == 403
    async with client("owner") as http:
        platform = {"scope": "platform_drive"}
        assert (await http.get("/api/files/stats/", params=platform)).status_code == 403
        system = {"scope": "system_drive", "workspace_id": "ws-1"}
        assert (await http.get("/api/files/stats/", params=system)).status_code == 403


@pytest.mark.asyncio
async def test_a_missing_folder_is_404(client) -> None:
    async with client("member") as http:
        response = await http.get("/api/files/stats/nowhere", params=ws())

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_a_second_ask_is_answered_from_the_cache(client, storage) -> None:  # noqa: F811
    async with client("member") as http:
        first = await http.get("/api/files/stats/docs", params=ws())
        listed = 0
        real = storage.list_objects_recursive_summaries

        def spy(*args, **kwargs):
            nonlocal listed
            listed += 1
            return real(*args, **kwargs)

        storage.list_objects_recursive_summaries = spy
        again = await http.get("/api/files/stats/docs", params=ws())
        fresh = await http.get("/api/files/stats/docs", params=ws(refresh="true"))

    assert again.json() == first.json()
    assert fresh.status_code == 200
    assert fresh.json()["file_count"] == first.json()["file_count"]
    assert listed == 1  # the refresh only


@pytest.mark.asyncio
async def test_an_upload_through_the_api_drops_the_cached_size(client) -> None:
    async with client("member") as http:
        before = await http.get("/api/files/stats/docs", params=ws())
        upload = await http.post(
            "/api/files/upload",
            data={"path": "docs/sub", "workspace_id": "ws-1"},
            files={"file": ("up.txt", b"xyz", "text/plain")},
        )
        after = await http.get("/api/files/stats/docs", params=ws())
        deleted = await http.delete("/api/files/docs/sub/up.txt", params=ws())
        last = await http.get("/api/files/stats/docs", params=ws())

    assert upload.status_code == 200
    assert deleted.status_code == 200
    assert (before.json()["file_count"], after.json()["file_count"]) == (1, 2)
    assert last.json()["file_count"] == 1


# -- a batch -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_batch_answers_each_path(client, storage) -> None:  # noqa: F811
    storage.put_object(f"{WS1}/more", "m.txt", b"mm")
    body = {"paths": ["docs", "more", "nowhere"], "workspace_id": "ws-1"}

    async with client("viewer") as http:
        response = await http.post("/api/files/stats", json=body)

    assert response.status_code == 200
    results = {item["path"]: item for item in response.json()["results"]}
    assert list(results) == ["docs", "more", "nowhere"]
    assert results["docs"]["stats"]["file_count"] == 1
    assert results["more"]["stats"]["total_bytes"] == 2
    assert results["docs"]["error"] is None
    assert results["nowhere"]["stats"] is None
    assert results["nowhere"]["error"]["status"] == 404


@pytest.mark.asyncio
async def test_a_denied_path_fails_alone_and_leaks_nothing(client, team, storage) -> None:  # noqa: F811
    storage.put_object(f"{PLATFORM}/open", "a.txt", b"aa")
    storage.put_object(f"{PLATFORM}/secret", "s.txt", b"ssss")
    _platform_grant(
        team,
        "viewer",
        ["nexus:GetPlatformFile"],
        ["abi:nexus:platform_file/platform/open", "abi:nexus:platform_file/platform/open/*"],
    )
    body = {"paths": ["open", "secret"], "scope": "platform_drive", "workspace_id": "ws-1"}

    async with client("viewer") as http:
        response = await http.post("/api/files/stats", json=body)

    assert response.status_code == 200
    results = {item["path"]: item for item in response.json()["results"]}
    assert results["open"]["stats"]["file_count"] == 1
    assert results["secret"]["stats"] is None
    assert results["secret"]["error"]["status"] == 403
    assert set(results["secret"]["error"]) == {"status", "detail"}  # nothing of its size


@pytest.mark.asyncio
async def test_a_batch_is_refused_whole_to_a_stranger_path_by_path(client) -> None:
    async with client("stranger") as http:
        response = await http.post(
            "/api/files/stats", json={"paths": ["docs"], "workspace_id": "ws-1"}
        )

    assert response.status_code == 200
    assert response.json()["results"][0]["error"]["status"] == 403


@pytest.mark.asyncio
async def test_a_batch_holds_at_most_20_paths_and_one_at_least(client) -> None:
    assert MAX_BATCH_PATHS == 20
    async with client("member") as http:
        too_many = {"paths": [f"p{i}" for i in range(21)], "workspace_id": "ws-1"}
        assert (await http.post("/api/files/stats", json=too_many)).status_code == 422
        none = {"paths": [], "workspace_id": "ws-1"}
        assert (await http.post("/api/files/stats", json=none)).status_code == 422


@pytest.mark.asyncio
async def test_a_batch_lists_one_folder_asked_twice_once(client, storage) -> None:  # noqa: F811
    listed = 0
    real = storage.list_objects_recursive_summaries

    def spy(*args, **kwargs):
        nonlocal listed
        listed += 1
        return real(*args, **kwargs)

    storage.list_objects_recursive_summaries = spy
    async with client("member") as http:
        response = await http.post(
            "/api/files/stats", json={"paths": ["docs", "docs/"], "workspace_id": "ws-1"}
        )

    assert [item["stats"]["file_count"] for item in response.json()["results"]] == [1, 1]
    assert listed == 1


# -- the load on the API -------------------------------------------------------------------


def test_the_stats_routes_hold_no_request_database_session() -> None:
    routes = [r for r in files_api.router.routes if getattr(r, "path", "").startswith("/stats")]
    assert {(r.path, tuple(r.methods)) for r in routes} == {
        ("/stats/{path:path}", ("GET",)),
        ("/stats", ("POST",)),
    }
    for route in routes:
        calls = _calls(route.dependant)
        assert get_db not in calls
        assert files_api.get_current_user_required not in calls
        assert files_api.get_current_user_released in calls


@pytest.mark.asyncio
async def test_a_slow_listing_leaves_the_event_loop_free(client, storage) -> None:  # noqa: F811
    real = storage.list_objects_recursive_summaries
    loop_thread = threading.get_ident()
    seen: dict[str, int] = {}

    def slow(prefix="", max_objects=None, max_bytes=None):
        seen["thread"] = threading.get_ident()
        time.sleep(1.0)
        return real(prefix, max_objects, max_bytes)

    storage.list_objects_recursive_summaries = slow

    async with client("member") as http:
        sizing = asyncio.create_task(http.get("/api/files/stats/docs", params=ws()))
        await asyncio.sleep(0.2)
        started = time.monotonic()
        listing = await http.get("/api/files/", params=ws())
        probe_took = time.monotonic() - started
        assert (await sizing).status_code == 200

    assert listing.status_code == 200
    assert probe_took < 0.5
    assert seen["thread"] != loop_thread

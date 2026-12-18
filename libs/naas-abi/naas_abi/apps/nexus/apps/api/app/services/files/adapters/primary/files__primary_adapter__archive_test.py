"""``GET /api/files/archive/{path}``: refused with a readable 413 before any
byte, a bounded number at a time (429), the listing and every read off the
event loop, and no database session held while the zip streams (#1786).

The real router over a real IAM and a filesystem object storage (the harness of
``files__primary_adapter__iam_test.py``).
"""

from __future__ import annotations

import asyncio
import io
import threading
import time
import zipfile

import pytest
from fastapi.dependencies.models import Dependant
from naas_abi.apps.nexus.apps.api.app.core import config as nexus_config
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from naas_abi.apps.nexus.apps.api.app.services.files.adapters.primary import (
    files__primary_adapter__archive as archive_adapter,
)
from naas_abi.apps.nexus.apps.api.app.services.files.adapters.primary import (
    files__primary_adapter__FastAPI as files_api,
)
from naas_abi.apps.nexus.apps.api.app.services.files.adapters.primary.files__primary_adapter__dependencies import (  # noqa: E501
    get_files_service,
)
from naas_abi.apps.nexus.apps.api.app.services.files.adapters.primary.files__primary_adapter__iam_test import (  # noqa: E501
    WS1,
    _client_factory,
    storage,  # noqa: F401 - fixture
    ws,
)
from naas_abi.apps.nexus.apps.api.app.services.files.files__schema import ArchiveLimits
from starlette.requests import ClientDisconnect

MB = 1024 * 1024


@pytest.fixture(autouse=True)
def fresh_slots(monkeypatch):
    slots = archive_adapter.ArchiveSlots(max_concurrent=4, max_per_user=1)
    monkeypatch.setattr(archive_adapter, "_SLOTS", slots)
    return slots


def _seed(storage, count: int, size: int = 1, folder: str = "docs") -> None:  # noqa: F811
    for index in range(count):
        storage.put_object(f"{WS1}/{folder}", f"f{index:03}.bin", b"x" * size)


class _Gate:
    """Holds every object read until opened: an archive that is still streaming."""

    def __init__(self, storage) -> None:  # noqa: F811
        self.entered = threading.Event()
        self.opened = threading.Event()
        real = storage.get_object

        def gated(prefix, key):
            if prefix.endswith("/docs"):  # the archive's reads, not the drive's setup
                self.entered.set()
                self.opened.wait(5)
            return real(prefix, key)

        storage.get_object = gated

    def open(self) -> None:
        self.opened.set()


async def _wait(event: threading.Event) -> None:
    for _ in range(100):
        if event.is_set():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("never reached")


# -- 413 before any byte ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_too_many_files_is_a_413_with_its_numbers_and_no_zip(team, storage) -> None:  # noqa: F811
    _seed(storage, 30)
    client = _client_factory(storage, ArchiveLimits(max_files=10, max_bytes=MB))

    async with client("member") as http:
        response = await http.get("/api/files/archive/docs", params=ws())

    assert response.status_code == 413
    assert response.headers["content-type"] == "application/json"
    body = response.json()
    assert body["code"] == "archive_too_large"
    assert body["max_files"] == 10
    assert body["max_bytes"] == MB
    assert body["truncated"] is True
    assert body["file_count"] > 10
    assert body["total_bytes"] == body["file_count"]
    assert body["detail"].startswith("This folder is too large to download at once: more than 10")


@pytest.mark.asyncio
async def test_too_many_bytes_is_a_413_with_its_numbers(team, storage) -> None:  # noqa: F811
    _seed(storage, 5, size=1000)
    client = _client_factory(storage, ArchiveLimits(max_files=100, max_bytes=2500))

    async with client("member") as http:
        response = await http.get("/api/files/archive/docs", params=ws())

    assert response.status_code == 413
    body = response.json()
    assert body["code"] == "archive_too_large"
    assert body["total_bytes"] > 2500
    assert (body["max_files"], body["max_bytes"]) == (100, 2500)
    assert set(body) == {
        "detail",
        "code",
        "file_count",
        "total_bytes",
        "max_files",
        "max_bytes",
        "truncated",
        "prepared",
    }
    assert body["prepared"] is False  # it may still be prepared in the background (S2)


@pytest.mark.asyncio
async def test_within_the_limits_the_zip_is_the_folder(team, storage) -> None:  # noqa: F811
    _seed(storage, 3)
    client = _client_factory(storage, ArchiveLimits(max_files=4, max_bytes=4))  # + docs/a.txt

    async with client("member") as http:
        response = await http.get("/api/files/archive/docs", params=ws())

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert "docs.zip" in response.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(response.content)) as zf:
        assert sorted(zf.namelist()) == ["a.txt", "f000.bin", "f001.bin", "f002.bin"]


def test_the_service_takes_the_configured_limits(storage, monkeypatch) -> None:  # noqa: F811
    archive = nexus_config.settings.files.archive.model_copy(
        update={"max_files": 7, "max_bytes": 9 * MB}
    )
    files = nexus_config.settings.files.model_copy(update={"archive": archive})
    monkeypatch.setattr(
        nexus_config, "settings", nexus_config.settings.model_copy(update={"files": files})
    )

    service = get_files_service(storage)

    assert service.archive_limits == ArchiveLimits(max_files=7, max_bytes=9 * MB)


# -- a bounded number at a time --------------------------------------------------------


@pytest.mark.asyncio
async def test_one_archive_at_a_time_per_person(team, storage) -> None:  # noqa: F811
    _seed(storage, 2)
    gate = _Gate(storage)
    client = _client_factory(storage)

    async with client("member") as http:
        first = asyncio.create_task(http.get("/api/files/archive/docs", params=ws()))
        await _wait(gate.entered)
        second = await http.get("/api/files/archive/docs", params=ws())
        gate.open()
        assert (await first).status_code == 200
        third = await http.get("/api/files/archive/docs", params=ws())

    assert second.status_code == 429
    assert second.json()["code"] == "archive_busy"
    assert second.json()["scope"] == "user"
    assert "already" in second.json()["detail"]
    assert int(second.headers["retry-after"]) >= 1
    assert third.status_code == 200  # the slot came back when the stream ended


@pytest.mark.asyncio
async def test_a_few_archives_at_a_time_in_all(team, storage, monkeypatch) -> None:  # noqa: F811
    monkeypatch.setattr(
        archive_adapter, "_SLOTS", archive_adapter.ArchiveSlots(max_concurrent=1, max_per_user=1)
    )
    _seed(storage, 2)
    gate = _Gate(storage)
    member = _client_factory(storage)
    viewer = _client_factory(storage)

    async with member("member") as http_member, viewer("viewer") as http_viewer:
        first = asyncio.create_task(http_member.get("/api/files/archive/docs", params=ws()))
        await _wait(gate.entered)
        other = await http_viewer.get("/api/files/archive/docs", params=ws())
        gate.open()
        assert (await first).status_code == 200

    assert other.status_code == 429
    assert other.json()["code"] == "archive_busy"
    assert other.json()["scope"] == "server"
    assert "Retry-After" in other.headers


@pytest.mark.asyncio
async def test_a_refused_archive_gives_its_slot_back(team, storage) -> None:  # noqa: F811
    _seed(storage, 5)
    client = _client_factory(storage, ArchiveLimits(max_files=2, max_bytes=MB))

    async with client("member") as http:
        codes = [
            (await http.get("/api/files/archive/docs", params=ws())).status_code for _ in range(3)
        ]
        missing = await http.get("/api/files/archive/nowhere", params=ws())
        after = await http.get("/api/files/archive/docs", params=ws())

    assert codes == [413, 413, 413]
    assert missing.status_code == 404
    assert after.status_code == 413


def test_slots_are_bounded_per_person_and_in_all() -> None:
    slots = archive_adapter.ArchiveSlots(max_concurrent=2, max_per_user=1)

    a = slots.claim("a")
    assert a is not None
    assert slots.claim("a") is None
    b = slots.claim("b")
    assert b is not None
    assert slots.claim("c") is None
    a.release()
    a.release()  # once only
    c = slots.claim("c")
    assert c is not None
    assert slots.claim("a") is None  # the cap in all is reached again
    b.release()
    c.release()
    assert slots.in_flight == 0


def test_the_bounds_hold_across_api_processes() -> None:
    # Two API processes on one key-value store (#1795): the caps are the deployment's.
    from naas_abi.apps.nexus.apps.api.app.services.coordination.adapters.secondary.kv_slots import (  # noqa: E501
        KeyValueSlots,
    )
    from naas_abi_core.services.keyvalue.adapters.secondary.PythonAdapter import PythonAdapter

    kv = PythonAdapter()
    first = archive_adapter.ArchiveSlots(max_concurrent=2, max_per_user=1, store=KeyValueSlots(kv))
    second = archive_adapter.ArchiveSlots(max_concurrent=2, max_per_user=1, store=KeyValueSlots(kv))

    a = first.claim("a")
    assert a is not None
    assert second.claim("a") is None  # theirs is streaming in the other process
    assert second.held_by("a") == 1
    b = second.claim("b")
    assert b is not None
    assert first.claim("c") is None  # two in flight in all
    assert first.in_flight == second.in_flight == 2
    a.release()
    assert second.claim("c") is not None


def test_a_long_stream_keeps_its_slot(monkeypatch) -> None:
    from naas_abi.apps.nexus.apps.api.app.services.coordination.adapters.secondary.memory_slots import (  # noqa: E501
        MemorySlots,
    )

    now = [1000.0]
    store = MemorySlots(clock=lambda: now[0])
    monkeypatch.setattr(archive_adapter.time, "monotonic", lambda: now[0])
    slots = archive_adapter.ArchiveSlots(max_concurrent=1, max_per_user=1, store=store)
    slot = slots.claim("a")
    assert slot is not None

    def chunks():  # noqa: ANN202
        for _ in range(3):
            now[0] += archive_adapter.LEASE_SECONDS * 0.6
            yield b"x"

    assert list(slot.kept(chunks())) == [b"x", b"x", b"x"]
    assert slots.claim("b") is None  # renewed while it streamed: still held
    slot.release()
    assert slots.in_flight == 0


def test_a_dead_process_frees_its_slots() -> None:
    from naas_abi.apps.nexus.apps.api.app.services.coordination.adapters.secondary.memory_slots import (  # noqa: E501
        MemorySlots,
    )

    now = [1000.0]
    store = MemorySlots(clock=lambda: now[0])
    slots = archive_adapter.ArchiveSlots(max_concurrent=1, max_per_user=1, store=store)
    assert slots.claim("a") is not None  # never released: its process died

    now[0] += archive_adapter.LEASE_SECONDS + 1

    assert slots.claim("b") is not None


# -- off the event loop, and no database session held ------------------------------------


@pytest.mark.asyncio
async def test_a_slow_listing_leaves_the_event_loop_free(team, storage) -> None:  # noqa: F811
    _seed(storage, 3)
    real = storage.list_objects_recursive_summaries
    loop_thread = threading.get_ident()
    seen: dict[str, int] = {}

    def slow(prefix="", max_objects=None, max_bytes=None):
        seen["thread"] = threading.get_ident()
        time.sleep(1.0)
        return real(prefix, max_objects, max_bytes)

    storage.list_objects_recursive_summaries = slow
    client = _client_factory(storage)

    async with client("member") as http:
        archive = asyncio.create_task(http.get("/api/files/archive/docs", params=ws()))
        await asyncio.sleep(0.2)
        started = time.monotonic()
        listing = await http.get("/api/files/", params=ws())
        probe_took = time.monotonic() - started
        assert (await archive).status_code == 200

    assert listing.status_code == 200
    assert probe_took < 0.5
    assert seen["thread"] != loop_thread


@pytest.mark.asyncio
async def test_every_object_is_read_off_the_event_loop(team, storage) -> None:  # noqa: F811
    _seed(storage, 3)
    loop_thread = threading.get_ident()
    threads: set[int] = set()
    real = storage.get_object

    def spy(prefix, key):
        if prefix.endswith("/docs"):  # the archive's reads, not the drive's setup
            threads.add(threading.get_ident())
        return real(prefix, key)

    storage.get_object = spy
    client = _client_factory(storage)

    async with client("member") as http:
        assert (await http.get("/api/files/archive/docs", params=ws())).status_code == 200

    assert threads
    assert loop_thread not in threads


def _calls(dependant: Dependant) -> set:
    found = {dependant.call}
    for sub in dependant.dependencies:
        found |= _calls(sub)
    return found


def test_the_archive_route_holds_no_request_database_session() -> None:
    """A request-scoped session (``get_db``) is closed only after the response:
    held for the whole stream. The archive route reads its user on a session of
    its own, closed before the listing starts."""
    route = next(
        r for r in files_api.router.routes if getattr(r, "path", "") == "/archive/{path:path}"
    )

    calls = _calls(route.dependant)

    assert get_db not in calls
    assert files_api.get_current_user_required not in calls
    assert files_api.get_current_user_released in calls


def test_the_other_files_routes_still_require_a_user() -> None:
    for route in files_api.router.routes:
        path = getattr(route, "path", "")
        if path == "/archive/{path:path}" or path.startswith(("/archives", "/stats")):
            continue  # they hold no request session (prepared archives: S2, sizes: S3)
        assert files_api.get_current_user_required in _calls(route.dependant), route.path


@pytest.mark.asyncio
async def test_a_client_gone_mid_stream_gives_the_slot_back_and_closes_the_zip() -> None:
    closed: list[str] = []

    def chunks():
        try:
            yield b"PK first"
            yield b"second"
        finally:
            closed.append("zip")

    async def receive():
        await asyncio.sleep(10)
        return {"type": "http.disconnect"}

    async def send(message):
        if message["type"] == "http.response.body" and message.get("body"):
            raise OSError("the client went away")

    response = archive_adapter.ArchiveResponse(
        chunks(), filename="docs.zip", on_close=lambda: closed.append("slot")
    )
    scope = {"type": "http", "asgi": {"spec_version": "2.4"}, "method": "GET"}
    with pytest.raises(ClientDisconnect):
        await response(scope, receive, send)

    assert closed == ["zip", "slot"]

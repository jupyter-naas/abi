"""The worker of the prepared archives: at most ``max_concurrent`` builds at once, in
threads of its own (the event loop stays free), no database connection held while it
reads or writes storage, a zip never held whole, the folder read with its owner's
rights; a cancel or a stop leaves no zip (#1786 S2)."""

from __future__ import annotations

import asyncio
import os
import threading
import time
import tracemalloc
from collections.abc import Callable
from datetime import timedelta

from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.adapters.secondary.in_process_runner import (  # noqa: E501
    InProcessArchiveRunner,
)
from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.adapters.secondary.sql import (
    SqlArchiveJobStore,
)
from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.adapters.secondary.sql_test import (  # noqa: E501
    _engine,
)
from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.conftest import FOLDER
from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.port import (
    CANCELLED,
    ERROR_INTERRUPTED,
    EXPIRED,
    FAILED,
    READY,
    ArchiveJob,
)
from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.service import (
    ArchiveJobService,
)
from naas_abi_core.engine.call_context import current_call_context
from sqlalchemy import event

PEOPLE = ("alice", "bob", "carol", "dan", "erin")


async def _until(check: Callable[[], object], timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not await _value(check):
        if time.monotonic() > deadline:
            raise AssertionError("timed out")
        await asyncio.sleep(0.01)


async def _value(check: Callable[[], object]) -> object:
    found = check()
    if asyncio.iscoroutine(found):
        found = await found
    return found


async def _statuses(service: ArchiveJobService, jobs: list[ArchiveJob]) -> list[str]:
    return [(await service.store.get(job.id)).status for job in jobs]


def _exports(service: ArchiveJobService) -> list[str]:
    try:
        return service.files.storage.list_objects_recursive(service.exports.root)  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001 - none yet
        return []


class Gate:
    """Holds every read of the source files until opened."""

    def __init__(self, storage) -> None:
        self.open = threading.Event()
        self.waiting = 0
        self._lock = threading.Lock()
        for name in ("get_object", "get_object_stream"):
            setattr(storage, name, self._held(getattr(storage, name)))

    def _held(self, read):
        def held(prefix, key):
            if ".exports" not in prefix:
                with self._lock:
                    self.waiting += 1
                self.open.wait(10)
            return read(prefix, key)

        return held


async def _runner(service: ArchiveJobService, **options) -> InProcessArchiveRunner:
    runner = InProcessArchiveRunner(service, poll_seconds=0.05, **options)
    await runner.start()
    return runner


async def test_at_most_max_concurrent_archives_are_built_at_once(make_service, storage):
    service = make_service()
    gate = Gate(storage)
    runner = await _runner(service, max_concurrent=2)
    try:
        jobs = [
            await service.create(user_id=who, workspace_id="ws-1", scope="workspace", path=FOLDER)
            for who in PEOPLE
        ]
        await _until(lambda: len(runner.building) == 2)
        await asyncio.sleep(0.2)  # the others wait, however long the first two take
        assert len(runner.building) == 2
        assert sorted(await _statuses(service, jobs)) == ["pending"] * 3 + ["running"] * 2
        gate.open.set()
        await _until(lambda: _all(service, jobs, READY))
        assert runner.peak == 2
        threads = {t.name for t in threading.enumerate() if t.name.startswith("nexus-archive")}
        assert len(threads) <= 2
    finally:
        await runner.stop()


async def _all(service: ArchiveJobService, jobs: list[ArchiveJob], status: str) -> bool:
    return all(found == status for found in await _statuses(service, jobs))


async def test_the_event_loop_stays_free_while_archives_are_built(make_service, storage):
    """A probe on the loop wakes on time while two builds read slowly (blocking)."""
    service = make_service()
    for name in ("get_object", "get_object_stream"):
        read = getattr(storage, name)

        def slow(prefix, key, read=read):
            if ".exports" not in prefix:
                time.sleep(0.15)  # a slow disk: blocking, as storage I/O is
            return read(prefix, key)

        setattr(storage, name, slow)
    runner = await _runner(service, max_concurrent=2)
    try:
        jobs = [
            await service.create(user_id=who, workspace_id="ws-1", scope="workspace", path=FOLDER)
            for who in PEOPLE[:2]
        ]
        lags: list[float] = []
        while not await _all(service, jobs, READY):
            asked = time.monotonic()
            await asyncio.sleep(0.01)
            lags.append(time.monotonic() - asked - 0.01)
            assert len(lags) < 2000, "the builds did not finish"
        assert len(lags) > 20  # it was asked all along
        assert max(lags) < 0.1, max(lags)  # never held by a read of 0.15 s
    finally:
        await runner.stop()


async def test_no_database_connection_is_held_while_storage_is_read_or_written(
    make_service, storage, tmp_path
):
    async with _engine("sqlite", tmp_path) as engine:
        out = {"n": 0}
        pool = engine.sync_engine.pool
        event.listen(pool, "checkout", lambda *_: out.__setitem__("n", out["n"] + 1))
        event.listen(pool, "checkin", lambda *_: out.__setitem__("n", out["n"] - 1))
        seen: list[tuple[str, int]] = []
        for name in ("get_object", "get_object_stream", "put_object_stream", "delete_object"):
            call = getattr(storage, name)

            def watched(*args, call=call, name=name):
                if threading.current_thread().name.startswith("nexus-archive"):
                    seen.append((name, out["n"]))
                return call(*args)

            setattr(storage, name, watched)
        service = make_service(store=SqlArchiveJobStore(lambda: engine), progress_seconds=0)
        runner = await _runner(service, max_concurrent=1)
        try:
            job = await service.create(
                user_id="alice", workspace_id="ws-1", scope="workspace", path=FOLDER
            )
            # Waited for without the database: the test's own reads would count.
            await _until(lambda: runner.peak == 1 and not runner.building)
        finally:
            await runner.stop()
        assert (await service.store.get(job.id)).status == READY
        assert {name for name, _ in seen} >= {"put_object_stream", "get_object"}
        assert [held for _, held in seen] == [0] * len(seen)
        # Progress was written (every entry here) on connections given back at once.
        assert (await service.store.get(job.id)).done_files == job.file_count


async def test_a_large_folder_is_built_in_bounded_memory(make_service, storage):
    """32 MiB of files: the build never holds more than a few chunks."""
    size = 8 * 1024 * 1024
    for i in range(4):
        storage.put_object_stream(
            f"{FOLDER}/big", f"part-{i}.bin", _Random(size)
        )  # incompressible, written a chunk at a time
    service = make_service()
    runner = await _runner(service, max_concurrent=1)
    tracemalloc.start()
    try:
        job = await service.create(
            user_id="alice", workspace_id="ws-1", scope="workspace", path=FOLDER
        )
        await _until(lambda: _all(service, [job], READY), timeout=60)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
        await runner.stop()
    done = await service.store.get(job.id)
    assert done.archive_bytes > 4 * size
    assert peak < 8 * 1024 * 1024, peak  # a quarter of the folder, whatever its size


class _Random:
    def __init__(self, size: int) -> None:
        self.left = size

    def read(self, n: int = -1) -> bytes:
        n = self.left if n < 0 else min(n, self.left)
        self.left -= n
        return os.urandom(n)


async def test_cancelling_a_build_stops_it_and_leaves_no_zip(make_service, storage):
    service = make_service()
    gate = Gate(storage)
    runner = await _runner(service)
    try:
        job = await service.create(
            user_id="alice", workspace_id="ws-1", scope="workspace", path=FOLDER
        )
        await _until(lambda: gate.waiting >= 1)
        await service.cancel_or_remove("alice", job.id)
        gate.open.set()
        await _until(lambda: job.id not in runner.building)
        found = await service.store.get(job.id)
        assert found.status == CANCELLED
        assert _exports(service) == []
    finally:
        await runner.stop()


async def test_a_stop_ends_the_builds_as_interrupted_and_leaves_no_zip(make_service, storage):
    service = make_service()
    gate = Gate(storage)
    runner = await _runner(service)
    job = await service.create(user_id="alice", workspace_id="ws-1", scope="workspace", path=FOLDER)
    await _until(lambda: gate.waiting >= 1)
    stopping = asyncio.create_task(runner.stop())
    await asyncio.sleep(0.05)
    gate.open.set()
    await stopping
    found = await service.store.get(job.id)
    assert (found.status, found.error_code) == (FAILED, ERROR_INTERRUPTED)
    assert _exports(service) == []


async def test_the_purge_runs_at_start(make_service, clock):
    service = make_service(retention=timedelta(hours=1))
    job = await service.create(user_id="alice", workspace_id="ws-1", scope="workspace", path=FOLDER)
    runner = await _runner(service)
    await _until(lambda: _all(service, [job], READY))
    await runner.stop()
    assert _exports(service) == [job.storage_key]
    clock.advance(hours=2)
    runner = await _runner(service)
    try:
        await _until(lambda: _all(service, [job], EXPIRED))
        assert _exports(service) == []
    finally:
        await runner.stop()


async def test_two_api_processes_purge_once(make_service):
    # Two runners on one store and one claims table: two API processes (#1795).
    from naas_abi.apps.nexus.apps.api.app.services.coordination.adapters.secondary.memory_job_claims import (  # noqa: E501
        MemoryJobClaims,
    )

    service = make_service()
    purges: list[int] = []
    recoveries: list[int] = []
    purge, recover = service.purge, service.recover_stale

    async def counted_purge():  # noqa: ANN202
        purges.append(1)
        return await purge()

    async def counted_recover():  # noqa: ANN202
        recoveries.append(1)
        return await recover()

    service.purge, service.recover_stale = counted_purge, counted_recover
    claims = MemoryJobClaims()
    runners = [
        InProcessArchiveRunner(service, poll_seconds=0.02, recover_seconds=0.05, claims=claims)
        for _ in range(2)
    ]
    for runner in runners:
        await runner.start()
    try:
        await asyncio.sleep(0.3)
    finally:
        for runner in runners:
            await runner.stop()

    assert purges == [1]  # at start, by one of the two
    # Each process looks every 0.05 s; one of them recovers per period.
    assert 1 <= len(recoveries) <= 0.3 / (0.05 * 0.9) + 1


async def test_a_job_queued_elsewhere_is_found_by_polling(make_service):
    service = make_service()
    runner = await _runner(service)
    try:
        service.attach(None)  # queued by another process: nobody wakes this runner
        job = await service.create(
            user_id="alice", workspace_id="ws-1", scope="workspace", path=FOLDER
        )
        await _until(lambda: _all(service, [job], READY))
    finally:
        await runner.stop()


async def test_the_folder_is_read_with_its_owners_rights(make_service, storage):
    readers: set[tuple[str, str | None]] = set()
    read = storage.get_object

    def watched(prefix, key):
        context = current_call_context()
        by = context.on_behalf_of.id if context.on_behalf_of is not None else None
        readers.add((context.principal.id, by))
        return read(prefix, key)

    storage.get_object = watched  # type: ignore[method-assign]
    service = make_service()
    runner = await _runner(service)
    try:
        job = await service.create(
            user_id="bob", workspace_id="ws-1", scope="workspace", path=FOLDER
        )
        await _until(lambda: _all(service, [job], READY))
    finally:
        await runner.stop()
    assert len(readers) == 1
    principal, on_behalf_of = readers.pop()
    assert "api" in principal and on_behalf_of == "bob"

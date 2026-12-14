"""A prepared archive's life: asked, queued, built into the exports, downloaded by
its owner until it expires; cancelled, failed or expired, it leaves no zip (#1786 S2)."""

from __future__ import annotations

import asyncio
import io
import shutil
import zipfile
from datetime import timedelta

import pytest
from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.conftest import (
    FILES,
    FOLDER,
)
from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.port import (
    CANCELLED,
    ERROR_INTERRUPTED,
    ERROR_NOT_FOUND,
    ERROR_READ,
    EXPIRED,
    FAILED,
    PENDING,
    READY,
    RUNNING,
    ArchiveBusyError,
    ArchiveExpiredError,
    ArchiveJobNotFoundError,
    ArchiveNotReadyError,
)
from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.service import (
    ArchiveJobService,
    BuildTracker,
)
from naas_abi.apps.nexus.apps.api.app.services.files.files__schema import (
    ArchiveCancelledError,
    ArchiveEntry,
    ArchiveLimits,
    ArchiveTooLargeError,
)
from naas_abi.apps.nexus.apps.api.app.services.files.service import FilesService


def _always(*_args, **_totals) -> bool:
    return True


def _never() -> bool:
    return False


def _zip_names(service: ArchiveJobService, key: str) -> dict[str, bytes]:
    with service.exports.open(key) as stream:
        data = stream.read()
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def _exports(service: ArchiveJobService) -> list[str]:
    root = service.exports.root  # type: ignore[attr-defined]
    try:
        return service.files.storage.list_objects_recursive(root)
    except Exception:  # noqa: BLE001 - no exports yet
        return []


async def _run(service: ArchiveJobService):
    """What the worker does with the next job: claim, build off the loop, end."""
    job = await service.claim_next()
    assert job is not None
    try:
        size = await asyncio.to_thread(service.build, job, _always, _never)
    except BaseException as exc:  # noqa: BLE001
        return await service.fail(job, exc)
    return await service.complete(job, size)


async def test_an_archive_is_queued_built_and_downloaded_by_its_owner(make_service, clock):
    service = make_service()
    job = await service.create(user_id="alice", workspace_id="ws-1", scope="workspace", path=FOLDER)
    assert job.status == PENDING
    assert (job.filename, job.file_count) == ("reports.zip", len(FILES))
    assert job.total_bytes == sum(len(data) for data in FILES.values())
    assert job.storage_key == "naas_abi/.exports/alice/job-1.zip"

    clock.advance(seconds=5)
    done = await _run(service)
    assert done.status == READY
    assert (done.done_files, done.done_bytes) == (job.file_count, job.total_bytes)
    assert done.archive_bytes == service.exports.size(job.storage_key)
    assert done.expires_at == clock.now + timedelta(hours=24)

    ready = await service.ready_to_download("alice", job.id)
    assert _zip_names(service, ready.storage_key) == FILES
    assert [j.id for j in await service.list("alice")] == [job.id]


async def test_a_job_is_its_owners_alone(make_service):
    service = make_service()
    job = await service.create(user_id="alice", workspace_id="ws-1", scope="workspace", path=FOLDER)
    with pytest.raises(ArchiveJobNotFoundError):
        await service.get("bob", job.id)
    with pytest.raises(ArchiveJobNotFoundError):
        await service.cancel_or_remove("bob", job.id)
    with pytest.raises(ArchiveJobNotFoundError):
        await service.ready_to_download("bob", job.id)
    assert await service.list("bob") == []
    assert (await service.get("alice", job.id)).status == PENDING


async def test_a_person_has_at_most_max_per_user_archives_in_flight(make_service):
    service = make_service(max_per_user=2)
    for _ in range(2):
        await service.create(user_id="alice", workspace_id="ws-1", scope="workspace", path=FOLDER)
    with pytest.raises(ArchiveBusyError) as refused:
        await service.create(user_id="alice", workspace_id="ws-1", scope="workspace", path=FOLDER)
    assert (refused.value.in_flight, refused.value.max_per_user) == (2, 2)
    # Another person is not held back; a finished archive frees the slot.
    await service.create(user_id="bob", workspace_id="ws-1", scope="workspace", path=FOLDER)
    await _run(service)
    await service.create(user_id="alice", workspace_id="ws-1", scope="workspace", path=FOLDER)


async def test_two_asks_at_once_do_not_pass_the_cap_together(make_service):
    service = make_service(max_per_user=1)
    asked = await asyncio.gather(
        *(
            service.create(user_id="alice", workspace_id="ws-1", scope="workspace", path=FOLDER)
            for _ in range(3)
        ),
        return_exceptions=True,
    )
    assert sum(1 for result in asked if isinstance(result, ArchiveBusyError)) == 2


async def test_a_folder_past_the_prepared_limits_is_refused_before_it_is_queued(make_service):
    service = make_service(max_files=2)
    with pytest.raises(ArchiveTooLargeError) as refused:
        await service.create(user_id="alice", workspace_id="ws-1", scope="workspace", path=FOLDER)
    assert refused.value.prepared and refused.value.max_files == 2
    assert "prepare" in str(refused.value)
    assert await service.list("alice") == []


async def test_the_service_plans_with_the_prepared_limits_only(storage):
    with pytest.raises(ValueError):
        ArchiveJobService(
            None,  # type: ignore[arg-type]
            None,  # type: ignore[arg-type]
            FilesService(storage=storage, archive_limits=ArchiveLimits()),
        )


async def test_cancelling_a_waiting_job_and_removing_a_finished_one(make_service):
    service = make_service()
    waiting = await service.create(
        user_id="alice", workspace_id="ws-1", scope="workspace", path=FOLDER
    )
    cancelled = await service.cancel_or_remove("alice", waiting.id)
    assert cancelled.status == CANCELLED and cancelled.expires_at is not None
    assert await service.claim_next() is None  # never built

    built = await service.create(
        user_id="alice", workspace_id="ws-1", scope="workspace", path=FOLDER
    )
    await _run(service)
    assert _exports(service) == [built.storage_key]
    await service.cancel_or_remove("alice", built.id)
    assert _exports(service) == []
    with pytest.raises(ArchiveJobNotFoundError):
        await service.get("alice", built.id)
    # A cancelled job is removed the same way.
    await service.cancel_or_remove("alice", waiting.id)
    assert await service.list("alice") == []


async def test_a_job_is_downloadable_when_ready_and_not_after_it_expired(make_service, clock):
    service = make_service()
    job = await service.create(user_id="alice", workspace_id="ws-1", scope="workspace", path=FOLDER)
    with pytest.raises(ArchiveNotReadyError) as early:
        await service.ready_to_download("alice", job.id)
    assert early.value.status == PENDING
    await _run(service)
    clock.advance(hours=24)
    with pytest.raises(ArchiveExpiredError):
        await service.ready_to_download("alice", job.id)  # its time is up, purged or not
    assert await service.list("alice") == []


async def test_the_purge_removes_expired_zips_and_marks_their_jobs(make_service, clock):
    service = make_service(retention=timedelta(hours=1))
    old = await service.create(user_id="alice", workspace_id="ws-1", scope="workspace", path=FOLDER)
    await _run(service)
    clock.advance(minutes=30)
    new = await service.create(user_id="alice", workspace_id="ws-1", scope="workspace", path=FOLDER)
    await _run(service)
    assert sorted(_exports(service)) == sorted([old.storage_key, new.storage_key])

    clock.advance(minutes=31)
    report = await service.purge()
    assert report.expired == 1
    assert _exports(service) == [new.storage_key]
    assert (await service.store.get(old.id)).status == EXPIRED
    with pytest.raises(ArchiveExpiredError):
        await service.ready_to_download("alice", old.id)
    assert [j.id for j in await service.list("alice")] == [new.id]

    # Expired jobs are forgotten a week later.
    clock.advance(days=8)
    report = await service.purge()
    assert report.forgotten == 2
    assert service.store.jobs == {}


async def test_the_purge_ends_a_job_whose_worker_went_silent(make_service, clock):
    service = make_service()
    job = await service.create(user_id="alice", workspace_id="ws-1", scope="workspace", path=FOLDER)
    claimed = await service.claim_next()
    assert claimed.status == RUNNING
    # Its worker died with half a zip written.
    service.exports.write(job.storage_key, iter([b"PK partial"]))
    clock.advance(minutes=10)
    assert (await service.purge()).interrupted == 0
    clock.advance(minutes=6)
    assert (await service.purge()).interrupted == 1
    ended = await service.get("alice", job.id)
    assert (ended.status, ended.error_code) == (FAILED, ERROR_INTERRUPTED)
    assert _exports(service) == []


async def test_a_cancelled_build_stops_between_entries_and_leaves_no_zip(make_service):
    service = make_service()
    await service.create(user_id="alice", workspace_id="ws-1", scope="workspace", path=FOLDER)
    claimed = await service.claim_next()
    asked = 0

    def cancelled() -> bool:  # the owner cancels while the third file is read
        nonlocal asked
        asked += 1
        return asked > 4

    with pytest.raises(ArchiveCancelledError):
        await asyncio.to_thread(service.build, claimed, _always, cancelled)
    assert asked == 5  # stopped at once, not at the end of the folder
    assert _exports(service) == []


async def test_a_job_cancelled_in_the_store_stops_its_build(make_service):
    """A cancel from another process: the next progress report says the job is over."""
    service = make_service(progress_seconds=0)
    job = await service.create(user_id="alice", workspace_id="ws-1", scope="workspace", path=FOLDER)
    claimed = await service.claim_next()
    await service.cancel_or_remove("alice", job.id)
    loop = asyncio.get_running_loop()

    def report(done_files, done_bytes, **totals) -> bool:
        return asyncio.run_coroutine_threadsafe(
            service.report_progress(job.id, done_files, done_bytes, **totals), loop
        ).result(5)

    with pytest.raises(ArchiveCancelledError):
        await asyncio.to_thread(service.build, claimed, report, _never)
    assert _exports(service) == []
    assert (await service.get("alice", job.id)).status == CANCELLED


async def test_a_build_that_fails_is_recorded_with_its_reason_and_leaves_no_zip(
    make_service, storage
):
    service = make_service()
    await service.create(user_id="alice", workspace_id="ws-1", scope="workspace", path=FOLDER)
    stream, whole = storage.get_object_stream, storage.get_object

    def broken(read):
        def read_or_fail(prefix, key):
            if key == "rows.csv":
                raise OSError("disk gone")
            return read(prefix, key)

        return read_or_fail

    storage.get_object_stream = broken(stream)  # type: ignore[method-assign]
    storage.get_object = broken(whole)  # type: ignore[method-assign]
    ended = await _run(service)
    assert (ended.status, ended.error_code) == (FAILED, ERROR_READ)
    assert ended.expires_at is not None
    assert _exports(service) == []


async def test_a_folder_gone_before_its_build_fails_as_not_found(make_service, tmp_path):
    service = make_service()
    await service.create(user_id="alice", workspace_id="ws-1", scope="workspace", path=FOLDER)
    shutil.rmtree(tmp_path / "storage" / FOLDER)
    ended = await _run(service)
    assert (ended.status, ended.error_code) == (FAILED, ERROR_NOT_FOUND)


async def test_a_build_completed_after_its_cancel_leaves_no_zip(make_service):
    service = make_service()
    job = await service.create(user_id="alice", workspace_id="ws-1", scope="workspace", path=FOLDER)
    claimed = await service.claim_next()
    size = await asyncio.to_thread(service.build, claimed, _always, _never)
    await service.cancel_or_remove("alice", job.id)  # just before it was recorded
    assert await service.complete(claimed, size) is None
    assert _exports(service) == []


async def test_only_one_worker_claims_a_job(make_service):
    service = make_service()
    await service.create(user_id="alice", workspace_id="ws-1", scope="workspace", path=FOLDER)
    claims = await asyncio.gather(*(service.claim_next() for _ in range(4)))
    assert sum(1 for claim in claims if claim is not None) == 1


def test_progress_is_reported_at_most_once_a_second_however_fast_the_entries():
    now = [0.0]
    sent: list[tuple[int, int]] = []

    def report(done_files, done_bytes, **totals):
        sent.append((done_files, done_bytes))
        return True

    tracker = BuildTracker(report, _never, every_seconds=1.0, clock=lambda: now[0])
    entry = ArchiveEntry(path="p", arcname="a", size=1)
    for _ in range(10_000):
        tracker.read(1)
        tracker.entry_done(entry)
    assert sent == []  # 10 000 entries in no time: no write
    now[0] = 1.0
    tracker.entry_done(entry)
    assert sent == [(10_001, 10_000)]
    for step in range(1, 21):
        now[0] = 1.0 + step * 0.25  # 5 s of entries every 250 ms: five writes, not 20
        tracker.entry_done(entry)
    assert len(sent) == 6


def test_a_tracker_stops_the_build_once_cancelled():
    flag = [False]
    tracker = BuildTracker(_always, lambda: flag[0], clock=lambda: 0.0)
    entry = ArchiveEntry(path="p", arcname="a", size=1)
    tracker.entry_done(entry)
    flag[0] = True
    with pytest.raises(ArchiveCancelledError):
        tracker.entry_done(entry)
    with pytest.raises(ArchiveCancelledError):
        tracker.read(10)


async def test_the_exports_are_never_archived_again(make_service, storage):
    service = make_service()
    await service.create(user_id="alice", workspace_id=None, scope="workspace", path=FOLDER)
    await _run(service)
    # Even System Files' root, which holds the exports.
    plan = service.files.plan_folder_archive("naas_abi")
    assert plan.file_count == len(FILES)
    assert not any(".exports" in entry.path for entry in plan.entries)


async def test_a_build_reports_the_files_and_bytes_it_read(make_service):
    service = make_service(progress_seconds=0)
    job = await service.create(user_id="alice", workspace_id="ws-1", scope="workspace", path=FOLDER)
    claimed = await service.claim_next()
    reports: list[tuple[int, int, dict]] = []

    def report(done_files, done_bytes, **totals) -> bool:
        reports.append((done_files, done_bytes, totals))
        return True

    await asyncio.to_thread(service.build, claimed, report, _never)
    # The plan first (the folder may have changed since it was asked), then each read.
    assert reports[0] == (0, 0, {"file_count": job.file_count, "total_bytes": job.total_bytes})
    assert reports[-1][:2] == (job.file_count, job.total_bytes)
    assert [r[0] for r in reports] == sorted(r[0] for r in reports)

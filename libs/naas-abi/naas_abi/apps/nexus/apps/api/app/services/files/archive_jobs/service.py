"""Folder archives prepared in the background (#1786 S2): the domain.

* ``create``: the person may have ``max_per_user`` archives waiting or being built
  (``ArchiveBusyError``). The folder is planned once (one recursive listing, in a
  worker thread) against the prepared limits (``ArchiveTooLargeError``), then
  queued: the runner is woken.
* ``build`` (a worker thread, never the event loop): plans the folder again (it may
  have changed), writes its zip into the exports with ``iter_folder_archive``, and
  reports its progress through ``BuildTracker``, at most once a second. Between
  entries it stops when the job was cancelled. Whatever stops it, the partial zip
  is removed.
* ``complete`` / ``fail``: the job's end, ``expires_at`` set ``retention`` later.
* ``purge`` (at start, then hourly): expired zips are removed and their jobs marked
  ``expired``; a running job whose worker went silent is ``failed`` (``interrupted``).

The store is asked in short calls only; the storage I/O of a request (planning,
removing a zip) runs in a worker thread with no database connection open.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.port import (
    CANCELLED,
    ERROR_INTERRUPTED,
    ERROR_NOT_FOUND,
    ERROR_READ,
    ERROR_STORAGE,
    ERROR_TOO_LARGE,
    EXPIRED,
    FAILED,
    FINISHED,
    IN_FLIGHT,
    PENDING,
    READY,
    RUNNING,
    ArchiveBusyError,
    ArchiveExpiredError,
    ArchiveExportsPort,
    ArchiveJob,
    ArchiveJobNotFoundError,
    ArchiveJobStorePort,
    ArchiveNotReadyError,
    ArchiveRunnerPort,
)
from naas_abi.apps.nexus.apps.api.app.services.files.files__schema import (
    ArchiveCancelledError,
    ArchiveEntry,
    ArchiveStreamError,
    ArchiveTooLargeError,
    NotFoundError,
)
from naas_abi.apps.nexus.apps.api.app.services.files.service import FilesService
from naas_abi_core import logger


def utc_now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


@dataclass(frozen=True)
class PreparedArchiveSettings:
    """``files.archive.background`` (the planning limits are the files service's)."""

    max_per_user: int = 2
    retention: timedelta = timedelta(hours=24)
    # A running job whose worker reported nothing for this long is taken as dead.
    stale_after: timedelta = timedelta(minutes=15)
    # Expired jobs are forgotten this long after their zip was removed.
    forget_after: timedelta = timedelta(days=7)
    # Progress is written at most this often.
    progress_seconds: float = 1.0


@dataclass(frozen=True)
class PurgeReport:
    expired: int = 0
    interrupted: int = 0
    forgotten: int = 0


Report = Callable[..., bool]


class BuildTracker:
    """What a build tells of itself: the bytes read and the entries written,
    written to the job at most every ``every_seconds`` (never once per file),
    and whether to go on. ``cancelled`` (a local flag, cheap) is asked at every
    entry and read; the job's status comes back with each report."""

    def __init__(
        self,
        report: Report,
        cancelled: Callable[[], bool],
        *,
        every_seconds: float = 1.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._report = report
        self._cancelled = cancelled
        self._every = every_seconds
        self._clock = clock
        self._last = clock()
        self.done_files = 0
        self.done_bytes = 0
        self.reports = 0

    def planned(self, file_count: int, total_bytes: int) -> None:
        self._send(file_count=file_count, total_bytes=total_bytes)

    def read(self, size: int) -> None:
        self.done_bytes += size
        self._tick()

    def entry_done(self, entry: ArchiveEntry) -> None:
        self.done_files += 1
        self._tick()

    def _tick(self) -> None:
        if self._cancelled():
            raise ArchiveCancelledError("The archive was cancelled")
        if self._clock() - self._last >= self._every:
            self._send()

    def _send(self, **totals: int) -> None:
        self._last = self._clock()
        self.reports += 1
        if not self._report(self.done_files, self.done_bytes, **totals):
            # Cancelled (or gone) in the store: by its owner, or by another process.
            raise ArchiveCancelledError("The archive is no longer being prepared")


def error_code_for(exc: BaseException) -> str:
    if isinstance(exc, ArchiveTooLargeError):
        return ERROR_TOO_LARGE
    if isinstance(exc, NotFoundError):
        return ERROR_NOT_FOUND
    if isinstance(exc, ArchiveStreamError):
        return ERROR_READ
    if isinstance(exc, ArchiveCancelledError):
        return ERROR_INTERRUPTED
    return ERROR_STORAGE


class ArchiveJobService:
    def __init__(
        self,
        store: ArchiveJobStorePort,
        exports: ArchiveExportsPort,
        files: FilesService,
        settings: PreparedArchiveSettings | None = None,
        *,
        clock: Callable[[], datetime] = utc_now,
        new_id: Callable[[], str] = lambda: uuid.uuid4().hex,
    ) -> None:
        if not files.archive_limits.prepared:
            raise ValueError("A prepared archive is planned with the prepared limits")
        self.store = store
        self.exports = exports
        self.files = files
        self.settings = settings or PreparedArchiveSettings()
        self.runner: ArchiveRunnerPort | None = None
        self._clock = clock
        self._new_id = new_id
        self._creating = asyncio.Lock()

    def attach(self, runner: ArchiveRunnerPort | None) -> None:
        """The runner the service wakes when a job is queued, and tells of a cancel."""
        self.runner = runner

    def now(self) -> datetime:
        return self._clock()

    # -- what a person asks ------------------------------------------------------------

    async def create(
        self, *, user_id: str, workspace_id: str | None, scope: str, path: str
    ) -> ArchiveJob:
        """Plan ``path`` (a storage path the caller may read) and queue its archive."""
        await self._check_room(user_id)
        plan = await asyncio.to_thread(self.files.plan_folder_archive, path)
        job_id = self._new_id()
        now = self.now()
        job = ArchiveJob(
            id=job_id,
            user_id=user_id,
            workspace_id=workspace_id,
            scope=scope,
            path=FilesService.normalize_relative_path(path, allow_empty=True),
            filename=plan.filename,
            status=PENDING,
            file_count=plan.file_count,
            total_bytes=plan.total_bytes,
            done_files=0,
            done_bytes=0,
            created_at=now,
            updated_at=now,
            storage_key=self.exports.key_for(user_id, job_id),
        )
        async with self._creating:
            # Again, now that the plan is made: two asks of one person at once.
            await self._check_room(user_id)
            await self.store.create(job)
        if self.runner is not None:
            self.runner.wake()
        return job

    async def _check_room(self, user_id: str) -> None:
        in_flight = await self.store.count_in_flight(user_id)
        if in_flight >= self.settings.max_per_user:
            raise ArchiveBusyError(in_flight=in_flight, max_per_user=self.settings.max_per_user)

    async def list(self, user_id: str) -> list[ArchiveJob]:
        return await self.store.list_for_user(user_id, now=self.now())

    async def get(self, user_id: str, job_id: str) -> ArchiveJob:
        job = await self.store.get(job_id)
        if job is None or job.user_id != user_id:
            raise ArchiveJobNotFoundError("Archive not found")
        return job

    async def cancel_or_remove(self, user_id: str, job_id: str) -> ArchiveJob:
        """Cancel a job waiting or being built; remove a finished one (and its zip)."""
        job = await self.get(user_id, job_id)
        if job.status in IN_FLIGHT:
            now = self.now()
            cancelled = await self.store.transition(
                job.id, IN_FLIGHT, CANCELLED, now=now, **self._ending(now)
            )
            if cancelled is not None:
                if self.runner is not None:
                    self.runner.cancel(job.id)
                return cancelled
            job = await self.get(user_id, job_id)  # it ended meanwhile: remove it
        await asyncio.to_thread(self.exports.delete, job.storage_key)
        await self.store.delete(job.id)
        return job

    async def ready_to_download(self, user_id: str, job_id: str) -> ArchiveJob:
        """The job, when its zip may be downloaded: 410 once expired, else not ready."""
        job = await self.get(user_id, job_id)
        if job.status == EXPIRED or (
            job.status == READY and job.expires_at is not None and job.expires_at <= self.now()
        ):
            raise ArchiveExpiredError("This archive has expired. Prepare it again.")
        if job.status != READY:
            raise ArchiveNotReadyError(job.status)
        return job

    # -- what the worker does ------------------------------------------------------------

    async def claim_next(self) -> ArchiveJob | None:
        """The oldest waiting job, now ``running`` for this worker; None when none waits."""
        while True:
            job = await self.store.next_pending()
            if job is None:
                return None
            now = self.now()
            claimed = await self.store.transition(
                job.id, (PENDING,), RUNNING, now=now, started_at=now
            )
            if claimed is not None:
                return claimed
            # Another worker took it, or it was cancelled: the next one.

    def build(self, job: ArchiveJob, report: Report, cancelled: Callable[[], bool]) -> int:
        """Build ``job``'s zip into the exports (synchronous storage I/O: a worker
        thread). Its size; raises what stopped it, the partial zip removed."""
        tracker = BuildTracker(report, cancelled, every_seconds=self.settings.progress_seconds)
        try:
            plan = self.files.plan_folder_archive(job.path)
            tracker.planned(plan.file_count, plan.total_bytes)
            size = self.exports.write(
                job.storage_key, self.files.iter_folder_archive(plan, progress=tracker)
            )
            if cancelled():
                raise ArchiveCancelledError("The archive was cancelled")
        except BaseException:
            self._discard(job.storage_key)
            raise
        return size

    async def report_progress(
        self,
        job_id: str,
        done_files: int,
        done_bytes: int,
        file_count: int | None = None,
        total_bytes: int | None = None,
    ) -> bool:
        return await self.store.report_progress(
            job_id,
            done_files=done_files,
            done_bytes=done_bytes,
            now=self.now(),
            file_count=file_count,
            total_bytes=total_bytes,
        )

    async def complete(self, job: ArchiveJob, archive_bytes: int) -> ArchiveJob | None:
        now = self.now()
        current = await self.store.get(job.id)
        done = await self.store.transition(
            job.id,
            (RUNNING,),
            READY,
            now=now,
            archive_bytes=archive_bytes,
            done_files=current.file_count if current is not None else job.file_count,
            done_bytes=current.total_bytes if current is not None else job.total_bytes,
            **self._ending(now),
        )
        if done is None:
            # Cancelled (or removed) while its last bytes were written: no zip stays.
            await asyncio.to_thread(self._discard, job.storage_key)
        return done

    async def fail(self, job: ArchiveJob, exc: BaseException) -> ArchiveJob | None:
        code = error_code_for(exc)
        if code in (ERROR_STORAGE, ERROR_INTERRUPTED):
            logger.error(f"Prepared archive {job.id} ({job.path}) failed: {exc!r}")
        else:
            logger.warning(f"Prepared archive {job.id} ({job.path}) failed: {code}")
        await asyncio.to_thread(self._discard, job.storage_key)
        now = self.now()
        return await self.store.transition(
            job.id, (RUNNING,), FAILED, now=now, error_code=code, **self._ending(now)
        )

    async def recover_stale(self) -> int:
        """End the jobs whose worker went silent (a restart, a crash): ``failed``
        (``interrupted``), their partial zip removed."""
        now = self.now()
        interrupted = 0
        for job in await self.store.running_idle_since(now - self.settings.stale_after):
            ended = await self.store.transition(
                job.id,
                (RUNNING,),
                FAILED,
                now=now,
                error_code=ERROR_INTERRUPTED,
                **self._ending(now),
            )
            if ended is not None:
                await asyncio.to_thread(self._discard, job.storage_key)
                interrupted += 1
        return interrupted

    async def purge(self) -> PurgeReport:
        """Remove expired zips (their jobs ``expired``), end the jobs of a worker that
        went silent, forget long-expired jobs. A zip that could not be removed keeps
        its job as it is: the next purge tries again."""
        interrupted = await self.recover_stale()
        now = self.now()
        expired = 0
        for job in await self.store.finished_until(now):
            if not await asyncio.to_thread(self._discard, job.storage_key):
                continue
            if await self.store.transition(job.id, FINISHED, EXPIRED, now=now):
                expired += 1
        forgotten = await self.store.delete_expired_before(now - self.settings.forget_after)
        return PurgeReport(expired=expired, interrupted=interrupted, forgotten=forgotten)

    def _ending(self, now: datetime) -> dict[str, datetime]:
        return {"finished_at": now, "expires_at": now + self.settings.retention}

    def _discard(self, key: str) -> bool:
        """Remove a zip (gone already is fine); False when the storage refused."""
        try:
            self.exports.delete(key)
        except Exception as exc:  # noqa: BLE001 - logged; the purge tries again
            logger.warning(f"Prepared archive: could not remove {key}: {exc!r}")
            return False
        return True

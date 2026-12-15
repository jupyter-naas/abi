"""The worker of the prepared archives in an API process.

A dispatcher task on the event loop claims waiting jobs from the store (a
conditional update: two processes never build one job) while fewer than
``max_concurrent`` are building, and hands each to a thread pool of its own,
``max_concurrent`` threads: the zip is read and written there, never on the event
loop and never in the threads that serve requests. The store is the queue (each
person has at most ``max_per_user`` jobs in it); only the jobs being built are
held in memory.

A build reports its progress at most once a second: a short call to the store,
run on the event loop for the thread (no connection is open while the thread reads
or writes storage). The report says whether the job still runs, so a cancel made
in any process stops it at the next entry; a cancel made here stops it at once.

It looks for work when a job is queued here (``wake``), else every
``poll_seconds`` (a job queued by another process, or left waiting by a restart),
and runs the purge at start and every ``purge_seconds``, stale jobs every
``recover_seconds``: each in one API process per period, the one whose claim lands
(``JobClaimsPort``, #1795; the runner's own memory claims when none is given).

Every build runs as Nexus's ``api`` service account on behalf of the person who
asked for it: the folder is read with their rights (the zip is written by the
exports as ``api``). Replaceable by an engine-side worker (#1789) behind
``ArchiveRunnerPort``.
"""

from __future__ import annotations

import asyncio
import contextvars
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from naas_abi.apps.nexus.apps.api.app.services.coordination.adapters.secondary.memory_job_claims import (  # noqa: E501
    MemoryJobClaims,
)
from naas_abi.apps.nexus.apps.api.app.services.coordination.port import JobClaimsPort
from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.port import (
    ArchiveJob,
    ArchiveRunnerPort,
)
from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.service import (
    ArchiveJobService,
)
from naas_abi_core import logger
from naas_abi_core.engine.call_context import as_service_account, use_call_context, user

# How long a build waits for the event loop to record its progress.
REPORT_TIMEOUT_SECONDS = 30.0
# The jobs one API process runs for all (``JobClaimsPort``), and how much of their
# period a claim must be old to be taken again.
PURGE_JOB = "files.archive.purge"
RECOVER_JOB = "files.archive.recover"
CLAIM_SLACK = 0.9


class InProcessArchiveRunner(ArchiveRunnerPort):
    def __init__(
        self,
        service: ArchiveJobService,
        *,
        max_concurrent: int = 2,
        poll_seconds: float = 5.0,
        purge_seconds: float = 3600.0,
        recover_seconds: float = 60.0,
        claims: JobClaimsPort | None = None,
    ) -> None:
        if max_concurrent < 1:
            raise ValueError("max_concurrent is positive")
        self.service = service
        self.claims: JobClaimsPort = claims if claims is not None else MemoryJobClaims()
        self.max_concurrent = max_concurrent
        self.poll_seconds = poll_seconds
        self.purge_seconds = purge_seconds
        self.recover_seconds = recover_seconds
        self.building: dict[str, threading.Event] = {}
        # The most builds seen at once (tests read it).
        self.peak = 0
        self._loop: asyncio.AbstractEventLoop | None = None
        self._executor: ThreadPoolExecutor | None = None
        self._wakeup: asyncio.Event | None = None
        self._task: asyncio.Task[None] | None = None
        self._builds: set[asyncio.Task[None]] = set()
        self._stopping = False

    # -- ArchiveRunnerPort --------------------------------------------------------------

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._loop = asyncio.get_running_loop()
        self._stopping = False
        self._wakeup = asyncio.Event()
        self._executor = ThreadPoolExecutor(
            max_workers=self.max_concurrent, thread_name_prefix="nexus-archive"
        )
        self.service.attach(self)
        with as_service_account("api"):
            self._task = self._loop.create_task(self._dispatch())

    async def stop(self) -> None:
        self._stopping = True
        for event in self.building.values():
            event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001 - stopping
                pass
        if self._builds:
            # Each build stops at its next entry; its job is ended as interrupted.
            await asyncio.wait(self._builds, timeout=10)
        if self._executor is not None:
            self._executor.shutdown(wait=False, cancel_futures=True)
        self.service.attach(None)
        self._task = None

    def wake(self) -> None:
        loop, wakeup = self._loop, self._wakeup
        if loop is None or wakeup is None:
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            wakeup.set()
        else:
            loop.call_soon_threadsafe(wakeup.set)

    def cancel(self, job_id: str) -> None:
        event = self.building.get(job_id)
        if event is not None:
            event.set()

    # -- the dispatcher -----------------------------------------------------------------

    async def _dispatch(self) -> None:
        next_purge = 0.0
        next_recover = time.monotonic() + self.recover_seconds
        while not self._stopping:
            now = time.monotonic()
            if now >= next_purge:
                await self._safely(
                    "purge", self._claimed(PURGE_JOB, self.purge_seconds, self.service.purge)
                )
                next_purge = now + self.purge_seconds
                next_recover = now + self.recover_seconds
            elif now >= next_recover:
                await self._safely(
                    "recover",
                    self._claimed(RECOVER_JOB, self.recover_seconds, self.service.recover_stale),
                )
                next_recover = now + self.recover_seconds
            await self._safely("claim", self._fill)
            assert self._wakeup is not None
            try:
                await asyncio.wait_for(self._wakeup.wait(), timeout=self.poll_seconds)
            except TimeoutError:
                pass
            self._wakeup.clear()

    def _claimed(self, name: str, every: float, step):  # noqa: ANN001, ANN202 - async callables
        """``step``, run only by the process whose claim of ``name`` lands this period
        (a little under ``every``, so the process that ran it last runs it next)."""

        async def run() -> None:
            if await self.claims.claim(name, every * CLAIM_SLACK):
                await step()

        return run

    async def _safely(self, what: str, step) -> None:  # noqa: ANN001 - an async callable
        try:
            await step()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - the worker goes on; the next turn retries
            logger.error(f"Prepared archives: the {what} step failed: {exc!r}")

    async def _fill(self) -> None:
        while not self._stopping and len(self.building) < self.max_concurrent:
            job = await self.service.claim_next()
            if job is None:
                return
            self._launch(job)

    def _launch(self, job: ArchiveJob) -> None:
        assert self._loop is not None
        cancel = threading.Event()
        self.building[job.id] = cancel
        self.peak = max(self.peak, len(self.building))
        task = self._loop.create_task(self._run(job, cancel))
        self._builds.add(task)
        task.add_done_callback(self._builds.discard)

    async def _run(self, job: ArchiveJob, cancel: threading.Event) -> None:
        assert self._loop is not None and self._executor is not None
        loop = self._loop

        def report(done_files: int, done_bytes: int, **totals: int) -> bool:
            if cancel.is_set():
                return False
            future = asyncio.run_coroutine_threadsafe(
                self.service.report_progress(job.id, done_files, done_bytes, **totals), loop
            )
            try:
                return future.result(timeout=REPORT_TIMEOUT_SECONDS)
            except Exception as exc:  # noqa: BLE001 - a missed report is not a failure
                logger.warning(f"Prepared archive {job.id}: progress not recorded: {exc!r}")
                return not cancel.is_set()

        def build() -> int:
            # The person's rights for the reads: ``api`` on behalf of them.
            with as_service_account("api") as context:
                with use_call_context(replace(context, on_behalf_of=user(job.user_id))):
                    return self.service.build(job, report, cancel.is_set)

        try:
            context = contextvars.copy_context()
            size = await loop.run_in_executor(self._executor, context.run, build)
        except BaseException as exc:  # noqa: BLE001 - every end of a build is recorded
            await self._end(self.service.fail(job, exc))
            if isinstance(exc, asyncio.CancelledError):
                raise
        else:
            await self._end(self.service.complete(job, size))
        finally:
            self.building.pop(job.id, None)
            self.wake()

    async def _end(self, step) -> None:  # noqa: ANN001 - a coroutine
        try:
            await step
        except Exception as exc:  # noqa: BLE001 - the purge ends the job if this failed
            logger.error(f"Prepared archives: a job could not be ended: {exc!r}")

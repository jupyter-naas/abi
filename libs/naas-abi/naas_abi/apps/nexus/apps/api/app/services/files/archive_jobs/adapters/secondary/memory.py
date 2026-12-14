"""The jobs in memory: the store of the tests, with the SQL store's semantics."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import datetime

from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.port import (
    EXPIRED,
    FINISHED,
    IN_FLIGHT,
    PENDING,
    RUNNING,
    ArchiveJob,
    ArchiveJobStorePort,
)


class InMemoryArchiveJobStore(ArchiveJobStorePort):
    def __init__(self) -> None:
        self.jobs: dict[str, ArchiveJob] = {}
        # Calls being answered, at most one at a time (a store's transaction):
        # a test reads it to prove nothing is held across storage I/O.
        self.open_calls = 0
        self.progress_writes = 0
        self._lock = asyncio.Lock()

    async def _call(self) -> None:
        # A store call yields to the loop as a database round trip would.
        await asyncio.sleep(0)

    async def create(self, job: ArchiveJob) -> None:
        async with self._lock:
            self.open_calls += 1
            try:
                await self._call()
                if job.id in self.jobs:
                    raise ValueError(f"Job {job.id} exists")
                self.jobs[job.id] = job
            finally:
                self.open_calls -= 1

    async def get(self, job_id: str) -> ArchiveJob | None:
        await self._call()
        return self.jobs.get(job_id)

    async def list_for_user(self, user_id: str, *, now: datetime) -> list[ArchiveJob]:
        await self._call()
        found = [
            job
            for job in self.jobs.values()
            if job.user_id == user_id
            and job.status != EXPIRED
            and (job.expires_at is None or job.expires_at > now)
        ]
        return sorted(found, key=lambda job: (job.created_at, job.id), reverse=True)

    async def count_in_flight(self, user_id: str) -> int:
        await self._call()
        return sum(
            1 for job in self.jobs.values() if job.user_id == user_id and job.status in IN_FLIGHT
        )

    async def next_pending(self) -> ArchiveJob | None:
        await self._call()
        pending = [job for job in self.jobs.values() if job.status == PENDING]
        return min(pending, key=lambda job: (job.created_at, job.id), default=None)

    async def transition(
        self,
        job_id: str,
        from_statuses: tuple[str, ...],
        to_status: str,
        *,
        now: datetime,
        **fields: object,
    ) -> ArchiveJob | None:
        async with self._lock:
            self.open_calls += 1
            try:
                await self._call()
                job = self.jobs.get(job_id)
                if job is None or job.status not in from_statuses:
                    return None
                moved = replace(job, status=to_status, updated_at=now, **fields)  # type: ignore[arg-type]
                self.jobs[job_id] = moved
                return moved
            finally:
                self.open_calls -= 1

    async def report_progress(
        self,
        job_id: str,
        *,
        done_files: int,
        done_bytes: int,
        now: datetime,
        file_count: int | None = None,
        total_bytes: int | None = None,
    ) -> bool:
        async with self._lock:
            self.open_calls += 1
            try:
                await self._call()
                self.progress_writes += 1
                job = self.jobs.get(job_id)
                if job is None or job.status != RUNNING:
                    return False
                self.jobs[job_id] = replace(
                    job,
                    done_files=done_files,
                    done_bytes=done_bytes,
                    updated_at=now,
                    file_count=job.file_count if file_count is None else file_count,
                    total_bytes=job.total_bytes if total_bytes is None else total_bytes,
                )
                return True
            finally:
                self.open_calls -= 1

    async def delete(self, job_id: str) -> None:
        await self._call()
        self.jobs.pop(job_id, None)

    async def finished_until(self, now: datetime) -> list[ArchiveJob]:
        await self._call()
        return [
            job
            for job in self.jobs.values()
            if job.status in FINISHED and job.expires_at is not None and job.expires_at <= now
        ]

    async def running_idle_since(self, before: datetime) -> list[ArchiveJob]:
        await self._call()
        return [
            job for job in self.jobs.values() if job.status == RUNNING and job.updated_at < before
        ]

    async def delete_expired_before(self, before: datetime) -> int:
        await self._call()
        gone = [
            job.id
            for job in self.jobs.values()
            if job.status == EXPIRED and job.expires_at is not None and job.expires_at < before
        ]
        for job_id in gone:
            del self.jobs[job_id]
        return len(gone)

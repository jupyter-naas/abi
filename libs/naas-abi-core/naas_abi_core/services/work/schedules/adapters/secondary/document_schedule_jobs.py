"""The due index: `ScheduleJobs` on the work service's documents, which one tick reads each minute.

- **One document per active schedule,** `schedule_jobs/<schedule id>`, in the platform's partition: `schedule_id`, the
  schedule's `cron` and `timezone`, the `workspace` whose `Schedules` fires it, and `next_check`, an indexed UTC
  datetime: when the tick looks at it next. A schedule id is unique on the platform, so one index serves every
  workspace: `jobs()` lists every entry, by schedule id.
- **`register`** puts the entry with `next_check` = now: the tick reads the true next due time from the stored schedule
  and its cursor (`Schedules.next_run`), and the domain's cron rules decide what is due. **`remove`** deletes it; a
  missing entry does nothing.
- **For the tick:** `due(now, limit)` gives the entries whose `next_check` is not after now, oldest first, with the
  version read; `checked(entry, next_check)` writes the next one by CAS on that version, and `drop(entry)` deletes it by
  CAS. `failed(entry, next_check)` writes the next check of a fire that raised, by CAS too, and counts it (`failures`,
  for the tick's backoff); `checked` and `register` start the count again. A `register` (an edit, a resume) that came
  in between wins: the entry stays as it is, due now.
- **Portable values** (the document port's rules): `next_check` is a declared `datetime`, so it sorts and takes ranges
  on every adapter; the schedule id is a declared `int`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from naas_abi_core.services.document.DocumentPort import (
    DocumentNotFound,
    FieldSpec,
    Value,
    VersionConflict,
)
from naas_abi_core.services.work.schedules.domain.models import ScheduleJob
from naas_abi_core.services.work.store.documents import (
    Collection,
    Partition,
    Stored,
    WorkStore,
)

SCHEDULE_JOBS = Collection(
    "schedule_jobs",
    "platform",
    (
        FieldSpec(name="schedule_id", type="int", indexed=True),
        FieldSpec(name="next_check", type="datetime", indexed=True),
    ),
)
# The most due entries one read gives.
MAX_DUE = 1000


@dataclass(frozen=True)
class DueJob:
    """An entry of the due index, as the tick read it: `version` is what its CAS writes name."""

    schedule_id: int
    workspace: str
    cron: str
    timezone: str
    next_check: datetime
    version: int
    failures: int = 0


def _job_of(stored: Stored) -> ScheduleJob:
    data = stored.data
    return ScheduleJob(data["schedule_id"], data["cron"], data["timezone"])


def _due_of(stored: Stored) -> DueJob:
    data = stored.data
    return DueJob(
        data["schedule_id"],
        data["workspace"],
        data["cron"],
        data["timezone"],
        data["next_check"],
        stored.version,
        int(data.get("failures") or 0),
    )


class DocumentScheduleJobs:
    """ScheduleJobs of one workspace's `Schedules` (see the module's docstring): what it registers names `workspace`."""

    def __init__(
        self,
        store: WorkStore,
        workspace: str,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._store = store
        self._workspace = workspace
        self._clock = clock

    # ScheduleJobs

    async def register(self, job: ScheduleJob) -> None:
        await self._store.put(
            SCHEDULE_JOBS,
            str(job.schedule_id),
            Partition.platform(),
            {
                "schedule_id": job.schedule_id,
                "cron": job.cron,
                "timezone": job.timezone,
                "workspace": self._workspace,
                "next_check": self._clock(),
            },
        )

    async def remove(self, schedule_id: int) -> None:
        await self._store.delete(SCHEDULE_JOBS, str(schedule_id))

    async def jobs(self) -> list[ScheduleJob]:
        return [
            _job_of(stored)
            for stored in await self._store.all(
                SCHEDULE_JOBS, order_by=("schedule_id", "asc")
            )
        ]

    # The tick

    async def due(self, now: datetime, limit: int = 500) -> list[DueJob]:
        """The entries whose `next_check` is not after `now`, oldest first, at most `limit`."""
        found, _ = await self._store.find(
            SCHEDULE_JOBS,
            [("next_check", "lte", now)],
            order_by=("next_check", "asc"),
            limit=max(1, min(limit, MAX_DUE)),
        )
        return [_due_of(stored) for stored in found]

    async def checked(self, entry: DueJob, next_check: datetime) -> bool:
        """Writes the entry's next check, by CAS on the version read. False when it changed or went meanwhile (a
        `register` or a `remove` came in between): it stays as it is."""
        return await self._next(entry, next_check, 0)

    async def failed(self, entry: DueJob, next_check: datetime) -> bool:
        """Writes the next check of an entry whose fire raised, by CAS on the version read, with one more failure
        counted. False when it changed or went meanwhile: it stays as it is."""
        return await self._next(entry, next_check, entry.failures + 1)

    async def _next(self, entry: DueJob, next_check: datetime, failures: int) -> bool:
        data: dict[str, Value] = {
            "schedule_id": entry.schedule_id,
            "cron": entry.cron,
            "timezone": entry.timezone,
            "workspace": entry.workspace,
            "next_check": next_check,
        }
        if failures:
            data["failures"] = failures
        try:
            await self._store.put(
                SCHEDULE_JOBS,
                str(entry.schedule_id),
                Partition.platform(),
                data,
                if_version=entry.version,
            )
        except (VersionConflict, DocumentNotFound):
            return False
        return True

    async def drop(self, entry: DueJob) -> bool:
        """Deletes the entry, by CAS on the version read. False when it changed or went meanwhile."""
        try:
            await self._store.delete(
                SCHEDULE_JOBS, str(entry.schedule_id), if_version=entry.version
            )
        except (VersionConflict, DocumentNotFound):
            return False
        return True

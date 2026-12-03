"""Ports of the schedules domain. Adapters in `adapters/`, shared tests in `adapters/contracts/`."""

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol

from naas_abi_core.services.work.board.domain.models import FileUpload
from naas_abi_core.services.work.schedules.domain.models import (
    Schedule,
    ScheduleFile,
    ScheduleJob,
    Template,
)


class CronRules(Protocol):
    """When a cron expression is due, in a time zone. Five fields (minute, hour, day of month, month, day of week) with
    `*`, lists, ranges, steps and month and day names, or `@hourly`, `@daily`, `@weekly` (Sunday 00:00), `@monthly`,
    `@yearly`/`@annually`. Times follow the zone's daylight saving: a due time is a wall-clock time, one run each, and one
    a change skips is due just after the change."""

    def check(self, expression: str, timezone: str) -> None:
        """Raises InvalidSchedule, with what to change, for an expression or a zone that is wrong, or an expression that
        is never due."""
        ...

    def due(
        self, expression: str, timezone: str, after: datetime, count: int = 1
    ) -> list[datetime]:
        """The next `count` due times strictly after `after`, as UTC instants, oldest first."""
        ...

    def latest(
        self, expression: str, timezone: str, after: datetime, until: datetime
    ) -> datetime | None:
        """The latest due time in (`after`, `until`], or None."""
        ...

    def repeats(self, expression: str) -> bool:
        """Whether it can be due more than once a day."""
        ...


class ScheduleRepository(Protocol):
    """The schedules of one workspace. A schedule's id is unique on the platform; a read by id finds it in any
    project."""

    async def schedules(self) -> list[Schedule]:
        """Oldest first, with their files' metadata."""
        ...

    async def schedule(self, schedule_id: int) -> Schedule | None: ...

    async def ids(self) -> list[int]:
        """The id of every schedule, oldest first: no files, nothing else read."""
        ...

    async def add(
        self, draft: Schedule, uploads: Sequence[FileUpload] = ()
    ) -> Schedule:
        """Stores it under a new id (the draft's is ignored), with its files, all of it or none."""
        ...

    async def save(self, schedule: Schedule) -> Schedule:
        """Replaces everything but its files and its creation time, and gives the schedule as stored, with its new
        version. Raises LookupError for one that is gone, and ScheduleChanged for one stored since it was read (its
        `version`; 0 replaces whatever is stored)."""
        ...

    async def delete(self, schedule_id: int) -> None:
        """With its files."""
        ...

    async def add_files(
        self, schedule_id: int, uploads: Sequence[FileUpload], now: datetime
    ) -> list[ScheduleFile]:
        """All of them or none. Raises LookupError for a schedule that is gone."""
        ...

    async def file(self, file_id: int) -> ScheduleFile | None: ...

    async def delete_file(self, file_id: int) -> None: ...

    async def read_file(
        self, file_id: int, offset: int = 0, size: int | None = None
    ) -> bytes | None:
        """From `offset`, `size` bytes at most (all without it); None for a file that is gone."""
        ...


class OwnerAccess(Protocol):
    """Whether a schedule's owner still works on its project: a run makes a task that is theirs, so it can't run while
    they don't. The work service's access port binds it to IAM."""

    async def works_on(self, principal_id: str, project_id: int) -> bool: ...


class ScheduleJobs(Protocol):
    """What fires the schedules: one job for each active schedule, at the due times of its cron expression in its zone.
    A job calls `Schedules.fire` with the schedule's id, at least once for each due time: a fire is safe to repeat."""

    async def register(self, job: ScheduleJob) -> None:
        """Adds the job of a schedule, or changes its times."""
        ...

    async def remove(self, schedule_id: int) -> None:
        """No more job for the schedule. Removing one that is not there does nothing."""
        ...

    async def jobs(self) -> list[ScheduleJob]:
        """Every registered job, by schedule id."""
        ...


class TaskMaker(Protocol):
    """The board, as runs see it."""

    async def check(self, template: Template) -> Template:
        """The template as a run would use it: each field checked as creating a task checks it, the workflow and column
        filled in when missing. Raises InvalidSchedule with the reason."""
        ...

    async def create(
        self,
        template: Template,
        title: str,
        schedule_id: int,
        scheduled_for: datetime,
        files: Sequence[FileUpload],
        owner_id: str | None = None,
    ) -> int:
        """Creates the task, in the template's start column, with its files, owned by `owner_id`, and gives its id. A
        repeat for the same schedule and due time gives the task made before. Raises RunFailed with the reason when the
        board refuses."""
        ...

    async def existing(self, schedule_id: int, scheduled_for: datetime) -> int | None:
        """The task this schedule made for this due time, archived or not, or None: a run looks before it creates, so a
        run whose outcome was never saved doesn't make a second task for the same due time."""
        ...

    async def open(self, task_id: int) -> bool:
        """Whether the task is on the board and not finished: not archived, not in its workflow's final column. A task
        that is gone is closed."""
        ...

"""Schedules: each due time of a cron expression creates a fresh task from the schedule's template.

In one process, changes happen one at a time (`_edits`), and so do the runs of one schedule (a lock for each): a run
holds only its own schedule's lock while the board creates its task, never the changes, which stay quick. Across
processes, the store refuses a save of a schedule changed since it was read (`ScheduleChanged`): a change by hand is
refused, and its caller reads it again; a run's outcome is saved again on top of what the schedule is by then, so an
edit made meanwhile is kept.

What fires a schedule is a job (`ScheduleJobs`), at least once for each due time. Nothing is made twice for one due
time: a run skips while the latest task it made is open, looks for the task of its due time before it creates one, and
the board finds that task when a repeat creates it again. Times come from the injected clock."""

import asyncio
import dataclasses
import logging
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime, timedelta
from typing import Any

from naas_abi_core.services.work.board.domain.models import FileUpload
from naas_abi_core.services.work.schedules.domain.files import prepare
from naas_abi_core.services.work.schedules.domain.models import (
    MAX_TITLE,
    InvalidSchedule,
    LastRun,
    RunFailed,
    Schedule,
    ScheduleBusy,
    ScheduleChanged,
    ScheduleFile,
    ScheduleFileNotFound,
    ScheduleJob,
    ScheduleNotFound,
    Template,
)
from naas_abi_core.services.work.schedules.domain.titles import run_title
from naas_abi_core.services.work.schedules.ports import (
    CronRules,
    OwnerAccess,
    ScheduleJobs,
    ScheduleRepository,
    TaskMaker,
)

log = logging.getLogger(__name__)

# A run this long after its due time, or after another one it passed over, catches up with what it missed.
LATE = timedelta(minutes=2)
# Why the work service paused a schedule whose owner lost its project.
OWNER_LOST = "Paused: its owner no longer works on its project."
NOT_THEIRS = "Its owner no longer works on its project, and its runs make tasks that are theirs: share the project with them again."
PREVIEW = 3
TEMPLATE_FIELDS = {field.name for field in dataclasses.fields(Template)}
NEW_BRANCH_NAMED = (
    "A schedule's new branch is named after each run's task (<id>-<slug>): a fixed name would collide from the second "
    "run on. Leave its name empty."
)
# Saves of a run's outcome that lose to another process's change before it gives up.
RECORD_ATTEMPTS = 10


def _now() -> datetime:
    return datetime.now(UTC)


class Schedules:
    def __init__(
        self,
        repository: ScheduleRepository,
        cron: CronRules,
        tasks: TaskMaker,
        clock: Callable[[], datetime] = _now,
        owners: OwnerAccess | None = None,
        jobs: ScheduleJobs | None = None,
    ) -> None:
        """`owners` says whether a schedule's owner still works on its project: without it, they always do. `jobs`
        fire the active schedules at their due times: without them, `run_due` runs what is due."""
        self._repository = repository
        self._cron = cron
        self._tasks = tasks
        self._clock = clock
        self._owners = owners
        self._jobs = jobs
        self._edits = asyncio.Lock()
        self._running: dict[int, asyncio.Lock] = {}
        self._listeners: list[Callable[[], None]] = []

    def on_change(self, listener: Callable[[], None]) -> None:
        """Hears each change to a schedule, an outcome included."""
        self._listeners.append(listener)

    def _changed(self) -> None:
        for listener in self._listeners:
            listener()

    def still(self) -> AbstractAsyncContextManager[None]:
        """Holds every change to schedules while entered (not their runs, which take their own locks): saving a workflow
        checks which schedules start in a column it removes, then saves, with none made or edited into that column in
        between. Quick, whatever the board is doing: a run never holds it while the board creates its task. In one
        process only."""
        return self._edits

    def _run_lock(self, schedule_id: int) -> asyncio.Lock:
        return self._running.setdefault(schedule_id, asyncio.Lock())

    def _forget_lock(self, schedule_id: int) -> None:
        """The run lock of a schedule that is gone, unless a run still holds it."""
        lock = self._running.get(schedule_id)
        if lock is not None and not lock.locked():
            del self._running[schedule_id]

    # Reading

    async def schedules(self) -> list[Schedule]:
        return await self._repository.schedules()

    async def schedule(self, schedule_id: int) -> Schedule:
        if (schedule := await self._repository.schedule(schedule_id)) is None:
            raise ScheduleNotFound(schedule_id)
        return schedule

    async def ids(self) -> list[int]:
        """Which schedules exist: what the board asks to tell a task whose schedule was deleted."""
        return await self._repository.ids()

    def next_run(self, schedule: Schedule) -> datetime | None:
        """Its next due time, None while it is paused or when its expression or zone can't be read any more (a zone the
        machine's time zone data lost): one schedule never breaks the board. One already past runs at the next fire."""
        if schedule.paused:
            return None
        try:
            return self._due(schedule)
        except InvalidSchedule:
            return None

    def preview(
        self, expression: str, timezone: str, count: int = PREVIEW
    ) -> list[datetime]:
        """The next due times of an expression in a zone. Raises InvalidSchedule, with why."""
        self._cron.check(expression.strip(), timezone.strip())
        return self._cron.due(
            expression.strip(), timezone.strip(), self._clock(), count
        )

    def _due(self, schedule: Schedule) -> datetime | None:
        due = self._cron.due(schedule.cron, schedule.timezone, schedule.cursor, 1)
        return due[0] if due else None

    # Changing

    async def create(
        self,
        template: Template,
        cron: str,
        timezone: str,
        uploads: Sequence[FileUpload] = (),
        paused: bool = False,
        owner_id: str | None = None,
    ) -> Schedule:
        """Nothing is created at once: the first run is the first due time after now. It belongs to `owner_id`, its
        creator's principal id, and so do the tasks its runs make. Raises InvalidSchedule."""
        cron, timezone = cron.strip(), timezone.strip()
        async with self._edits:
            checked = await self._checked(template, cron, timezone)
            files = prepare(None, [], uploads)
            now = self._clock()
            schedule = await self._repository.add(
                Schedule(
                    0, checked, cron, timezone, now, now, now, paused, owner_id=owner_id
                ),
                files,
            )
            await self._job(schedule.id)
        self._changed()
        return schedule

    async def owned_by(self, owner_id: str) -> list[Schedule]:
        return [s for s in await self._repository.schedules() if s.owner_id == owner_id]

    async def owners(self) -> set[str]:
        """Everyone who owns a schedule."""
        return {
            s.owner_id
            for s in await self._repository.schedules()
            if s.owner_id is not None
        }

    async def hand_over(
        self, schedule_id: int, owner_id: str, project_id: int | None = None
    ) -> Schedule:
        """It and the tasks its runs make from now on belong to `owner_id`. Raises ScheduleNotFound, or ScheduleChanged
        when another process changed it meanwhile, or when it is no longer in `project_id` (see `edit`). Why the work
        service paused it (its owner lost its project) was about the owner before: it goes, and the next fire says it
        again if it holds."""
        async with self._edits:
            stored = await self._in_project(schedule_id, project_id)
            schedule = await self._repository.save(
                dataclasses.replace(stored, owner_id=owner_id, paused_reason=None)
            )
        self._changed()
        return schedule

    async def edit(
        self,
        schedule_id: int,
        changes: Mapping[str, Any],
        version: int | None = None,
        project_id: int | None = None,
    ) -> Schedule:
        """Changes future runs only: any template field by its name, `cron` and `timezone`. New times start from now.
        Changing the project chooses its workflow again, and changing the workflow chooses the first column again,
        unless the edit names them too. `version`: the version the caller read; a schedule stored since is
        ScheduleChanged. `project_id`: the project the caller's rights were checked on; a schedule moved since is
        ScheduleChanged. Raises ScheduleNotFound, InvalidSchedule or ScheduleChanged, and changes nothing then."""
        unknown = sorted(set(changes) - TEMPLATE_FIELDS - {"cron", "timezone"})
        if unknown or not changes:
            raise InvalidSchedule(
                f"{', '.join(unknown)} can't be changed here."
                if unknown
                else "Nothing to change: name a field."
            )
        async with self._edits:
            schedule = await self.schedule(schedule_id)
            _expect(schedule, version, project_id)
            changes = dict(changes)
            # A project has its own workflow and a workflow its own columns: what hangs on a field that changes is
            # chosen again (the project's workflow, its first column) unless the same edit says otherwise.
            if (
                "project_id" in changes
                and changes["project_id"] != schedule.template.project_id
            ):
                changes.setdefault("workflow_id", None)
            if (
                "workflow_id" in changes
                and changes["workflow_id"] != schedule.template.workflow_id
            ):
                changes.setdefault("stage", None)
            cron = str(changes.get("cron", schedule.cron)).strip()
            timezone = str(changes.get("timezone", schedule.timezone)).strip()
            template = dataclasses.replace(
                schedule.template,
                **{k: v for k, v in changes.items() if k in TEMPLATE_FIELDS},
            )
            checked = await self._checked(template, cron, timezone)
            now = self._clock()
            # Other times, other next run: what the old ones left pending is not run.
            cursor = (
                now
                if (cron, timezone) != (schedule.cron, schedule.timezone)
                else schedule.cursor
            )
            edited = await self._repository.save(
                dataclasses.replace(
                    schedule,
                    template=checked,
                    cron=cron,
                    timezone=timezone,
                    cursor=cursor,
                    updated_at=now,
                )
            )
            await self._job(schedule_id)
        self._changed()
        return edited

    async def pause(self, schedule_id: int, project_id: int | None = None) -> Schedule:
        """`project_id`: as for `edit`."""
        async with self._edits:
            schedule = await self._in_project(schedule_id, project_id)
            if schedule.paused:
                return schedule
            paused = await self._repository.save(
                dataclasses.replace(schedule, paused=True, updated_at=self._clock())
            )
            await self._job(schedule_id)
        self._changed()
        return paused

    async def _owner_lost(self, schedule_id: int) -> bool:
        """Pauses an active schedule whose owner no longer works on its project, with the reason: decided on the schedule
        as it is now, owner included, so a hand over just made isn't paused for the owner before. Whether it paused it.
        Raises ScheduleChanged when another process changed it meanwhile: the run does not go on for an owner who may
        have lost its project, and the next fire looks again."""
        async with self._edits:
            schedule = await self._repository.schedule(schedule_id)
            if (
                schedule is None
                or schedule.paused
                or await self._owner_works_on(schedule)
            ):
                return False
            try:
                await self._repository.save(
                    dataclasses.replace(
                        schedule,
                        paused=True,
                        paused_reason=OWNER_LOST,
                        updated_at=self._clock(),
                    )
                )
            except ScheduleChanged:
                raise ScheduleChanged(
                    f"Schedule {schedule_id} changed while its owner's access was checked: it runs at the next fire."
                ) from None
            await self._job(schedule_id)
        log.info("schedule %d paused: %s", schedule_id, OWNER_LOST)
        return True

    async def _owner_back(self, schedule_id: int) -> bool:
        """Drops OWNER_LOST once its owner works on its project again: it stays paused, for them to resume. Whether it did."""
        async with self._edits:
            schedule = await self._repository.schedule(schedule_id)
            if (
                schedule is None
                or schedule.paused_reason != OWNER_LOST
                or not await self._owner_works_on(schedule)
            ):
                return False
            try:
                await self._repository.save(
                    dataclasses.replace(
                        schedule, paused_reason=None, updated_at=self._clock()
                    )
                )
            except ScheduleChanged:
                return False
        log.info("schedule %d: its owner works on its project again", schedule_id)
        return True

    async def owner_back(self, schedule_id: int) -> bool:
        """Drops the reason of a schedule paused for its owner once the owner works on its project again (it stays
        paused, for a person to resume): what `sync_jobs` does for each schedule, for one. Whether it did."""
        back = await self._owner_back(schedule_id)
        if back:
            self._changed()
        return back

    async def resume(self, schedule_id: int, project_id: int | None = None) -> Schedule:
        """Runs missed while paused are not caught up: the next one is the next due time after now. Refused while its
        owner doesn't work on its project. `project_id`: as for `edit`."""
        async with self._edits:
            schedule = await self._in_project(schedule_id, project_id)
            if not schedule.paused:
                return schedule
            if not await self._owner_works_on(schedule):
                raise InvalidSchedule(NOT_THEIRS)
            now = self._clock()
            resumed = await self._repository.save(
                dataclasses.replace(
                    schedule,
                    paused=False,
                    paused_reason=None,
                    cursor=now,
                    updated_at=now,
                )
            )
            await self._job(schedule_id)
        self._changed()
        return resumed

    async def delete(self, schedule_id: int, project_id: int | None = None) -> None:
        """The tasks it made stay: they remember its id, and the board says it is gone. `project_id`: as for `edit`."""
        async with self._edits:
            await self._in_project(schedule_id, project_id)
            await self._repository.delete(schedule_id)
            await self._job(schedule_id)
        self._forget_lock(schedule_id)
        self._changed()

    async def _in_project(self, schedule_id: int, project_id: int | None) -> Schedule:
        """The schedule, read while its change's lock is held: ScheduleChanged when it is no longer in `project_id`,
        the project its caller's rights were checked on (a move saved first)."""
        schedule = await self.schedule(schedule_id)
        _expect(schedule, None, project_id)
        return schedule

    async def _checked(self, template: Template, cron: str, timezone: str) -> Template:
        self._cron.check(cron, timezone)
        title = template.title.strip()
        if not title or len(title) > MAX_TITLE:
            raise InvalidSchedule(
                f"A schedule's title needs 1 to {MAX_TITLE} characters: each run adds its date."
            )
        target, new_from = (
            (template.target or "").strip() or None,
            (template.new_from or "").strip() or None,
        )
        if template.new_branch and target:
            raise InvalidSchedule(NEW_BRANCH_NAMED)
        return await self._tasks.check(
            dataclasses.replace(template, title=title, target=target, new_from=new_from)
        )

    # Jobs

    async def _job(self, schedule_id: int) -> None:
        """Its job after a change, as the schedule is stored now: registered while it is active, with its times; removed
        while it is paused or gone. Called while changes are held (`_edits`), after the schedule is saved: a stop in
        between leaves a job that `sync_jobs` puts right, and a fire of a paused schedule does nothing."""
        if self._jobs is None:
            return
        schedule = await self._repository.schedule(schedule_id)
        if schedule is None or schedule.paused:
            await self._jobs.remove(schedule_id)
        else:
            await self._jobs.register(
                ScheduleJob(schedule.id, schedule.cron, schedule.timezone)
            )

    async def sync_jobs(
        self, jobs: Sequence[ScheduleJob] | None = None, *, others: bool = True
    ) -> int:
        """Puts the jobs right: a job for each active schedule, with its times, and none for a paused one or one that is
        gone. Also drops the reason of a schedule paused for its owner once the owner works on its project again: a
        paused schedule has no job to fire it. Run it at start and whenever sharing changes. Safe to repeat. How many
        jobs it changed.

        `jobs`: the registered jobs, when the caller read them once for many (`ScheduleJobs.jobs()` otherwise).
        `others`: whether it also removes the jobs of other schedules that are gone everywhere, each one read by id;
        a caller that syncs every workspace (the work host) does that once for all, and passes False."""
        if self._jobs is None:
            return 0
        changed = 0
        registered = {
            job.schedule_id: job
            for job in (await self._jobs.jobs() if jobs is None else jobs)
        }
        listed = await self._repository.schedules()
        for schedule in listed:
            if schedule.paused_reason == OWNER_LOST and await self._owner_back(
                schedule.id
            ):
                self._changed()
            wanted = ScheduleJob(schedule.id, schedule.cron, schedule.timezone)
            if schedule.paused and schedule.id in registered:
                await self._jobs.remove(schedule.id)
                changed += 1
            elif not schedule.paused and registered.get(schedule.id) != wanted:
                await self._jobs.register(wanted)
                changed += 1
        own = {schedule.id for schedule in listed}
        for schedule_id in sorted(registered.keys() - own) if others else ():
            # Jobs reach every workspace: only one whose schedule is gone everywhere goes.
            if await self._repository.schedule(schedule_id) is None:
                await self._jobs.remove(schedule_id)
                changed += 1
        return changed

    # Files: they follow a task's rules, and runs copy them to their task

    async def add_files(
        self,
        schedule_id: int,
        uploads: Sequence[FileUpload],
        project_id: int | None = None,
    ) -> list[ScheduleFile]:
        """All of them or none, for the runs to come. `project_id`: as for `edit`."""
        if not uploads:
            raise InvalidSchedule("Choose at least one file to attach.")
        async with self._edits:
            schedule = await self._in_project(schedule_id, project_id)
            try:
                added = await self._repository.add_files(
                    schedule_id,
                    prepare(schedule_id, schedule.files, uploads),
                    self._clock(),
                )
            except LookupError:
                raise ScheduleNotFound(schedule_id) from None
        self._changed()
        return added

    async def remove_file(
        self, schedule_id: int, file_id: int, project_id: int | None = None
    ) -> ScheduleFile:
        """`project_id`: as for `edit`."""
        async with self._edits:
            file = await self._file_of(schedule_id, file_id, project_id)
            await self._repository.delete_file(file.id)
        self._changed()
        return file

    async def read_file(
        self,
        schedule_id: int,
        file_id: int,
        offset: int = 0,
        size: int | None = None,
        project_id: int | None = None,
    ) -> tuple[ScheduleFile, bytes]:
        """A file of the schedule and its contents from `offset`: `size` bytes at most, all without it. `project_id`:
        the project the caller's rights were checked on; a schedule read in another one is ScheduleChanged."""
        file = await self._file_of(schedule_id, file_id, project_id)
        data = await self._repository.read_file(file.id, offset, size)
        if data is None:
            raise ScheduleFileNotFound("No such file.")
        return file, data

    async def _file_of(
        self, schedule_id: int, file_id: int, project_id: int | None = None
    ) -> ScheduleFile:
        # An unknown schedule says so.
        schedule = await self._in_project(schedule_id, project_id)
        if (file := next((f for f in schedule.files if f.id == file_id), None)) is None:
            raise ScheduleFileNotFound("No such file.")
        return file

    # Runs

    async def run_now(
        self, schedule_id: int, project_id: int | None = None
    ) -> Schedule:
        """Creates a task now, under the rules of a due run, and leaves the next due time alone. Raises ScheduleBusy
        naming the open task of the last run, and RunFailed, with the reason, when the board refuses (recorded too).
        When the board or the store did not answer, its error goes out and nothing is recorded. `project_id`: the
        project the caller's rights were checked on; a schedule read in another one is ScheduleChanged, and the task is
        made in the project of the schedule this run read."""
        async with self._run_lock(schedule_id):
            schedule = await self._in_project(schedule_id, project_id)
            if not await self._owner_works_on(schedule):
                raise InvalidSchedule(NOT_THEIRS)
            if schedule.latest_task is not None and await self._tasks.open(
                schedule.latest_task
            ):
                raise ScheduleBusy(schedule.latest_task)
            now = self._clock()
            last, latest_task = await self._made(schedule, now, now, False)
            ran = await self._record(
                schedule_id, last, latest_task, read_latest=schedule.latest_task
            )
        if (
            ran is None
        ):  # deleted while its task was made: the task stays, as a deleted schedule's do
            raise ScheduleNotFound(schedule_id)
        self._changed()
        if last.task_id is None:
            raise RunFailed(last.outcome.removeprefix("failed: "))
        return ran

    async def fire(
        self, schedule_id: int, at: datetime | None = None
    ) -> Schedule | None:
        """What a schedule's job calls at a due time: runs the schedule once if a due time passed, for the latest such
        time, as `run_due` does for each schedule. `at` is the time the job was due to fire: when this clock is behind
        it, the run takes `at` as now, so a job that fires early by this clock still runs. Safe to repeat: a second fire
        for the same due time makes no second task. The schedule as it is then; None when it is gone. Raises when the
        store or the board did not answer, or the schedule changed while its owner was checked: nothing is recorded, the
        due time stays, and the job fires again."""
        async with self._run_lock(schedule_id):
            schedule, ran = await self._fire(schedule_id, at)
        if schedule is None:
            self._forget_lock(schedule_id)
        if ran:
            self._changed()
        return schedule

    async def _fire(
        self, schedule_id: int, at: datetime | None
    ) -> tuple[Schedule | None, bool]:
        """`fire`, under the schedule's run lock: the schedule then, and whether it changed."""
        listed = await self._repository.schedule(schedule_id)
        if listed is None:
            return None, False
        if listed.paused:
            back = listed.paused_reason == OWNER_LOST and await self._owner_back(
                schedule_id
            )
            return await self._repository.schedule(schedule_id), back
        if await self._owner_lost(schedule_id):
            return await self._repository.schedule(schedule_id), True
        schedule, ran = await self._run_due(schedule_id, at)
        if schedule is None:  # paused or deleted meanwhile
            schedule = await self._repository.schedule(schedule_id)
        return schedule, ran

    async def run_due(self) -> datetime | None:
        """Runs every active schedule that has a due time passed, once each: one task, for the latest such time, however
        many it passed over. Gives the next due time of the active schedules, None without any. First pauses, with the
        reason, every active schedule whose owner no longer works on its project, and drops that reason from one whose
        owner works on it again: run it whenever sharing changes too."""
        wake: datetime | None = None
        changed = False
        for listed in await self._repository.schedules():
            if listed.paused:
                if listed.paused_reason == OWNER_LOST:
                    try:
                        changed = await self._owner_back(listed.id) or changed
                    except (
                        Exception
                    ):  # the access port did not answer: said again at the next run
                        log.exception(
                            "could not look at schedule %d's owner", listed.id
                        )
                continue
            async with self._run_lock(listed.id):
                try:
                    if await self._owner_lost(listed.id):
                        changed = True
                        continue
                    schedule, ran = await self._run_due(listed.id)
                except Exception:  # a board that did not answer, a store that failed: the others still run
                    log.exception("could not run schedule %d", listed.id)
                    continue
            changed = changed or ran
            if (
                schedule is not None
                and (next_due := self.next_run(schedule)) is not None
                and (wake is None or next_due < wake)
            ):
                wake = next_due
        if changed:
            self._changed()
        return wake

    async def _run_due(
        self, schedule_id: int, at: datetime | None = None
    ) -> tuple[Schedule | None, bool]:
        """The schedule as it is now (None: gone or paused meanwhile) and whether a run changed it. Raises when the store
        or the board did not answer: nothing is recorded, and the cursor stays."""
        schedule = await self._repository.schedule(schedule_id)
        if schedule is None or schedule.paused:
            return None, False
        now = self._clock() if at is None else max(self._clock(), at)
        try:
            latest = self._cron.latest(
                schedule.cron, schedule.timezone, schedule.cursor, now
            )
        except (
            InvalidSchedule
        ) as unreadable:  # a zone the machine's data lost: said once, not at every wake
            outcome = f"failed: {unreadable}"
            if schedule.last_run is not None and schedule.last_run.outcome == outcome:
                return schedule, False
            return await self._record(
                schedule_id,
                LastRun(now, now, None, outcome),
                schedule.latest_task,
                read_latest=schedule.latest_task,
            ), True
        if latest is None:
            return schedule, False
        due = self._due(schedule)
        missed = (due is not None and due < latest) or now - latest > LATE
        last, latest_task = await self._made(schedule, latest, now, missed)
        return await self._record(
            schedule_id,
            last,
            latest_task,
            cursor=latest,
            read_latest=schedule.latest_task,
        ), True

    async def _record(
        self,
        schedule_id: int,
        last: LastRun,
        latest_task: int | None,
        cursor: datetime | None = None,
        read_latest: int | None = None,
    ) -> Schedule | None:
        """Saves what a run came to on top of the schedule as it is now, by CAS: an edit, a pause or a resume made while
        the run was going stays, and a save that loses to another one reads again and saves again. The cursor never goes
        back. `read_latest` is the latest task the run read: when another run (another process) recorded a task since,
        the newer of the two stays the one that later runs wait for. None for a schedule deleted meanwhile."""
        for _ in range(RECORD_ATTEMPTS):
            async with self._edits:
                if (fresh := await self._repository.schedule(schedule_id)) is None:
                    return None
                try:
                    return await self._repository.save(
                        dataclasses.replace(
                            fresh,
                            last_run=last,
                            latest_task=_latest(
                                fresh.latest_task, read_latest, latest_task
                            ),
                            cursor=max(fresh.cursor, cursor or fresh.cursor),
                        )
                    )
                except LookupError:
                    return None
                except ScheduleChanged:
                    continue
        raise ScheduleChanged(
            f"Schedule {schedule_id} kept changing while its run was saved: the next fire saves it."
        )

    async def _made(
        self, schedule: Schedule, due: datetime, now: datetime, caught_up: bool
    ) -> tuple[LastRun, int | None]:
        """What the run for `due` came to, and the schedule's latest task after it: its task created or found, skipped for
        an open one, or why the board refused it (`RunFailed`). Any other error goes out: the board or the store did not
        answer, and the run is done again, which finds a task the board made before it failed."""
        if schedule.latest_task is not None and await self._tasks.open(
            schedule.latest_task
        ):
            return LastRun(
                due,
                now,
                schedule.latest_task,
                f"skipped: #{schedule.latest_task} still open",
            ), schedule.latest_task
        try:
            # A run whose outcome was never saved (the store failed, the process stopped) made its task already.
            task_id = await self._tasks.existing(
                schedule.id, due
            ) or await self._create(schedule, due, now)
        except RunFailed as refused:
            return LastRun(due, now, None, f"failed: {refused}"), schedule.latest_task
        outcome = "caught up" if caught_up else f"created #{task_id}"
        return LastRun(due, now, task_id, outcome), task_id

    async def _owner_works_on(self, schedule: Schedule) -> bool:
        if self._owners is None or schedule.owner_id is None:
            return True
        return await self._owners.works_on(
            schedule.owner_id, schedule.template.project_id
        )

    async def _create(self, schedule: Schedule, due: datetime, now: datetime) -> int:
        files = []
        for file in schedule.files:
            if (data := await self._repository.read_file(file.id)) is None:
                raise RunFailed(f"{file.name} can't be read.")
            files.append(FileUpload(file.name, file.content_type, data))
        title = run_title(
            schedule.template.title,
            due,
            schedule.timezone,
            now,
            self._cron.repeats(schedule.cron),
        )
        return await self._tasks.create(
            schedule.template, title, schedule.id, due, files, schedule.owner_id
        )


def _expect(schedule: Schedule, version: int | None, project_id: int | None) -> None:
    """Refuses a change of a schedule stored, or moved to another project, since the caller read it."""
    if version is not None and schedule.version != version:
        raise ScheduleChanged(
            f"Schedule {schedule.id} changed since it was read: read it again."
        )
    if project_id is not None and schedule.template.project_id != project_id:
        raise ScheduleChanged(
            f"Schedule {schedule.id} moved to another project since it was read: read it again."
        )


def _latest(stored: int | None, read: int | None, made: int | None) -> int | None:
    """The latest task to keep: the run's, unless another run recorded a task since this one read it; then the newer
    of the two (task ids grow), or the stored one when this run made none."""
    if stored == read:
        return made
    if made == read:
        return stored
    return max(task for task in (stored, made) if task is not None)

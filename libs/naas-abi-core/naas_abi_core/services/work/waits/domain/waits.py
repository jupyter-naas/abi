"""The waits service: the open waits now, their history and each task's working time, recorded as the board and the agent sessions
change (never by polling), and the waiting KPI.

Each change of the board or the agent sessions calls `changed`: the facts are read again, once for a burst, and the history
follows them. A wait opens when it appears, at its `since` but never before the API's start; it closes when it goes, and
when it moves (another kind, task, project or workspace under the same id), it closes and opens again where it is now; a
wait on someone else hands over. A task works while one of its agents works. After the start, what the history holds
open is kept in memory too, so a read writes only what changed; a failed read or write drops that copy, and the next
read starts again from the history.

When the API starts, the waits and working spans the last run left open are reconciled against the live snapshot: one
still there carries on, one gone is closed when the last run was last alive. The agent session service needs a little while to report
after a start, so one not seen yet is given `settle` seconds before it counts as gone. The time the API was down counts
as neither working nor waiting: the stats only count the time of each run, which a heartbeat every `alive_every` seconds
records (and `stop` once more). A failure at the start is logged and never keeps the API from serving: the next change
reads again. Once stopped, changes read nothing.

Some waits come with time alone: an agent working in the background waits on you once its patience runs out.
After each read, a timer is set for the next such moment, and reads again then: never polling, and never later than
that.

The projects with a task agent working are kept from each read too (`working_projects`), with when each was last seen
working (`last_worked`), and so is each project with the people whose tasks work there (`working_people`,
`last_worked_people`): `on_work` listeners hear when they change, and a project quiet for a person wakes that person's
coordinator to suggest their next task.

A read is a read of whole boards, so it comes some time after the change (`after`, and `REST` while changes go on). Two
things do not wait for it. An agent's turn may start and end between two reads: whoever hears that it works says so
(`worked`), and no turn is missed. And an agent that stopped working may wait on a person: `changed(soon=True)` cuts the
rest, so that the wait opens `after` seconds later. What the history holds is what the reads saw: a wait or a turn that
starts and ends between two of them is not in it."""

import asyncio
import contextlib
import dataclasses
import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from naas_abi_core.services.work.waits.domain.models import (
    Facts,
    Hand,
    InvalidStatsRange,
    Route,
    StatsReport,
    TaskPlace,
    Wait,
    WaitKind,
    WaitSpan,
)
from naas_abi_core.services.work.waits.domain.rules import (
    BACKGROUND_PATIENCE,
    next_change,
    open_waits,
    working_tasks,
    workspace_of,
)
from naas_abi_core.services.work.waits.domain.stats import days_of, range_stats
from naas_abi_core.services.work.waits.ports import (
    ProjectPlaces,
    WaitFacts,
    WaitHistory,
)

log = logging.getLogger(__name__)

# After a read of the facts, the next one waits this many times as long as it took, REST_AT_MOST seconds at most.
REST = 4
REST_AT_MOST = 10.0


def on_you(wait: Wait) -> Route:
    """Whom a wait is on without coordinators: you."""
    return Route()


def utc_now() -> datetime:
    return datetime.now(UTC)


def time_zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as error:
        raise InvalidStatsRange(
            f"Unknown timezone {name!r}: give an IANA name like Europe/Paris."
        ) from error


class Waits:
    def __init__(
        self,
        facts: WaitFacts,
        history: WaitHistory,
        places: ProjectPlaces,
        clock: Callable[[], datetime] = utc_now,
        on: Callable[[Wait], Route] = on_you,
        settle: float = 45.0,
        alive_every: float = 60.0,
        after: float = 0.0,
    ) -> None:
        self._facts = facts
        self._history = history
        self._places = places
        self._clock = clock
        self._on = on
        self._settle = settle
        self._alive_every = alive_every
        self._after = after
        self._listeners: list[Callable[[], None]] = []
        self._work_listeners: list[Callable[[], None]] = []
        self._open: tuple[Wait, ...] = ()
        self._busy: frozenset[int] = (
            frozenset()
        )  # the projects with a task agent working, as of the latest read
        self._told_busy: frozenset[int] = frozenset()
        self._worked: dict[
            int, datetime
        ] = {}  # when each project was last seen working, this run
        # The same, by project and the person whose task works there: a project is quiet for each person apart.
        self._busy_people: frozenset[tuple[int, str]] = frozenset()
        self._told_people: frozenset[tuple[int, str]] = frozenset()
        self._worked_people: dict[tuple[int, str], datetime] = {}
        self._started: datetime | None = None
        self._hurry = False  # someone waits for the reads (`settled`): they don't rest
        # When a read was asked for soon, on the loop's clock.
        self._soon: float | None = None
        # One of the two changed: a rest looks at them again.
        self._woken = asyncio.Event()
        self._stopped = False
        self._last_alive: datetime | None = None  # of the run before this one
        # What the history holds open, by wait id, and the tasks it holds working: None until read from it.
        self._recorded: dict[str, WaitSpan] | None = None
        self._working: set[int] | None = None
        self._seen: set[str] = (
            set()
        )  # waits and working tasks seen this run: gone, they close now
        self._closed: dict[
            str, datetime
        ] = {}  # when each wait last closed this run: it never reopens before
        self._lock = asyncio.Lock()
        self._dirty = False
        self._worker: asyncio.Task[None] | None = None
        self._timers: list[asyncio.Task[None]] = []
        self._next: tuple[datetime, asyncio.Task[None]] | None = (
            None  # the next change time alone brings, its timer
        )
        self._announcing = False
        self._announced: tuple[Wait, ...] = ()

    # Listening

    def on_change(self, listener: Callable[[], None]) -> None:
        """Called when the open waits changed."""
        self._listeners.append(listener)

    def on_work(self, listener: Callable[[], None]) -> None:
        """Called when the projects with a task agent working changed (`working_projects`), or one worked (`worked`)."""
        self._work_listeners.append(listener)

    def working_projects(self) -> frozenset[int]:
        """The projects with at least one task agent working, as of the latest read (`working_tasks`)."""
        return self._busy

    def last_worked(self) -> dict[int, datetime]:
        """When each project was last seen with a task agent working this run, by id: the latest read that found one
        working, or that found it stopped (it worked until then), or the latest report of one (`worked`), so that a burst
        that started and stopped between two reads counts. A project not seen working this run is left out."""
        return dict(self._worked)

    def working_people(self) -> frozenset[tuple[int, str]]:
        """Each project with a person whose task has an agent working there, as of the latest read: `(project, person)`.
        A task with no owner counts for nobody."""
        return self._busy_people

    def last_worked_people(self) -> dict[tuple[int, str], datetime]:
        """When each person's tasks of a project were last seen with an agent working this run, by `(project, person)`,
        as `last_worked` counts a project."""
        return dict(self._worked_people)

    def open(self) -> list[Wait]:
        """The open waits, as of the latest change, by id."""
        return list(self._open)

    def on_since(self) -> dict[str, datetime]:
        """When the history counts each open wait's time on whom it waits (`on`) from, by id: when it opened (its
        `since`, but not before this run, a background wait once its patience ran out, a wait that moved from its move)
        or its latest hand-over. What a live count adds to the stats from."""
        recorded = self._recorded or {}
        return {
            wait.id: recorded[wait.id].hands[-1].start
            for wait in self._open
            if wait.id in recorded
        }

    async def start(self) -> None:
        """Records this run of the API and reconciles what the last one left open; then heartbeats. Never raises: a
        failure is logged, and the next change tries again."""
        now = self._now()
        self._started = now
        try:
            before = await self._history.begin(now)
            self._last_alive = before.alive if before else now
        except Exception:
            log.exception("could not record the API's start for the waits")
            self._last_alive = now
        await self._refresh_logged()
        loop = asyncio.get_running_loop()
        self._timers.append(loop.create_task(self._settled_after()))
        self._timers.append(loop.create_task(self._heartbeat()))

    async def stop(self) -> None:
        """Records the run's last sign of life. Changes heard after it read nothing."""
        if self._stopped:
            return
        self._stopped = True
        for timer in self._timers:
            timer.cancel()
        self._timers.clear()
        self._wake_at(None)
        await self.settled()
        if self._started is not None:
            try:
                await self._history.alive(self._now())
            except Exception:
                log.exception("could not record that the API stopped")

    def worked(self, project_id: int, person: str | None) -> None:
        """An agent of a task of `person` (None: a task with no owner) in this project works now, or did until now, as
        its session reports it: the next read may come after its turn. The work listeners hear it."""
        if self._started is None or self._stopped:
            return
        now = self._now()
        self._worked[project_id] = now
        if person is not None:
            self._worked_people[(project_id, person)] = now
        self._tell_work()

    def changed(self, soon: bool = False) -> None:
        """Something on the board or in the agent sessions changed: the waits are read again, once for a burst. `soon`: a
        person may be waited for now, so the read rests no longer than after a first change."""
        if self._started is None or self._stopped or self._announcing:
            return
        self._dirty = True
        if soon and self._soon is None:
            with contextlib.suppress(RuntimeError):  # no loop: nothing runs
                self._soon = asyncio.get_running_loop().time()
                self._woken.set()
        if self._worker is None or self._worker.done():
            try:
                self._worker = asyncio.get_running_loop().create_task(self._work())
            except RuntimeError:
                self._dirty = False  # no loop: nothing runs

    async def settled(self) -> None:
        """Waits for the reads `changed` asked for, which don't rest then."""
        self._hurry = True
        self._woken.set()
        try:
            while self._worker is not None and not self._worker.done():
                await asyncio.shield(self._worker)
        finally:
            self._hurry = self._stopped

    async def _work(self) -> None:
        # The facts are the whole board of each workspace. They are read a moment after a change, when its caller has the
        # answer, and a part of the time only while changes keep coming: the people's own calls have the rest.
        loop = asyncio.get_running_loop()
        rest = self._after
        while self._dirty and not self._stopped:
            await self._rest(rest)
            if self._stopped:
                return
            self._dirty, self._soon = False, None
            began = loop.time()
            await self._refresh_logged()
            took = loop.time() - began
            rest = max(self._after, min(REST * took, REST_AT_MOST))

    async def _rest(self, seconds: float) -> None:
        """Waits that long, `after` seconds at most once a read is asked for soon, or until someone waits for the reads
        (`settled`)."""
        loop = asyncio.get_running_loop()
        end = loop.time() + seconds
        while not self._hurry:
            if self._soon is not None:
                end = min(end, self._soon + self._after)
            if (left := end - loop.time()) <= 0:
                return
            self._woken.clear()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._woken.wait(), left)

    async def _refresh_logged(self) -> None:
        try:
            await self.refresh()
        except Exception:
            log.exception("could not record the waits")

    async def _settled_after(self) -> None:
        await asyncio.sleep(self._settle)
        self.changed()

    async def _heartbeat(self) -> None:
        while True:
            await asyncio.sleep(self._alive_every)
            try:
                await self._history.alive(self._now())
            except Exception:
                log.exception("could not record that the API is alive")

    # Recording

    async def refresh(self) -> None:
        async with self._lock:
            try:
                facts = await self._facts.facts()
                now = self._now()
                self._wake_at(next_change(facts, now))
                working = working_tasks(facts, now)
                projects = {task.id: task.project_id for task in facts.tasks}
                busy = frozenset(projects[task_id] for task_id in working)
                for project_id in self._busy | busy:
                    self._worked[project_id] = now  # working until now, or still
                self._busy = busy
                owners = {task.id: task.owner_id for task in facts.tasks}
                people = frozenset(
                    (projects[task_id], owner)
                    for task_id in working
                    if (owner := owners[task_id]) is not None
                )
                for pair in self._busy_people | people:
                    self._worked_people[pair] = now
                self._busy_people = people
                await self._record_waits(facts, now)
                await self._record_work(facts, working, now)
            except Exception:
                self._recorded = self._working = (
                    None  # read again from the history next time
                )
                raise
        self._announce()
        self._announce_work()

    def _wake_at(self, at: datetime | None) -> None:
        """Reads again at `at`, the next moment time alone changes the waits; None: no timer. One timer at a time."""
        if self._next is not None:
            if self._next[0] == at and not self._next[1].done() and not self._stopped:
                return
            self._next[1].cancel()
            self._next = None
        if at is None or self._stopped:
            return
        delay = max(0.0, (at - self._now()).total_seconds())
        self._next = (
            at,
            asyncio.get_running_loop().create_task(self._changed_after(delay)),
        )

    async def _changed_after(self, delay: float) -> None:
        await asyncio.sleep(delay)
        self.changed()

    def _gone_at(self, key: str, now: datetime) -> datetime | None:
        """When a recorded wait or working task no longer there ended: now if this run saw it, else when the last run
        was last alive, once the agent sessions had time to report. None: not yet."""
        if key in self._seen:
            return now
        if self._started is not None and now - self._started < timedelta(
            seconds=self._settle
        ):
            return None
        return self._last_alive or now

    async def _record_waits(self, facts: Facts, now: datetime) -> None:
        if self._recorded is None:
            self._recorded = {
                span.id: span for span in await self._history.open_waits()
            }
        recorded = self._recorded
        current: dict[str, Wait] = {}
        for wait in open_waits(facts, now):
            # Routing reads the wait's start from its span: the one held open, else the one it opens now (a wait that
            # moved closes its span now and opens another).
            span = recorded.get(wait.id)
            if span is None:
                opened = self._opened_at(wait, now)
            else:
                opened = span.opened if wait.same_place(span) else now
            wait = dataclasses.replace(wait, opened=opened)
            current[wait.id] = wait.routed(self._on(wait))
        gone: dict[datetime, list[str]] = {}
        for wait_id, span in recorded.items():
            still = current.get(wait_id)
            if still is not None and still.same_place(span):
                continue
            at = now if still is not None else self._gone_at(f"wait:{wait_id}", now)
            if at is not None:
                gone.setdefault(max(at, span.opened), []).append(wait_id)
        for at, wait_ids in gone.items():
            await self._history.close(wait_ids, at)
            for wait_id in wait_ids:
                del recorded[wait_id]
                self._closed[wait_id] = at
                self._seen.discard(f"wait:{wait_id}")
        for wait_id, wait in current.items():
            self._seen.add(f"wait:{wait_id}")
            span = recorded.get(wait_id)
            if span is None:
                opened = wait.opened or self._opened_at(wait, now)
                await self._history.open(wait, opened)
                recorded[wait_id] = _span_of(wait, opened)
            elif span.on is not wait.on:
                await self._history.hand_over(wait_id, wait.on, now)
                ended = dataclasses.replace(span.hands[-1], end=now)
                recorded[wait_id] = dataclasses.replace(
                    span, hands=(*span.hands[:-1], ended, Hand(wait.on, now))
                )
        self._open = tuple(sorted(current.values(), key=lambda wait: wait.id))

    def _opened_at(self, wait: Wait, now: datetime) -> datetime:
        """At its `since`, but not before this run started, never in the future. Back after it closed this run with a
        `since` from before then (a task held again, an agent linked to a task), it opens now: the time between waited
        on no one, or was counted where the wait was. An agent's wait behind background work counts once its patience
        ran out: until then it worked."""
        since = wait.since.astimezone(UTC)
        if wait.kind is WaitKind.BACKGROUND:
            since += BACKGROUND_PATIENCE  # the time before, it worked in the background
        if (closed := self._closed.get(wait.id)) is not None and since <= closed:
            return now
        return min(now, max(since, self._started or now))

    async def _record_work(
        self, facts: Facts, working: set[int], now: datetime
    ) -> None:
        if self._working is None:
            self._working = {span.task_id for span in await self._history.working()}
        recorded = self._working
        stopped: dict[datetime, list[int]] = {}
        for task_id in recorded - working:
            if (at := self._gone_at(f"work:{task_id}", now)) is not None:
                stopped.setdefault(at, []).append(task_id)
        for at, task_ids in stopped.items():
            await self._history.stop_work(task_ids, at)
            for task_id in task_ids:
                recorded.discard(task_id)
                self._seen.discard(f"work:{task_id}")
        tasks = {task.id: task for task in facts.tasks}
        for task_id in sorted(working - recorded):
            project_id = tasks[task_id].project_id
            await self._history.start_work(
                TaskPlace(
                    task_id,
                    project_id,
                    workspace_of(project_id, facts),
                    tasks[task_id].owner_id,
                ),
                now,
            )
            recorded.add(task_id)
        self._seen.update(f"work:{task_id}" for task_id in working)

    def _announce(self) -> None:
        """Tells the listeners the open waits changed, and only that: one that reads the waits again in its turn
        (`changed`) isn't heard."""
        if self._announced == self._open:
            return
        self._announced = self._open
        self._announcing = True
        try:
            for listener in self._listeners:
                listener()
        finally:
            self._announcing = False

    def _announce_work(self) -> None:
        """Tells the work listeners the projects working changed."""
        if (self._told_busy, self._told_people) == (self._busy, self._busy_people):
            return
        self._told_busy, self._told_people = self._busy, self._busy_people
        self._tell_work()

    def _tell_work(self) -> None:
        """A listener failing is logged: the others still hear."""
        for listener in self._work_listeners:
            try:
                listener()
            except Exception:
                log.exception("a listener of the projects working failed")

    # The KPI

    async def report(
        self,
        first: date,
        last: date,
        tz: str,
        sees: Callable[[int], bool] | None = None,
    ) -> StatsReport:
        """Each day from `first` to `last` in the timezone `tz`, per project you see (`sees`; without it, every
        one), and the range's totals over those."""
        days = days_of(
            first, last, time_zone(tz)
        )  # refuses a range out of order, too long or out of bounds
        now = self._now()
        start, end = days[0][1][0], min(days[-1][1][1], now)
        if end <= start:
            return StatsReport()
        places = {
            place.id: place
            for place in await self._places.projects()
            if sees is None or sees(place.id)
        }
        return range_stats(await self._history.history(start, end), places, days, now)

    def _now(self) -> datetime:
        return self._clock().astimezone(UTC)


def _span_of(wait: Wait, opened: datetime) -> WaitSpan:
    """The span the history now holds open for `wait`, as `open_waits` would give it."""
    return WaitSpan(
        wait.id,
        wait.kind,
        wait.task_id,
        wait.project_id,
        wait.workspace_id,
        wait.session_id,
        opened,
        None,
        (Hand(wait.on, opened),),
    )

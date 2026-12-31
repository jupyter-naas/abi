"""Coordinators suggest the next task when their project goes quiet for their person: keep work going.

Quiet is per person: a project is quiet for a person once no agent of that person's tasks there has worked for the
quiet time (Settings → Coordinators, 10 minutes unless set, 0 never), whatever other people's tasks do. It is quiet
for them since the latest of: when an agent of one of their tasks there was last seen working, when this run of the
service started, and when their coordinator of it was switched on. That person's coordinator of the project, never a
workspace's or the organisation's, is woken once it is due, which is when all hold:

- the quiet time is not 0, the person's coordinator of the project is on, and no agent of their tasks there works;
- it has been quiet for the quiet time;
- no wait of the project is on that coordinator or one of its threads: it has something to do already;
- no open request of that coordinator sits on a candidate task: its suggestion waits for its person;
- there is at least one candidate: a task of that person's (`QuietTask.owner_id`), never another person's;
- it wasn't woken in this quiet stretch yet.

The wake goes to its main session, about no task, so it goes in after messages and task reasons. It names the
project, how long it has been quiet, and the candidates, each with the step that starts it: Ready ones first (a column
left of the first column that builds, with no agents of its own, neither Incoming nor a column that splits, and not
held by a starts-after link), then Incoming ones, each in the board's order. Only top-level tasks, neither
archived nor held, are candidates. The coordinator picks one and asks for it with `coordinator_ask`, or replies
that nothing should start.

"Woken this stretch" is when it was woken, kept in memory: an agent of the person's tasks of the project seen working
after it (the waits service's `last_worked_people`: its session's reports count too, so a turn between two reads is not
missed) or its coordinator switched on again (`switched`, heard as it happens)
begins a new stretch. After a restart, a quiet project may be woken once more, unless a suggestion of its coordinator
is open. The detector follows the waits service: each change of the board, the working agent sessions or the
coordinators checks again, once for a burst. Time alone makes a project due: one timer waits for the earliest due
moment, re-armed on each check, and never counted by `settled` (a timer there would hang whoever waits for it). A
failed read (the coordinators, a project's tasks or its open requests) or wake is logged, and the projects it was for
are tried again at least `retry` seconds later, by the timer if nothing else changes: the other projects of the check go
on, and a refused start, which changes the coordinators itself, never loops."""

import asyncio
import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta

from naas_abi_core.services.work.coordinators.domain.conversations import Conversations
from naas_abi_core.services.work.coordinators.domain.coordinators import (
    ANYONE,
    Coordinators,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    MAX_REASON,
    CoordinatorError,
    CoordinatorKey,
    Kind,
    project_key,
)
from naas_abi_core.services.work.coordinators.domain.quiet_models import (
    Candidate,
    QuietTask,
)
from naas_abi_core.services.work.coordinators.ports import CoordinatorPlaces
from naas_abi_core.services.work.coordinators.quiet_ports import QuietTasks
from naas_abi_core.services.work.coordinators.request_ports import CoordinatorRequests
from naas_abi_core.services.work.waits.domain.models import On, Wait

log = logging.getLogger(__name__)

RETRY = 60.0  # seconds before a failed wake is tried again
TITLE = 100  # a candidate's title in a wake, at most
MORE = 160  # room kept at the end of a wake to say how many candidates it leaves out

Spot = tuple[int, str]  # a project, and the person it is quiet or working for


def candidates(
    tasks: Iterable[QuietTask], person: str | None = None
) -> list[Candidate]:
    """The tasks a quiet project's coordinator may ask to start, Ready ones first, then Incoming ones, each group in the
    order given (the board's). With `person`, that person's tasks alone: a coordinator suggests only its person's."""
    ready: list[Candidate] = []
    incoming: list[Candidate] = []
    for task in tasks:
        if task.parent_id is not None or task.held:
            continue
        if person is not None and task.owner_id != person:
            continue
        ids = [column.id for column in task.columns]
        if task.stage not in ids:
            continue
        here = ids.index(task.stage)
        column = task.columns[here]
        if column.incoming:
            if here + 1 < len(task.columns):
                incoming.append(
                    Candidate(
                        task.id,
                        task.title,
                        column.label,
                        task.columns[here + 1].id,
                        ready=False,
                    )
                )
            continue
        build = next((i for i, c in enumerate(task.columns) if c.builds), None)
        if (
            build is not None
            and here < build
            and not column.agents
            and not column.split
            and not task.linked
            and not task.starts_after
        ):
            ready.append(
                Candidate(
                    task.id,
                    task.title,
                    column.label,
                    task.columns[build].id,
                    ready=True,
                )
            )
    return ready + incoming


def quiet_text(project: str, quiet: timedelta, found: Sequence[Candidate]) -> str:
    """What wakes a quiet project's coordinator: within MAX_REASON, the candidates that don't fit counted at the end."""
    head = (
        f"{project} is quiet: none of its task agents has worked for {_span(quiet)}. Keep work going: pick the task to "
        "start next, a Ready one before an Incoming one, and ask me to start it with its step below, your reason saying "
        "why that task. Or reply that nothing should start, and why.\n\nCandidates, in the board's order:"
    )
    lines: list[str] = []
    size = len(head)
    for candidate in found:
        title = (
            candidate.title
            if len(candidate.title) <= TITLE
            else f"{candidate.title[: TITLE - 1].rstrip()}…"
        )
        line = (
            f'\n- #{candidate.id} "{title}" ({candidate.column}): step {candidate.step}'
        )
        if size + len(line) + MORE > MAX_REASON:
            break
        lines.append(line)
        size += len(line)
    text = head + "".join(lines)
    if left := len(found) - len(lines):
        text += f"\n- and {left} more: `coordinator_status` lists them."
    return text


def _span(quiet: timedelta) -> str:
    minutes = max(1, int(quiet.total_seconds() // 60))
    if minutes < 120:
        return f"{minutes} minute{'s' if minutes != 1 else ''}"
    return f"{minutes // 60} hours"


class QuietProjects:
    def __init__(
        self,
        coordinators: Coordinators,
        conversations: Conversations,
        places: CoordinatorPlaces,
        tasks: QuietTasks,
        requests: CoordinatorRequests,
        working: Callable[[], Iterable[Spot]],
        worked: Callable[[], Mapping[Spot, datetime]],
        waits: Callable[[], Iterable[Wait]],
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        retry: float = RETRY,
    ) -> None:
        """`working`: each project with a person whose task has an agent working there now, `(project, person)`;
        `worked`: when each was last seen working this run, as the waits service read them (`working_people`,
        `last_worked_people`). `waits`: the open waits, routed."""
        self._coordinators = coordinators
        self._conversations = conversations
        self._places = places
        self._tasks = tasks
        self._requests = requests
        self._working = working
        self._worked = worked
        self._waits = waits
        self._clock = clock
        self._retry = timedelta(seconds=retry)
        self._started: datetime | None = None
        self._closed = False
        self._stale = True  # the coordinators are read again at the next check
        self._read_failed: datetime | None = None
        self._read_once = (
            False  # the first read finds the coordinators on since the start
        )
        self._quiet = timedelta(0)
        # Each project coordinator on, by its project and person: since when it was seen on.
        self._on: dict[Spot, datetime] = {}
        self._switches = 0  # switches heard so far: a read leaves alone a coordinator switched while it ran
        self._switched: dict[
            Spot, int
        ] = {}  # each one's last switch, as the count it took
        self._names: dict[int, str] = {}
        # When each was last woken: this stretch, unless its person's tasks there worked since.
        self._woken: dict[Spot, datetime] = {}
        self._failed: dict[
            Spot, datetime
        ] = {}  # when its last wake, or a read for it, failed
        self._dirty = False
        self._worker: asyncio.Task[None] | None = None
        self._timer: tuple[datetime, asyncio.Task[None]] | None = None

    async def start(self) -> None:
        """This run of the API starts: no project is quiet for longer than since now. Never raises."""
        self._started = self._now()
        self.changed()
        await self.settled()

    async def close(self) -> None:
        self._closed = True
        timer = self._timer[1] if self._timer is not None else None
        self._arm(None)
        running = [task for task in (self._worker, timer) if task is not None]
        for task in running:
            task.cancel()
        await asyncio.gather(*running, return_exceptions=True)

    def coordinators_changed(self) -> None:
        """A coordinator changed, or the settings did: read them again, then check."""
        self._stale = True
        self.changed()

    def switched(self, key: CoordinatorKey, enabled: bool) -> None:
        """A coordinator was switched on or off as it happens (`Coordinators.on_switch`): switched on, a project's stretch
        begins now, even when it went off and on again between two reads."""
        if key.kind is not Kind.PROJECT or self._started is None:
            return
        spot = (key.project_id, key.person)
        self._woken.pop(spot, None)
        self._failed.pop(spot, None)
        self._switches += 1
        self._switched[spot] = self._switches
        if enabled:
            self._on[spot] = self._now()
        else:
            self._on.pop(spot, None)
        self.changed()

    def changed(self) -> None:
        """The board, the working agent sessions, the waits or a request changed: check again, once for a burst."""
        if self._started is None or self._closed:
            return
        self._dirty = True
        if self._worker is None or self._worker.done():
            try:
                self._worker = asyncio.get_running_loop().create_task(self._work())
            except RuntimeError:
                self._dirty = False  # no loop: nothing runs

    async def settled(self) -> None:
        """Waits for the checks `changed` asked for, not for the timer: for tests."""
        while self._worker is not None and not self._worker.done():
            await asyncio.shield(self._worker)

    async def _work(self) -> None:
        while self._dirty and not self._closed:
            self._dirty = False
            try:
                await self._check()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("could not check whether projects went quiet")

    async def _check(self) -> None:
        now = self._now()
        if self._stale:
            if self._read_failed is not None and now < self._read_failed + self._retry:
                self._arm(self._read_failed + self._retry)
                return
            # Cleared before the read: a change heard while it waits on the store marks it stale again, read once more.
            self._stale = False
            try:
                await self._read(now)
            except asyncio.CancelledError:
                self._stale = True
                raise
            except Exception:
                log.exception(
                    "could not read the coordinators to see which projects went quiet: tried again shortly"
                )
                self._stale, self._read_failed = True, now
                self._arm(now + self._retry)
                return
            self._read_failed = None
        if self._quiet <= timedelta(0):
            self._arm(None)
            return
        assert self._started is not None
        working = frozenset(self._working())
        worked = self._worked()
        due: list[tuple[Spot, datetime]] = []
        later: list[datetime] = []
        for spot, on_since in self._on.items():
            last = worked.get(spot)
            woken = self._woken.get(spot)
            if spot in working or (
                woken is not None and (last is None or last <= woken)
            ):
                continue  # working, or woken since it last worked
            since = max(last or self._started, self._started, on_since)
            at = since + self._quiet
            if (failed := self._failed.get(spot)) is not None:
                at = max(at, failed + self._retry)
            if now < at:
                later.append(at)
            else:
                due.append((spot, since))
        holding = self._holding()
        due = [(spot, since) for spot, since in due if spot not in holding]
        if due:
            try:
                tasks = await self._tasks.tasks(
                    sorted({project_id for (project_id, _), _ in due})
                )
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception(
                    "could not read the tasks of quiet projects: tried again shortly"
                )
                for spot, _ in due:
                    self._failed[spot] = now
                tasks, due = {}, []
                later.append(now + self._retry)
            for spot, since in due:
                if (
                    retry := await self._suggest(
                        spot, since, tasks.get(spot[0], []), now
                    )
                ) is not None:
                    later.append(retry)
        self._arm(min(later, default=None))

    async def _suggest(
        self, spot: Spot, since: datetime, tasks: list[QuietTask], now: datetime
    ) -> datetime | None:
        """Wakes the person's coordinator of the project when it has candidates of that person's and no suggestion open
        on one. Gives when to try again after a failed read or wake, which is logged; else None. Never raises but for
        cancelling."""
        project_id, person = spot
        found = candidates(tasks, person)
        if not found:
            return None
        key = project_key(project_id, person)
        try:
            asked = {request.task_id for request in await self._requests.open(key)}
            if asked & {candidate.id for candidate in found}:
                return None
            text = quiet_text(
                self._names.get(project_id) or f"Project {project_id}",
                now - since,
                found,
            )
            await self._conversations.wake(key, text)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            if isinstance(error, CoordinatorError):
                log.warning(
                    "could not wake the coordinator of project %s, quiet: %s",
                    project_id,
                    error,
                )
            else:
                log.exception(
                    "could not wake the coordinator of project %s, quiet", project_id
                )
            self._failed[spot] = now
            return now + self._retry
        self._failed.pop(spot, None)
        self._woken[spot] = now
        return None

    async def _read(self, now: datetime) -> None:
        """The switches, the quiet time and the projects' names: the settings alone, not every coordinator's state. A
        project switched while it reads (`switched`) is left as the switch set it: what the read found is older."""
        mark = self._switches
        on = {
            (key.project_id, key.person)
            for key in await self._coordinators.switched_on()
            if key.kind is Kind.PROJECT
        }
        settings = await self._coordinators.settings()
        places = await self._places.places(ANYONE)
        seen = (
            now if self._read_once else self._started or now
        )  # on at the first read: on since the start, read late
        self._read_once = True
        newer = {spot for spot, count in self._switched.items() if count > mark}
        on = (on - newer) | (self._on.keys() & newer)
        for spot in on - self._on.keys():
            self._on[spot] = seen  # switched on: a new stretch begins
            self._woken.pop(spot, None)
            self._failed.pop(spot, None)
        for spot in self._on.keys() - on:
            del self._on[spot]
        self._quiet = timedelta(minutes=settings.quiet_minutes)
        self._names = {
            place.key.project_id: place.project or ""
            for place in places
            if place.key.kind is Kind.PROJECT
        }

    def _holding(self) -> set[Spot]:
        """The project coordinators, by project and person, that hold an open wait, or one of whose threads does."""
        return {
            (wait.holder.id, wait.holder.person)
            for wait in self._waits()
            if wait.on is On.COORDINATOR
            and wait.holder is not None
            and wait.holder.kind == Kind.PROJECT.value
            and isinstance(wait.holder.id, int)
            and wait.holder.person is not None
        }

    def _arm(self, at: datetime | None) -> None:
        """Checks again at `at`, the earliest moment a project falls due; None: no timer. One timer at a time."""
        if self._timer is not None:
            if self._timer[0] == at and not self._timer[1].done():
                return
            self._timer[1].cancel()
            self._timer = None
        if at is None or self._closed:
            return
        delay = max(0.0, (at - self._now()).total_seconds()) + 0.05
        # Not the worker: what `settled` waits for is work under way, not a timer.
        self._timer = (at, asyncio.get_running_loop().create_task(self._due(delay)))

    async def _due(self, delay: float) -> None:
        await asyncio.sleep(delay)
        self._timer = None
        self.changed()

    def _now(self) -> datetime:
        return self._clock().astimezone(UTC)

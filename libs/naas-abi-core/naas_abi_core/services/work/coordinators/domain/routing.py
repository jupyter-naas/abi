"""Coordinators take waits first: whom each open wait is on, and the coordinator woken with it.

Each wait is on one person (`Wait.person`): a run session's wait on the session's owner, a task's own wait (an approval,
a landing failed, a hold) on the task's owner. It goes to that person's chain of coordinators alone. "You", below, is
that person. The waits service asks `route` for every open wait each time it reads them. A wait on a task of a project
whose coordinator of that person is on goes to that coordinator, which is woken with it: the task, the kind of wait,
the agent, and what the inbox would have said. It stays yours when:

- its task is in a column where tasks split (Scoping), or it is a coordinator's own session, or an agent's on no task;
- its task has no owner (no coordinator's), or its task is not that person's (a person's session on another person's
  task: no coordinator acts on a task its person doesn't own);
- that person's coordinator of its project is off, or the wait was already open longer than the timeout when it came.

A wait put on a coordinator then only moves on, never back: up its person's chain when the coordinator escalates it, to
the next coordinator up that is on, else to you (a project's to your workspace's coordinator, else your organisation
coordinator, else you; a workspace's to your organisation's, else you; the organisation's to you), and to you, marked,
once it has been open the timeout (10 minutes, a setting) since it began, across the whole chain. The chain stays in one
person and one organisation: one routing serves the coordinators of one organisation. A task handed over to another
person (`handed_over`) leaves the chain of its old owner: a wait of it kept there is dropped, and taken again by the new
owner's chain when it is theirs. The organisation coordinator takes no wait first-hand: only those
escalated to it. It also reaches you at once when its coordinator can't take it: switched off, refused at its start, or
failed to start.
A coordinator may still act on a wait that reached you. A wait that ends while on a coordinator was unblocked by it: the
history the KPI counts from records every hand-over.

What routing decided is kept (`RoutedWaits`), so a restart neither wakes a coordinator twice nor forgets an escalation;
a wait kept but never handed to its coordinator (the API stopped first) is handed at the start. A kept wait is dropped
once its wait closes, once it is no coordinator's any more (its task went to Scoping, it lost its task), and when a new
wait opens under its id. A wait's start and identity are its span in the waits history (`Wait.began`), not the agent
session's `since`: a status flip or a restart keeps the span, so the wait stays where routing put it; one that began later than the kept one is another wait. `route` is synchronous: the
coordinators' states it reads are kept in memory, read again whenever a coordinator changes; until they could be read,
each kept wait keeps its last route and nothing new is taken, and the read is tried again. Whenever something other than
the waits changes whom a wait is on (a coordinator switched off or failing, an escalation, a timeout coming due), the
listeners hear it and the waits are read again.

A wake holds at most `MAX_REASON` characters, as `Coordinators.wake` takes them: a long part of it (an error, a held
reason, an escalation's reason) is cut short, keeping the head and the commands whole.

Threads take their tasks' waits. A wait that began after an open thread started following its task goes to that
thread instead of the coordinator chain, which is woken with it in its own log; whom the wait is on stays the thread's
coordinator, for the KPI and the inbox (`Route.holder` names the thread too). A wait that began before stays where routing
put it, and Scoping, a coordinator's own session and an agent on no task stay yours, as above. When the thread can't take
the wait (its coordinator off, its agent refused or failed at its start), routing works as if the thread didn't exist: the wait goes to the task's project's coordinator when that one
can take it, else to you, saying why. Held, it reaches you at the timeout as any wait does, or at once when the thread
escalates it (`escalate` from a thread hands to you, marked as the thread's) or is closed; it never comes back to the
thread once handed on. A thread holding a wait can't wrap up (`check_wrap_up`, the threads' `ThreadEnding`), and the waits
a thread holds are its open items, so its agent doesn't stop while holding one.

An escalation writes in order, each write safe to repeat: the escalation entry in the escalating coordinator's log, then
each wait it moves (a put that replaces the kept wait), then the wake of the coordinator up the chain. A stop after the
entry leaves the waits held where they were, so the coordinator's retry moves them; a stop between the waits leaves those
not moved yet held, and the retry moves them; a stop before the wake leaves the moved waits not handed, and the start
hands them (`_hand_unhanded`)."""

import asyncio
import dataclasses
import json
import logging
from collections import defaultdict
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta

from naas_abi_core.services.work.coordinators.domain.conversations import (
    Conversations,
    message_text,
)
from naas_abi_core.services.work.coordinators.domain.coordinators import (
    ANYONE,
    Coordinators,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    MAX_REASON,
    WAIT_TIMEOUT_MINUTES,
    CoordinatorError,
    CoordinatorKey,
    CoordinatorState,
    CoordinatorThread,
    EntryKind,
    InvalidRequest,
    Kind,
    NewEntry,
    Place,
    RoutedWait,
    SessionView,
    TaskView,
    ThreadStatus,
    organisation_key,
    project_key,
    workspace_key,
)
from naas_abi_core.services.work.coordinators.domain.threads import ThreadRefused
from naas_abi_core.services.work.coordinators.ports import (
    CoordinatorPlaces,
    CoordinatorThreads,
    RoutedWaits,
    TaskAgents,
)
from naas_abi_core.services.work.waits.domain.models import (
    Holder,
    On,
    Route,
    Wait,
    WaitKind,
)
from naas_abi_core.services.work.waits.domain.rules import exited_worker

log = logging.getLogger(__name__)

YOU = "your person"
SAID = 1_000  # what the inbox says of a wait, in a wake: an error or a held reason can be long
RETRY = 5.0  # seconds before the coordinators are read again after a failed read
# What each kind of wait is, as a coordinator's wake says it.
KINDS = {
    "blocked": "an agent waits at an open request",
    "ready": "an agent finished its turn and the task waits for a move",
    "held": "the task is held",
    "landing": "its landing failed",
    "start": "an agent failed to start",
    "ended": "an agent session ended, with nothing in its place",
    "vote": "a vote is missing",
    "background": "an agent may be stuck on background work",
}


class WaitRouting:
    def __init__(
        self,
        coordinators: Coordinators,
        conversations: Conversations,
        places: CoordinatorPlaces,
        store: RoutedWaits,
        tasks: TaskAgents,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        settle: float = 45.0,
        retry: float = RETRY,
        threads: CoordinatorThreads | None = None,
    ) -> None:
        """`settle`: after the start, how long a kept wait not seen open yet is kept, while the agent sessions report
        again. `retry`: seconds before a failed read of the coordinators is tried again. `threads`: the coordinators'
        threads, which take the waits of the tasks they follow; none without them."""
        self._thread_store = threads
        self._threads: dict[
            int, CoordinatorThread
        ] = {}  # the open threads, as last read
        self._following: dict[
            int, CoordinatorThread
        ] = {}  # each followed task's open thread
        self._titles: dict[
            int, str
        ] = {}  # every thread's title met, to name one that is no longer open
        # Waits whose thread couldn't be woken with them: the next route hands each on as if the thread didn't exist.
        self._refused: dict[str, str] = {}
        self._closed: set[int] = (
            set()
        )  # threads closed, whose waits are yours; others no longer open are routed around
        self._failed_runs: frozenset[int] = (
            frozenset()
        )  # the threads whose agent's last start failed, as last read
        self._coordinators = coordinators
        self._conversations = conversations
        self._places = places
        self._store = store
        self._tasks = tasks
        self._clock = clock
        self._settle = timedelta(seconds=settle)
        self._retry = retry
        self._records: dict[str, RoutedWait] = {}
        self._read_once = False  # the coordinators' states were read: until then routing takes nothing new
        self._writing: set[asyncio.Task] = set()  # saves: `close` lets them finish
        self._states: dict[CoordinatorKey, CoordinatorState] = {}
        self._labels: dict[tuple[Kind, int | str], str] = {}  # each place's, by scope
        self._projects: dict[int, str] = {}  # each project's name, for what a wake says
        self._timeout = timedelta(minutes=WAIT_TIMEOUT_MINUTES)
        self._started: datetime | None = None
        self._open: set[str] | None = (
            None  # the wait ids open as last heard: None before any
        )
        self._listeners: list[Callable[[], None]] = []
        self._pending: set[asyncio.Task] = set()
        self._timer: tuple[datetime, asyncio.Task] | None = None
        self._reading: asyncio.Task | None = None
        self._stale = False
        self._writes = asyncio.Lock()

    def on_reroute(self, listener: Callable[[], None]) -> None:
        """Hears that whom a wait is on may have changed for something other than the waits: read them again."""
        self._listeners.append(listener)

    # Starting

    async def start(self) -> None:
        """What was decided before a restart, and the coordinators as they are: call it before the waits start. Never
        raises: a failure is logged, every wait stays on you until the coordinators are read again, and the API serves."""
        try:
            self._records = {
                record.wait_id: record for record in await self._store.all()
            }
        except Exception:
            log.exception("could not read where waits were routed")
        self._started = self._now()
        try:
            await self._read()
        except Exception:
            log.exception(
                "could not read the coordinators for routing waits: tried again shortly"
            )
            self._spawn(self._read_later())
            return
        self._hand_unhanded()

    async def close(self) -> None:
        """Stops the wakes, reads and timers under way; saves under way finish, so nothing decided is lost."""
        tasks = [t for t in self._pending if t not in self._writing] + (
            [self._timer[1]] if self._timer else []
        )
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await asyncio.gather(*self._writing, return_exceptions=True)
        self._timer = None

    def _hand_unhanded(self) -> None:
        """Wakes each coordinator with the kept waits it was never woken with: the API stopped before."""
        for record in list(self._records.values()):
            if not record.on_you and not record.handed:
                self._spawn(self._hand(record))

    async def settled(self) -> None:
        """Waits for the wakes, saves and reads under way: for tests."""
        while running := [task for task in self._pending if not task.done()]:
            await asyncio.gather(*running, return_exceptions=True)

    # What routing reads

    def coordinators_changed(self) -> None:
        """A coordinator started, stopped, failed or was switched: their states are read again, once for a burst."""
        self._stale = True
        if self._reading is None or self._reading.done():
            self._reading = self._spawn(self._read_while_stale())

    def threads_changed(self) -> None:
        """A thread opened, followed or dropped a task, wrapped up or closed: read again, as a coordinator's change."""
        self.coordinators_changed()

    async def _read_while_stale(self) -> None:
        while self._stale:
            self._stale = False
            before = self._signature()
            first = not self._read_once
            try:
                await self._read()
            except Exception:
                log.exception(
                    "could not read the coordinators for routing waits: tried again shortly"
                )
                self._spawn(self._read_later())
                return
            if first:
                self._hand_unhanded()
            if first or self._signature() != before:
                self._tell()

    async def _read_later(self) -> None:
        await asyncio.sleep(self._retry)
        self.coordinators_changed()

    async def _read(self) -> None:
        states = await self._coordinators.every_state()
        settings = await self._coordinators.settings()
        places = await self._places.places(ANYONE)
        self._states = {state.key: state for state in states}
        self._labels = {place.key.scope: place.label for place in places}
        self._projects = {
            place.key.project_id: place.project or ""
            for place in places
            if place.key.kind is Kind.PROJECT
        }
        self._timeout = timedelta(minutes=settings.wait_timeout_minutes)
        if self._thread_store is not None:
            opened = await self._thread_store.opened()
            opened_ids = {thread.id for thread in opened}
            held_by = {
                r.thread
                for r in self._records.values()
                if r.thread is not None and not r.on_you
            }
            for thread_id in (
                {r.thread for r in self._records.values() if r.thread is not None}
                - set(self._titles)
            ) | (held_by - opened_ids - self._closed):
                if (gone := await self._thread_store.get(thread_id)) is not None:
                    self._titles[thread_id] = gone.title
                    if gone.status is ThreadStatus.CLOSED:
                        self._closed.add(thread_id)
            self._closed -= opened_ids  # written in, a closed thread opens again
            self._threads = {thread.id: thread for thread in opened}
            self._following = {
                task_id: thread for thread in opened for task_id in thread.tasks
            }
            self._titles.update({thread.id: thread.title for thread in opened})
        self._failed_runs = frozenset(
            thread_id
            for thread_id, run in self._coordinators.thread_runs().items()
            if run.failed
        )
        self._read_once = True

    def _signature(self) -> tuple:
        return (
            self._timeout,
            tuple(
                (
                    key,
                    s.enabled,
                    s.live,
                    s.starting,
                    s.error,
                    s.stop_unanswered,
                    s.session_id,
                )
                for key, s in sorted(self._states.items(), key=lambda item: item[0])
            ),
            tuple((t.id, t.key, t.tasks, t.followed) for t in self._threads.values()),
            tuple(sorted(self._failed_runs)),
        )

    def observe(self, waits: Iterable[Wait]) -> None:
        """The open waits changed (`Waits.on_change`): what routing kept for a wait no longer open is dropped, once the
        agent sessions had time to report after the start."""
        self._open = {wait.id for wait in waits}
        if self._started is None or self._now() - self._started < self._settle:
            return
        self._drop([wait_id for wait_id in self._records if wait_id not in self._open])

    # Routing

    def route(self, wait: Wait) -> Route:
        """Whom `wait` is on now, and why. A wait new to a coordinator wakes it."""
        if self._started is None:
            return Route()
        record = self._records.get(wait.id)
        if not self._read_once:
            # The coordinators are unread: a kept wait stays where it was, and nothing new is taken.
            return self._route_of(record) if record is not None else Route()
        if (
            wait.coordinator
            or wait.split
            or wait.task_id is None
            or wait.project_id is None
        ):
            self._drop(
                [wait.id]
            )  # no coordinator's any more: Scoping, or it lost its task
            return Route()
        if record is not None and (
            (record.task_id, record.kind) != (wait.task_id, wait.kind.value)
            or wait.began.astimezone(UTC) > record.began
        ):
            self._drop(
                [wait.id]
            )  # another wait under the same id: the one kept closed meanwhile
            record = None
        if record is not None and not _ours(wait, record.holder.person):
            # Its task was handed over, or it is on someone else now: it leaves this person's chain.
            self._drop([wait.id])
            record = None
        now = self._now()
        if record is None:
            record = self._take(wait, wait.task_id, wait.project_id, now)
            if record is None:
                return Route()
        return self._route_of(self._follow(record, now, wait.project_id))

    def would_take(
        self,
        wait_id: str,
        task_id: int,
        project_id: int,
        person: str | None,
        task_owner: str | None,
    ) -> bool:
        """Whether a wait of `person`'s on the task, under `wait_id`, is or would be their chain's: a wait kept under
        that id is (it stays on its chain, or reached them from it), and a new one is when the task is theirs and a
        thread of theirs follows the task or their coordinator of the project is on. What the agent sessions ask when
        a request opens, before the waits are read again: an answer that `route` then contradicts (a column where tasks
        split, a coordinator switched meanwhile) changes only who opens the one item of the wait."""
        if self._started is None or not self._read_once or person is None:
            return False
        record = self._records.get(wait_id)
        if (
            record is not None
            and record.task_id == task_id
            and record.holder.person == person
        ):
            return True
        if task_owner != person:
            return False
        if self._thread_for(task_id, self._now(), person) is not None:
            return True
        key = project_key(project_id, person)
        return self._unable(key, self._states.get(key)) is None

    def _drop(self, wait_ids: list[str]) -> None:
        for wait_id in wait_ids:
            self._refused.pop(wait_id, None)
        if gone := [wait_id for wait_id in wait_ids if wait_id in self._records]:
            for wait_id in gone:
                del self._records[wait_id]
            self._persist(gone)

    def held(self) -> dict[CoordinatorKey, int]:
        """How many open waits each coordinator holds: what keeps it from stopping. Its threads' are theirs."""
        counts: dict[CoordinatorKey, int] = defaultdict(int)
        for record in self._holding():
            if record.thread is None:
                counts[record.holder] += 1
        return dict(counts)

    def held_threads(self) -> dict[int, int]:
        """How many open waits each thread holds, by its id: what keeps its agent from stopping."""
        counts: dict[int, int] = defaultdict(int)
        for record in self._holding():
            if record.thread is not None:
                counts[record.thread] += 1
        return dict(counts)

    def _holding(self, thread: int | None = None) -> list[RoutedWait]:
        """The kept waits still on a coordinator or a thread (on `thread` alone when given), open as last heard."""
        return [
            record
            for record in self._records.values()
            if not record.on_you
            and (self._open is None or record.wait_id in self._open)
            and (thread is None or record.thread == thread)
        ]

    def _take(
        self, wait: Wait, task_id: int, project_id: int, now: datetime
    ) -> RoutedWait | None:
        """A wait new to routing: the open thread of its person's that followed its task before it began, when that
        thread can take it; else its person's coordinator of its project when that one is on; else None (yours, nothing
        kept). A wait on no person, or on a person who doesn't own its task, is no coordinator's."""
        began = wait.began.astimezone(UTC)
        person = wait.person
        if person is None or not _ours(wait, person):
            return None
        if now - began >= self._timeout:
            return (
                None  # it was open too long before anyone could take it: plainly yours
            )
        if (thread := self._thread_for(task_id, began, person)) is not None:
            record = RoutedWait(
                wait.id,
                task_id,
                wait.kind.value,
                thread.key,
                began,
                now,
                thread=thread.id,
                project_id=project_id,
            )
            self._keep(record)
            self._spawn(self._hand(record))
            return record
        key = project_key(project_id, person)
        state = self._states.get(key)
        if state is None or not state.enabled:
            return None
        record = RoutedWait(
            wait.id, task_id, wait.kind.value, key, began, now, project_id=project_id
        )
        self._keep(record)
        self._spawn(self._hand(record))
        return record

    def _follow(self, record: RoutedWait, now: datetime, project_id: int) -> RoutedWait:
        """A kept wait on a coordinator reaches you once it has been open the timeout, or its coordinator can't take it.
        One on a thread its thread can't hold any more goes on as if the thread didn't exist."""
        if record.on_you:
            return record
        state = self._states.get(record.holder)
        label = self._label(record.holder)
        changes: dict = {}
        if now - record.began >= self._timeout:
            changes = {"timed_out": True}
        elif record.thread is not None:
            label = _thread_label(record.thread, self._titles.get(record.thread))
            if record.thread in self._closed:
                changes = {
                    "why": f"{label} was closed."
                }  # what it held is yours, as its Close hands it to you
            elif record.thread not in self._threads:
                # Wrapped up as the wait came (its wrap-up was checked before routing took it): as if it didn't exist.
                return self._off_thread(
                    record, now, project_id, f"{label} is no longer open."
                )
            elif (unable := self._thread_lost(record)) is not None:
                return self._off_thread(record, now, project_id, unable)
            else:
                self._arm(record.began + self._timeout)
                return record
        elif (unable := self._unable(record.holder, state)) is not None:
            changes = {"why": unable}
        elif record.handed and state is not None and state.failed_to_start:
            changes = {"why": f"{label} couldn't start: {state.error}"}
        if not changes:
            self._arm(record.began + self._timeout)
            return record
        changed = dataclasses.replace(record, on_you=True, at=now, **changes)
        self._keep(changed)
        return changed

    def _off_thread(
        self, record: RoutedWait, now: datetime, project_id: int, why: str
    ) -> RoutedWait:
        """A wait its thread can't hold, as if the thread didn't exist: its person's coordinator of its project when
        that one is on (woken with it), else yours, saying why. Never back to the thread."""
        self._refused.pop(record.wait_id, None)
        key = project_key(project_id, record.holder.person)
        state = self._states.get(key)
        if self._unable(key, state) is None:
            moved = dataclasses.replace(
                record, holder=key, thread=None, at=now, handed=False
            )
            self._keep(moved)
            self._spawn(self._hand(moved))
            self._arm(moved.began + self._timeout)
            return moved
        changed = dataclasses.replace(record, on_you=True, at=now, why=why)
        self._keep(changed)
        return changed

    # Threads

    def _thread_for(
        self, task_id: int, began: datetime, person: str
    ) -> CoordinatorThread | None:
        """The open thread of the person's that takes a wait on the task that began at `began`: the one following it
        since before then, when it can take a wait now. None: routing works as if it didn't exist."""
        thread = self._following.get(task_id)
        if (
            thread is None
            or thread.key.person != person
            or (since := thread.follows_since(task_id)) is None
            or began < since.astimezone(UTC)
        ):
            return None
        return thread if self._thread_unable(thread) is None else None

    def _thread_unable(self, thread: CoordinatorThread) -> str | None:
        """Why the thread can't take a wait now (no longer open, or its coordinator off), or None."""
        label = _thread_label(thread.id, thread.title)
        if thread.id not in self._threads:
            return f"{label} is no longer open."
        state = self._states.get(thread.key)
        return self._unable(thread.key, state)

    def _thread_lost(self, record: RoutedWait) -> str | None:
        """Why the open thread that holds the wait can't hold it any more: it no longer follows its task, can't take
        a wait now, was refused at its wake, or its agent failed to start once woken with it. None while it holds it."""
        assert record.thread is not None
        thread = self._threads[record.thread]
        if record.task_id not in thread.tasks:
            # Unfollowed as routing took it (`check_unfollow` refuses it otherwise): no thread holds a task's wait it
            # doesn't follow, which another thread may follow now.
            return f"{_thread_label(thread.id, thread.title)} no longer follows #{record.task_id}."
        if (unable := self._thread_unable(thread)) is not None:
            return unable
        if (refused := self._refused.get(record.wait_id)) is not None:
            return refused
        run = self._coordinators.thread_runs().get(record.thread)
        if record.handed and run is not None and run.failed:
            return (
                f"{_thread_label(thread.id, thread.title)} couldn't start: {run.error}"
            )
        return None

    async def check_wrap_up(self, thread: CoordinatorThread) -> None:
        """The threads' `ThreadEnding`: a thread holding a wait can't wrap up. Raises ThreadRefused, naming them."""
        held = sorted(self._holding(thread.id), key=lambda r: (r.task_id, r.wait_id))
        if not held:
            return
        listed = ", ".join(f"#{r.task_id} ({KINDS.get(r.kind, r.kind)})" for r in held)
        raise ThreadRefused(
            f"This thread holds {len(held)} wait{'s' if len(held) != 1 else ''}: {listed}. Settle each, or hand it to "
            "your person with `coordinator_escalate(task, why)`, saying why, then wrap up."
        )

    async def check_unfollow(self, thread: CoordinatorThread, task_id: int) -> None:
        """The threads' `ThreadEnding`: a thread can't stop following a task while it holds a wait on it, which
        would be left on a thread that no longer follows the task. Raises ThreadRefused, naming them."""
        held = sorted(
            (r for r in self._holding(thread.id) if r.task_id == task_id),
            key=lambda r: r.wait_id,
        )
        if not held:
            return
        kinds = ", ".join(KINDS.get(r.kind, r.kind) for r in held)
        raise ThreadRefused(
            f"This thread holds {len(held)} wait{'s' if len(held) != 1 else ''} on #{task_id} ({kinds}). Settle "
            f"{'it' if len(held) == 1 else 'each'}, or hand it to your person with "
            f"`coordinator_escalate(task={task_id}, why=...)`, saying why, then unfollow."
        )

    def holds(self, thread_id: int, task_id: int, kinds: frozenset[str]) -> bool:
        """Whether the thread holds a wait of one of `kinds` on the task: its wake says what happened, so the news of
        the task leaves it out."""
        return any(
            r.thread == thread_id
            and r.task_id == task_id
            and r.kind in kinds
            and not r.on_you
            for r in self._records.values()
        )

    async def closed(self, thread: CoordinatorThread) -> None:
        """The threads' `ThreadEnding`: every wait the closed thread still holds reaches you at once, saying so."""
        self._closed.add(thread.id)
        self._threads.pop(thread.id, None)
        self._following = {
            task_id: t for task_id, t in self._following.items() if t.id != thread.id
        }
        self._titles[thread.id] = thread.title
        why = f"{_thread_label(thread.id, thread.title)} was closed."
        now = self._now()
        held = self._holding(thread.id)
        for record in held:
            self._keep(dataclasses.replace(record, on_you=True, at=now, why=why))
        if held:
            self._tell()

    def handed_over(self, task_id: int, before: str | None, after: str | None) -> None:
        """The board's owner change hook: the task left `before`'s chain for `after`'s. Each wait of it that `before`'s
        coordinators or threads hold is dropped from their chain now, and the waits are read again: one that is the new
        owner's goes to their chain (a task's own wait), and a wait of `before`'s session stays theirs, with no
        coordinator."""
        if before == after:
            return
        gone = [
            record.wait_id
            for record in self._records.values()
            if record.task_id == task_id and record.holder.person != after
        ]
        if gone:
            self._drop(gone)
        self._tell()

    def _route_of(self, record: RoutedWait) -> Route:
        title = None
        if record.thread is not None:
            title = self._titles.get(record.thread) or f"thread {record.thread}"
        holder = Holder(
            record.holder.kind.value,
            record.holder.id,
            self._label(record.holder),
            record.thread,
            title,
            record.holder.person,
        )
        on = On.YOU if record.on_you else On.COORDINATOR
        return Route(on, holder, record.timed_out, record.escalated_by, record.why)

    def _unable(
        self, key: CoordinatorKey, state: CoordinatorState | None
    ) -> str | None:
        """Why the coordinator can't hold a wait now (switched off), or None: what `_follow` hands a wait on for, and
        what `_up` passes a coordinator over for."""
        if state is None or not state.enabled:
            return f"{self._label(key)} is off."
        return None

    async def _hand(self, record: RoutedWait) -> None:
        """Wakes the coordinator, or the thread, with the wait. A coordinator that can't take it hands it to you,
        saying why; a thread that can't, as if the thread didn't exist, on the next route."""
        text = await self.describe(record)
        if record.escalated_by is not None:
            # Escalated before a restart cut its wake: it still says who handed it up, and why.
            text = _escalation(
                record.escalated_by, record.task_id, record.why or "", [text]
            )
        if record.thread is not None:
            await self._hand_thread(record, text)
            return
        try:
            await self._conversations.wake(record.holder, text, record.task_id)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            if not isinstance(error, CoordinatorError):
                log.exception(
                    "could not wake %s with %s",
                    self._label(record.holder),
                    record.wait_id,
                )
            self._update(
                record,
                on_you=True,
                why=f"{self._label(record.holder)} can't start: {error}",
            )
            self._tell()
            return
        try:
            # Read now, so an error from an earlier start isn't taken for this one's.
            self._states[record.holder] = await self._coordinators.state(record.holder)
        except Exception:
            log.exception("could not read %s", self._label(record.holder))
        self._update(record, handed=True)

    async def _hand_thread(self, record: RoutedWait, text: str) -> None:
        """Wakes the thread with the wait, in its own log. One that can't take it is marked refused: the next route
        hands the wait on as if the thread didn't exist."""
        assert record.thread is not None
        label = _thread_label(record.thread, self._titles.get(record.thread))
        try:
            await self._conversations.wake_thread(
                record.holder, record.thread, text, record.task_id
            )
        except asyncio.CancelledError:
            raise
        except Exception as error:
            if not isinstance(error, CoordinatorError):
                log.exception("could not wake %s with %s", label, record.wait_id)
            current = self._records.get(record.wait_id)
            if (
                current is not None
                and current.thread == record.thread
                and not current.on_you
            ):
                self._refused[record.wait_id] = f"{label} can't start: {error}"
                self._tell()
            return
        self._update(record, handed=True)

    def _still(self, record: RoutedWait) -> RoutedWait | None:
        """The kept wait as it is now, if it is still where `record` put it (its holder and thread, not on you): an
        escalation, a timeout or a Close meanwhile wins; a hand-over meanwhile (`handed`) does not."""
        current = self._records.get(record.wait_id)
        if (
            current is None
            or current.holder != record.holder
            or current.thread != record.thread
            or current.on_you
        ):
            return None
        return current

    def _update(self, record: RoutedWait, **changes) -> None:
        """Changes the kept wait if it is still where `record` put it: an escalation or a timeout meanwhile wins."""
        current = self._still(record)
        if current is None:
            return
        self._keep(
            dataclasses.replace(
                current,
                at=self._now() if "on_you" in changes else current.at,
                **changes,
            )
        )

    # Escalating

    async def escalate(
        self,
        place: Place,
        task_id: int,
        why: object,
        thread: CoordinatorThread | None = None,
    ) -> tuple[str, int]:
        """The coordinator of `place` hands up the waits of the task it holds, with its reason, to the next coordinator up
        (`_up`), which wakes with them, else to you. Logged as an escalation in its chat. Whom they went to, and how many:
        when the next one can't be woken, they reach you at once, and a second escalation entry says why. From one of its
        threads (`thread`), the waits that thread holds reach you at once, marked as escalated by it, logged in the
        thread. Raises InvalidRequest when it holds none, naming the thread of its own that does, if one does."""
        why = message_text(why)
        if thread is not None:
            return await self._escalate_thread(place, thread, task_id, why)
        held = [
            record
            for record in self._holding()
            if record.task_id == task_id
            and record.holder == place.key
            and record.thread is None
        ]
        if not held:
            threaded = next(
                (
                    r
                    for r in self._holding()
                    if r.task_id == task_id
                    and r.holder == place.key
                    and r.thread is not None
                ),
                None,
            )
            if threaded is not None and threaded.thread is not None:
                label = _thread_label(
                    threaded.thread, self._titles.get(threaded.thread)
                )
                raise InvalidRequest(
                    f"{label} holds #{task_id}'s wait: leave it to that thread, or Close it to have it handed to you."
                )
            raise InvalidRequest(
                f"No wait of #{task_id} is on you: `coordinator_status` lists what waits. To raise something "
                "else, say it in a reply."
            )
        now = self._now()
        up = self._up(place)
        to = self._label(up) if up is not None else YOU
        # Written first: a failed write moves nothing, and the coordinator's retry finds its waits still held.
        await self._conversations.add(
            NewEntry(
                place.key, EntryKind.ESCALATION, f"To {to}: {why}", now, task_id=task_id
            )
        )
        # A timeout meanwhile wins. Its hand-over ending meanwhile (the agent woken with it may escalate at once) does
        # not: the wait is still this coordinator's.
        held = [current for r in held if (current := self._still(r)) is not None]
        for record in held:
            if up is not None:
                moved_up = dataclasses.replace(
                    record,
                    holder=up,
                    at=now,
                    escalated_by=place.label,
                    why=why,
                    handed=False,
                )
            else:
                moved_up = dataclasses.replace(
                    record, on_you=True, at=now, escalated_by=place.label, why=why
                )
            self._records[record.wait_id] = moved_up
        # One ordered write of every wait moved, each a put that replaces: a repeat completes it.
        self._persist([record.wait_id for record in held])
        if up is not None:
            moved = [self._records[record.wait_id] for record in held]
            task = await self._task(task_id)  # once for every wait of it
            texts = [await self.describe(record, task) for record in moved]
            try:
                await self._conversations.wake(
                    up, _escalation(place.label, task_id, why, texts), task_id
                )
            except Exception as error:
                if not isinstance(error, CoordinatorError):
                    log.exception(
                        "could not wake %s with #%s's escalation", to, task_id
                    )
                refused = f"{to} can't start: {error}"
                for record in moved:
                    self._update(record, on_you=True, why=f"{why} ({refused})")
                to = YOU  # whom they reached: the escalating coordinator must not think they're with the next one
                try:
                    # An action, not a second escalation: the hand-up was one, and the tally counts it once.
                    await self._conversations.add(
                        NewEntry(
                            place.key,
                            EntryKind.ACTION,
                            f"Reached {YOU} instead: {refused}",
                            self._now(),
                            task_id=task_id,
                        )
                    )
                except Exception:
                    log.exception(
                        "could not log that #%s's escalation reached its person",
                        task_id,
                    )
            else:
                try:
                    # Read now, so an error from an earlier start isn't taken for this one's.
                    self._states[up] = await self._coordinators.state(up)
                except Exception:
                    log.exception("could not read %s", to)
                for record in moved:
                    self._update(record, handed=True)
        self._tell()
        return to, len(held)

    async def _escalate_thread(
        self, place: Place, thread: CoordinatorThread, task_id: int, why: str
    ) -> tuple[str, int]:
        """A thread hands the waits of the task it holds to you, with its reason: logged as an escalation in the
        thread."""
        held = [
            record for record in self._holding(thread.id) if record.task_id == task_id
        ]
        if not held:
            raise InvalidRequest(
                f"No wait of #{task_id} is on this thread: `coordinator_status` lists what waits, and on whom. "
                "To raise something else, say it in a reply."
            )
        now = self._now()
        entry = NewEntry(
            place.key,
            EntryKind.ESCALATION,
            f"To {YOU}: {why}",
            now,
            task_id=task_id,
            thread_id=thread.id,
        )
        await self._conversations.add(
            entry
        )  # written first: a failed write moves nothing
        label = _thread_label(thread.id, thread.title)
        moved = 0
        for record in held:
            # A timeout or a Close meanwhile wins; its hand-over ending meanwhile does not.
            if (current := self._still(record)) is not None:
                self._keep(
                    dataclasses.replace(
                        current, on_you=True, at=now, escalated_by=label, why=why
                    )
                )
                moved += 1
        self._tell()
        return YOU, moved

    def _up(self, place: Place) -> CoordinatorKey | None:
        """The next coordinator up its person's chain from `place`'s that is on, or None, you: a project's, your
        workspace's coordinator, then your organisation coordinator; a workspace's, your organisation's; the
        organisation's, none. The chain stays in one person and in this routing's organisation."""
        person = place.person
        organisation = organisation_key(self._places.organisation_id, person)
        chain: list[CoordinatorKey]
        match place.key.kind:
            case Kind.PROJECT:
                chain = [organisation]
                if place.workspace_id is not None:
                    chain.insert(0, workspace_key(place.workspace_id, person))
            case Kind.WORKSPACE:
                chain = [organisation]
            case _:
                chain = []
        return next(
            (key for key in chain if self._unable(key, self._states.get(key)) is None),
            None,
        )

    # What a wake says

    async def describe(self, record: RoutedWait, task: TaskView | None = None) -> str:
        """The wait as a coordinator is woken with it: its task (read here unless given), the kind of wait, its agent,
        what the inbox would have said (cut short past `SAID` characters), when it reaches your person, and the commands
        that act on it."""
        if task is None:
            task = await self._task(record.task_id)
        title = f' "{task.title}"' if task is not None else ""
        project = self._projects.get(task.project_id, "") if task is not None else ""
        where = f" ({project})" if project else ""
        lines = [
            f"#{record.task_id}{title}{where} waits on someone: {KINDS.get(record.kind, record.kind)}."
        ]
        if task is not None and (said := _inbox_line(record, task)):
            lines.append(
                f"The inbox says: {cut_short(said, SAID, f'`coordinator_show(task={record.task_id})` has it whole')}"
            )
        due = record.began + self._timeout
        lines.append(
            f"It began at {_hhmm(record.began)} UTC; it reaches your person at {_hhmm(due)} UTC unless it ends first or "
            "you escalate it."
        )
        n = record.task_id
        up = "hand it to your person" if record.thread is not None else "hand it up"
        if record.kind == WaitKind.LANDING.value and task is not None and task.held:
            # Held at its landing refusal limit (a final column adds no wait of its own for the hold): a retry is refused.
            lines.append(
                f"#{n} is held, a hold only your person lifts: only they go on. Read why with "
                f"`coordinator_show(task={n})`, then {up} with `coordinator_escalate(task={n}, why=...)`: `why` says what "
                "you saw. Or leave it to your person."
            )
        elif (
            record.kind == WaitKind.LANDING.value
        ):  # what a landing that failed takes, not an agent's request
            lines.append(
                f"Read why it failed with `coordinator_show(task={n})`. When a retry can clear it, run "
                f"`coordinator_retry_landing(task={n})` (its pull request closed on the forge: `coordinator_reopen_pr(task={n})` "
                "first); "
                f"else {up} with `coordinator_escalate(task={n}, why=...)`, saying why."
            )
        elif (
            record.kind == WaitKind.ENDED.value
        ):  # no session to read, nothing at a request
            # Named, since `resume` alone refuses a column with several agents' sessions.
            exited = _exited_session(task) if task is not None else None
            agent = (
                f", agent={json.dumps(exited.agent)}"
                if exited is not None and exited.agent
                else ""
            )
            lines.append(
                f"Its agent session ended. Read how it ended with `coordinator_show(task={n})` (its end reason, and "
                f"the notes and summary it left). When nothing says it would exit again, run "
                f"`coordinator_resume(task={n}{agent})`; else {up} with `coordinator_escalate(task={n}, why=...)`, "
                "saying what you saw."
            )
        else:
            lines.append(
                f"Read the agent's session with `coordinator_session(task={n})`, answer it with `coordinator_answer(task={n}, request=..., answer=...)` or "
                f"`coordinator_tell(task={n}, text=...)`, "
                f"or {up} with `coordinator_escalate(task={n}, why=...)`, saying why."
            )
        return "\n".join(lines)

    async def _task(self, task_id: int) -> TaskView | None:
        try:
            return await self._tasks.task(task_id)
        except Exception:
            log.exception("could not read #%s for its wait", task_id)
            return None

    # Helpers

    def _label(self, key: CoordinatorKey) -> str:
        return self._labels.get(key.scope) or (
            state.label if (state := self._states.get(key)) else str(key)
        )

    def _keep(self, record: RoutedWait) -> None:
        self._records[record.wait_id] = record
        self._persist([record.wait_id])

    def _persist(self, wait_ids: list[str]) -> None:
        """Saves each as routing holds it now, or removes it: in order, the latest state winning."""
        task = self._spawn(self._write(list(wait_ids)))
        self._writing.add(task)
        task.add_done_callback(self._writing.discard)

    async def _write(self, wait_ids: list[str]) -> None:
        async with self._writes:
            try:
                kept = [
                    self._records[wait_id]
                    for wait_id in wait_ids
                    if wait_id in self._records
                ]
                for record in kept:
                    await self._store.save(record)
                if gone := [
                    wait_id for wait_id in wait_ids if wait_id not in self._records
                ]:
                    await self._store.remove(gone)
            except Exception:
                log.exception("could not keep where waits are routed")

    def _arm(self, at: datetime) -> None:
        """Reads the waits again at `at`, when a wait on a coordinator times out: the earliest one alone."""
        if (
            self._timer is not None
            and not self._timer[1].done()
            and self._timer[0] <= at
        ):
            return
        if self._timer is not None:
            self._timer[1].cancel()
        delay = max(0.0, (at - self._now()).total_seconds()) + 0.05
        # Not one of `_pending`: what `settled` waits for is work under way, not a timer.
        self._timer = (at, asyncio.get_running_loop().create_task(self._due(delay)))

    async def _due(self, delay: float) -> None:
        await asyncio.sleep(delay)
        self._timer = None
        self._tell()

    def _tell(self) -> None:
        for listener in list(self._listeners):
            try:
                listener()
            except Exception:
                log.exception("a routing listener failed")

    def _spawn(self, work) -> asyncio.Task:
        task = asyncio.get_running_loop().create_task(work)
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)
        return task

    def _now(self) -> datetime:
        return self._clock().astimezone(UTC)


def cut_short(text: str, room: int, whole: str) -> str:
    """`text` within `room` characters: past it, its start and a word saying where it is whole. Shared with the news
    of followed tasks."""
    if len(text) <= room:
        return text
    marker = f" … (cut short: {whole})"
    return text[: max(0, room - len(marker))].rstrip() + marker


def _escalation(label: str, task_id: int, why: str, texts: list[str]) -> str:
    """What the coordinator up the chain is woken with when one escalates to it: who and why, then each wait, within
    MAX_REASON. The reason is cut first, keeping at least a few lines of it; past that, the waits that don't fit are
    left out, named by their count."""
    head = f"{label} escalated #{task_id} to you: "
    whole = f"`coordinator_log` of {label} has it whole"
    room = MAX_REASON - len(head) - 2 - len("\n\n".join(texts))
    if room >= 1_000 or len(why) <= room:
        return head + cut_short(why, max(room, 0), whole) + "\n\n" + "\n\n".join(texts)
    why = cut_short(why, 1_000, whole)
    kept: list[str] = []
    more = f"\n\n(and more waits of #{task_id}: `coordinator_status` lists them)"
    for text in texts:
        if (
            len(head) + len(why) + 2 + len("\n\n".join([*kept, text])) + len(more)
            > MAX_REASON
        ):
            break
        kept.append(text)
    tail = more if len(kept) < len(texts) else ""
    return head + why + "\n\n" + "\n\n".join(kept) + tail


def _ours(wait: Wait, person: str) -> bool:
    """Whether the wait may go to `person`'s chain: it is on them, and its task is theirs."""
    return wait.person == person and wait.task_owner == person


def _thread_label(thread_id: int, title: str | None) -> str:
    """How a thread is named where its waits go: `Thread 7 "Fix the CI"`."""
    return f'Thread {thread_id} "{title}"' if title else f"Thread {thread_id}"


def _hhmm(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%H:%M")


def _session(wait_id: str) -> str | None:
    """An agent's wait names its agent session: `agent:<session>`."""
    if not wait_id.startswith("agent:"):
        return None
    return wait_id.removeprefix("agent:")


def _exited_session(task: TaskView) -> SessionView | None:
    """The session an `ended` wait is about, picked as the rule picks it: the task's latest in its column that
    isn't a helper's, when its agent exited."""
    return exited_worker(task.sessions, task.stage)


def _inbox_line(record: RoutedWait, task: TaskView) -> str | None:
    """What the inbox would have said of the wait."""
    kind = WaitKind(record.kind) if record.kind in WaitKind._value2member_map_ else None
    if (session_id := _session(record.wait_id)) is not None:
        session = next(
            (s for s in task.sessions if s.live and s.session_id == session_id), None
        )
        who = (
            f"{session.label} ({session_id})"
            if session
            else f"The agent session {session_id}"
        )
        if kind is WaitKind.BLOCKED:
            return f"{who} waits at an open request."
        if kind is WaitKind.BACKGROUND:
            return f"{who} still waits on background work: it may be stuck."
        return f"{who} finished its turn: the task waits for a move."
    if kind is WaitKind.HELD:
        return f"Held: {task.held or 'held'}"
    if kind is WaitKind.LANDING:
        return f"Landing failed: {task.landing_error or 'unknown error'}"
    if kind is WaitKind.START:
        failed = next((s for s in task.sessions if s.status == "failed"), None)
        return (
            f"{failed.label} failed to start: {failed.error or 'unknown error'}"
            if failed
            else "An agent failed to start."
        )
    if kind is WaitKind.VOTE:
        return (
            "Vote missing: agents of its column ended without voting for the same move."
        )
    if kind is WaitKind.ENDED:
        if (exited := _exited_session(task)) is None:
            return "An agent exited."
        when = f" at {_hhmm(exited.ended_at)} UTC" if exited.ended_at else ""
        return (
            f"{exited.label} exited{when}: {exited.end_reason or 'its agent exited'}."
        )
    return None

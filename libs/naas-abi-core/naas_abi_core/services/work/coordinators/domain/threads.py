"""A coordinator's threads: focused side conversations, one per thing to fix or job to run, each
worked by an agent of its own beside the coordinator's main session, on a scope of one or more projects.

- **Scope.** A thread's projects are within its coordinator's scope: a project coordinator's threads have its project, a
  workspace's any of its projects, the organisation's any projects of any workspaces. It follows only tasks of its
  coordinator's person, acts on tasks of its projects and reads whatever its coordinator may (the ops narrow it,
  `acting_place`). Following a task of another project of that scope adds the project, and its log says so.
- **Which coordinator.** Opened for projects or tasks without naming the coordinator, a thread goes to the lowest of its
  opener's chain that is on and covers them all (`cover`): one project's own, else its workspace's, else the
  organisation's; several of one workspace, the workspace's, else the organisation's; several workspaces, the
  organisation's. With none on, it is refused, naming which to switch on.
- **Hand-over.** A task handed over to another person (`handed_over`) leaves its old owner's threads: each that followed
  it stops following it, with a line in its log.
- **Cap.** At most `max_open_threads` open threads per coordinator (Settings → Coordinators, 6 by default): wrapped-up and
  closed ones don't count, and a refusal names the open ones.
- **One open thread per task.** A task is followed by one open thread at most: a refusal names the thread that has it.
- **Reopening.** Writing in a wrapped-up or closed thread opens it again, in the same conversation, unless the cap is full
  or one of its tasks has another open thread now.
- **Ending.** Its agent's wrap-up (a summary required) and my Close each stop its agent and free its tasks. The wrap-up's
  summary goes in the main chat as a `thread` entry, which wakes nobody. A wrap-up is refused while the thread holds a
  wait, and a Close hands what it holds to me, through `ThreadEnding` (routing's).
- **Followed since.** It follows each task from its opening, its `follow`, or its reopening: a wait on the task
  goes to it only when it began after that.
- **Gone places.** A thread loses a project that is removed, or that left its coordinator's scope; one with none left, or
  whose coordinator is gone, closes.

The main chat gets a `thread` entry (`ThreadEvent`) as a thread opens, wraps up and closes. Its agent's runtime is
`Coordinators`' (`wake_thread`, `stop_thread`), keyed by the thread."""

import asyncio
import logging
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Protocol

from naas_abi_core.services.work.coordinators.domain.conversations import (
    NOT_YOUR_COORDINATOR,
    Conversations,
    author_name,
    from_sender,
    message_text,
)
from naas_abi_core.services.work.coordinators.domain.coordinators import (
    ANYONE,
    Coordinators,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    LOG_PAGE,
    MAX_LOG_PAGE,
    MAX_SUMMARY,
    MAX_THREAD_PROJECTS,
    MAX_THREAD_TASKS,
    MAX_THREAD_TITLE,
    NOT_THEIRS,
    ORGANISATION_LABEL,
    THREAD_ORDER,
    CoordinatorError,
    CoordinatorKey,
    CoordinatorNotFound,
    CoordinatorThread,
    EntryKind,
    InvalidRequest,
    Kind,
    LogEntry,
    LogTally,
    NewEntry,
    NewThread,
    Opener,
    OutOfScope,
    Place,
    ScopeProject,
    ThreadEvent,
    ThreadEventKind,
    ThreadRun,
    ThreadStatus,
    organisation_key,
    project_key,
    whole_number,
    workspace_key,
)
from naas_abi_core.services.work.coordinators.ports import (
    ConversationLog,
    CoordinatorPlaces,
    CoordinatorThreads,
    TaskAgents,
)

log = logging.getLogger(__name__)

WORK = "work"  # who closes a thread whose last project went
ENDED_SHOWN = 10  # wrapped-up and closed threads each coordinator carries on the board, latest first
NO_TITLE = "A thread needs a title: one line, up to {n} characters."
NO_PROJECTS = "Name the thread's projects or tasks: it works on one or more projects of its coordinator's scope."


class ThreadRefused(CoordinatorError):
    """A thread that can't be opened, reopened, or follow a task now, and why: the cap is full, a task has another open
    thread, no coordinator covering it is on."""


class ThreadEnding(Protocol):
    """What a thread's waits hold up at its end: `WaitRouting` is the API's."""

    async def check_wrap_up(self, thread: CoordinatorThread) -> None:
        """Raises ThreadRefused, saying why, while the thread holds a wait: it settles or escalates it first."""
        ...

    async def check_unfollow(self, thread: CoordinatorThread, task_id: int) -> None:
        """Raises ThreadRefused, saying why, while the thread holds a wait on the task: it settles or escalates it first."""
        ...

    async def closed(self, thread: CoordinatorThread) -> None:
        """Hands whatever the closed thread still holds to me."""
        ...


class NoWaits:
    """Threads that take no wait (without routing, in tests): nothing holds a wrap-up, nothing is handed back at a
    Close."""

    async def check_wrap_up(self, thread: CoordinatorThread) -> None:
        return None

    async def check_unfollow(self, thread: CoordinatorThread, task_id: int) -> None:
        return None

    async def closed(self, thread: CoordinatorThread) -> None:
        return None


@dataclass(frozen=True)
class ProjectName:
    id: int
    name: str
    workspace: str

    def __str__(self) -> str:
        return f"{self.workspace}/{self.name}"


@dataclass(frozen=True)
class ThreadView:
    """A thread as the routes and the board show it: its projects by name, what I haven't read in it (`tally`), and its
    agent's run (live, starting, its session, why its last start failed)."""

    thread: CoordinatorThread
    projects: tuple[ProjectName, ...]
    tally: LogTally
    run: ThreadRun


def _still_open(thread: CoordinatorThread) -> CoordinatorThread:
    """The thread, read again under the lock, while it is open: what its agent does refuses once a Close or a wrap-up
    ended it. Raises InvalidRequest."""
    if not thread.is_open:
        raise InvalidRequest(
            f"Thread {thread.id} is {thread.status.value.replace('_', ' ')} already."
        )
    return thread


def title_text(value: object) -> str:
    """A thread's title as kept: one line, trimmed, within MAX_THREAD_TITLE. Raises InvalidRequest."""
    if not isinstance(value, str):
        raise InvalidRequest(NO_TITLE.format(n=MAX_THREAD_TITLE))
    title = " ".join(value.split())
    if not title or len(title) > MAX_THREAD_TITLE:
        raise InvalidRequest(NO_TITLE.format(n=MAX_THREAD_TITLE))
    return title


def summary_text(value: object) -> str:
    """A wrap-up's summary: not empty, within MAX_SUMMARY. Raises InvalidRequest."""
    if not isinstance(value, str) or not value.strip():
        raise InvalidRequest(
            "Wrap up with a short summary: what was done, and what is left."
        )
    text = value.strip()
    if len(text) > MAX_SUMMARY:
        raise InvalidRequest(
            f"That summary is {len(text):,} characters: keep it under {MAX_SUMMARY:,}."
        )
    return text


def _ids(value: object, what: str, most: int) -> tuple[int, ...]:
    """Ids as given, each once, in order. Raises InvalidRequest."""
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)) or len(value) > most:
        raise InvalidRequest(f"A thread's {what} are a list of up to {most} ids.")
    ids: list[int] = []
    for item in value:
        number = whole_number(item, f"A thread's {what} are ids: whole numbers from 1.")
        if number not in ids:
            ids.append(number)
    return tuple(ids)


def acting_place(place: Place, thread: CoordinatorThread) -> Place:
    """Its coordinator's place narrowed to the thread's projects: what a thread's ops act on. It reads whatever
    its coordinator may, through the coordinator's own place."""
    return replace(
        place, projects=tuple(p for p in place.projects if p.id in thread.projects)
    )


class Threads:
    def __init__(
        self,
        store: CoordinatorThreads,
        coordinators: Coordinators,
        conversations: Conversations,
        entries: ConversationLog,
        places: CoordinatorPlaces,
        tasks: TaskAgents,
        ending: ThreadEnding | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        """`tasks`: what a followed task's project is. `ending`: what a thread's waits hold up at its end, none
        without it."""
        self._store = store
        self._coordinators = coordinators
        self._conversations = conversations
        self._entries = entries
        self._places = places
        self._tasks = tasks
        self._ending = ending or NoWaits()
        self._clock = clock
        # Every change of which threads are open and what they follow: the cap and the one-open-thread-per-task rule hold
        # across two openings, a reopening and a follow at once.
        self._lock = asyncio.Lock()
        # One per thread, around each change of its status and what follows from it (its agent woken or stopped): a
        # message that reopens a thread waits until a wrap-up or Close has stopped its agent, so its reason isn't cleared
        # by that stop. Taken before `_lock`, never inside it.
        self._thread_locks: dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._names: dict[
            int, ProjectName
        ] = {}  # every project's name as last read, to name one that went
        self._listeners: list[Callable[[], None]] = []
        self._pending: set[asyncio.Task] = set()

    def on_change(self, listener: Callable[[], None]) -> None:
        """Hears a thread open, change, wrap up or close: the board shows it."""
        self._listeners.append(listener)

    # Reading

    async def get(self, thread_id: int) -> CoordinatorThread:
        """Raises CoordinatorNotFound."""
        thread = await self._store.get(thread_id)
        if thread is None:
            raise CoordinatorNotFound(f"There is no thread {thread_id}.")
        return thread

    async def of(self, key: CoordinatorKey, thread_id: int) -> CoordinatorThread:
        """The thread, when it is that coordinator's: the routes reach a thread through its coordinator, whose access is
        its threads'. Raises CoordinatorNotFound."""
        thread = await self._store.get(thread_id)
        if thread is None or thread.key != key:
            raise CoordinatorNotFound(
                f"{_coordinator_name(key).capitalize()} has no thread {thread_id}."
            )
        return thread

    async def view(self, thread: CoordinatorThread) -> ThreadView:
        names = await self._project_names()
        tally = (await self._entries.thread_tallies([(thread.key, thread.id)]))[
            thread.id
        ]
        return self._view(thread, names, tally, self._coordinators.thread_runs())

    async def listed(
        self, key: CoordinatorKey, ended: int | None = None
    ) -> list[ThreadView]:
        """Every thread of the coordinator: the open ones, then those wrapped up, then those closed, newest first in
        each. With `ended` (the `threads` view's), the open ones, then only that many of the wrapped up and closed, the
        latest ended first: only those are viewed, their unread counted. Raises CoordinatorNotFound."""
        await self._place(key)
        threads = sorted(
            await self._store.of(key), key=lambda t: (THREAD_ORDER[t.status], -t.id)
        )
        if ended is not None:
            latest = sorted(
                (t for t in threads if not t.is_open),
                key=lambda t: (t.ended_at or t.updated_at, t.id),
                reverse=True,
            )
            threads = [t for t in threads if t.is_open] + latest[:ended]
        return await self._views(threads)

    async def ended_count(self, key: CoordinatorKey) -> int:
        """How many of the coordinator's threads are wrapped up or closed."""
        return sum(1 for t in await self._store.of(key) if not t.is_open)

    async def board(self) -> dict[CoordinatorKey, list[ThreadView]]:
        """What every board build shows: each coordinator's open threads and its last ended ones, as `listed`
        orders them, read at once."""
        threads = sorted(
            await self._store.listed(ENDED_SHOWN),
            key=lambda t: (THREAD_ORDER[t.status], -t.id),
        )
        by_key: dict[CoordinatorKey, list[ThreadView]] = {}
        for view in await self._views(threads):
            by_key.setdefault(view.thread.key, []).append(view)
        return by_key

    async def _views(self, threads: list[CoordinatorThread]) -> list[ThreadView]:
        if not threads:
            return []
        names = await self._project_names()
        tallies = await self._entries.thread_tallies([(t.key, t.id) for t in threads])
        runs = self._coordinators.thread_runs()
        return [self._view(t, names, tallies[t.id], runs) for t in threads]

    @staticmethod
    def _view(
        thread: CoordinatorThread,
        names: dict[int, ProjectName],
        tally: LogTally,
        runs: dict[int, ThreadRun],
    ) -> ThreadView:
        projects = tuple(
            names.get(p, ProjectName(p, f"project {p}", "")) for p in thread.projects
        )
        return ThreadView(thread, projects, tally, runs.get(thread.id, ThreadRun()))

    async def page(
        self,
        key: CoordinatorKey,
        thread_id: int,
        before: int | None = None,
        limit: int = LOG_PAGE,
    ) -> tuple[list[LogEntry], bool]:
        """Its log, a page at a time, as a main chat's. Raises CoordinatorNotFound or InvalidRequest."""
        await self.of(key, thread_id)
        return await self._conversations.page(key, before, limit, thread_id)

    async def since(
        self, key: CoordinatorKey, thread_id: int, after: int, limit: int = MAX_LOG_PAGE
    ) -> list[LogEntry]:
        return await self._conversations.since(key, after, limit, thread_id)

    async def mark_read(
        self, key: CoordinatorKey, thread_id: int, up_to: int, by: str
    ) -> ThreadView:
        """Its person (`by`, always given) read the thread up to the entry `up_to`, never past its newest. Raises
        OutOfScope for another person, CoordinatorNotFound or InvalidRequest."""
        if by != key.person:
            raise OutOfScope(NOT_YOUR_COORDINATOR)
        thread = await self.of(key, thread_id)
        await self._conversations.mark_read_in(key, up_to, thread_id)
        return await self.view(thread)

    async def following(self) -> dict[int, CoordinatorThread]:
        """Each task an open thread follows, with that thread: the one that takes its new waits."""
        return {
            task_id: thread
            for thread in await self._store.opened()
            for task_id in thread.tasks
        }

    async def task_project(self, task_id: object) -> int:
        """The project of a task. Raises InvalidRequest when there is none."""
        return (
            await self._task(
                whole_number(task_id, "A thread's tasks are ids: whole numbers from 1.")
            )
        ).project_id

    # Which coordinator

    async def cover(self, project_ids: tuple[int, ...], person: str) -> CoordinatorKey:
        """The lowest coordinator of the person's chain that is on and covers every project: one project's own, else its
        workspace's, else the organisation's; several of one workspace, the workspace's, else the organisation's;
        several workspaces, the organisation's. Raises ThreadRefused, naming which to switch on, when none is, or
        InvalidRequest for an unknown project or none."""
        if not project_ids:
            raise InvalidRequest(NO_PROJECTS)
        projects = await self._projects(project_ids, person)
        candidates: list[tuple[CoordinatorKey, str]] = []
        workspaces = {workspace_id for workspace_id, _ in projects.values()}
        if len(projects) == 1:
            ((project_id, (_, place)),) = projects.items()
            candidates.append(
                (
                    project_key(project_id, person),
                    f"the coordinator of {place.workspace}/{place.project}",
                )
            )
        if len(workspaces) == 1:
            workspace_id = next(iter(workspaces))
            workspace = next(iter(projects.values()))[1].workspace
            candidates.append(
                (
                    workspace_key(workspace_id, person),
                    f"the coordinator of {workspace}",
                )
            )
        candidates.append(
            (self._coordinators.organisation(person), "the organisation coordinator")
        )
        enabled = {
            state.key
            for state in await self._coordinators.states(person)
            if state.enabled
        }
        for key, _ in candidates:
            if key in enabled:
                return key
        names = [name for _, name in candidates]
        which = (
            names[0] if len(names) == 1 else f"{', '.join(names[:-1])} or {names[-1]}"
        )
        listed = ", ".join(
            f"{place.workspace}/{place.project}" for _, place in projects.values()
        )
        raise ThreadRefused(
            f"No coordinator covering {listed} is on: switch on {which}."
        )

    async def _projects(
        self, project_ids: tuple[int, ...], person: str
    ) -> dict[int, tuple[str, Place]]:
        """Each project's workspace and the person's coordinator's place of it. Raises InvalidRequest for an unknown
        one."""
        places = {
            p.key.project_id: p
            for p in await self._places.places(person)
            if p.key.kind is Kind.PROJECT and p.workspace_id is not None
        }
        found: dict[int, tuple[str, Place]] = {}
        for project_id in project_ids:
            place = places.get(project_id)
            if place is None or place.workspace_id is None:
                raise InvalidRequest(f"There is no project {project_id}.")
            found[project_id] = (place.workspace_id, place)
        return found

    # Opening

    async def open(
        self,
        key: CoordinatorKey | None,
        title: object,
        text: object,
        opener: Opener,
        projects: object = None,
        tasks: object = None,
    ) -> CoordinatorThread:
        """A new thread, open, on `key` (or on the lowest coordinator of the opener's chain that covers its projects and
        is on, when None), with `text` as its opening message, which its agent starts on at once. Its projects are those
        named and those of its tasks, each a task of the coordinator's person. Raises InvalidRequest (no title, text,
        projects, an unknown project or task, no opener to pick a chain by), OutOfScope (a project outside the
        coordinator's scope, another person's task, another person's coordinator), ThreadRefused (the cap full, a task
        followed by another open thread, no coordinator covering it on) or StartRefused (its coordinator off, its
        session refused): then nothing is kept."""
        title = title_text(title)
        text = message_text(text)
        project_ids = _ids(projects, "projects", MAX_THREAD_PROJECTS)
        task_ids = _ids(tasks, "tasks", MAX_THREAD_TASKS)
        person = key.person if key is not None else opener.principal_id
        if person is None:
            raise InvalidRequest(
                "A thread opens on a coordinator of a person: name its coordinator."
            )
        # A person opens one on their own coordinator alone: an opener of no known person opens none. The coordinator
        # itself opens one on its own key (`ops`), for its person.
        if (
            key is not None
            and not opener.coordinator
            and opener.principal_id != key.person
        ):
            raise OutOfScope(NOT_YOUR_COORDINATOR)
        for task_id in task_ids:
            task = await self._task(task_id)
            if task.owner_id != person:
                raise OutOfScope(NOT_THEIRS.format(task=task_id))
            project_ids = _joined(project_ids, task.project_id)
        if key is None:
            key = await self.cover(project_ids, person)
        place = await self._place(key)
        if not project_ids and key.kind is Kind.PROJECT:
            project_ids = (key.project_id,)
        if not project_ids:
            raise InvalidRequest(NO_PROJECTS)
        if len(project_ids) > MAX_THREAD_PROJECTS:
            raise InvalidRequest(
                f"A thread works on up to {MAX_THREAD_PROJECTS} projects."
            )
        _within(place, project_ids)
        async with self._lock:
            opened = await self._store.opened()
            await self._check_cap(place, opened)
            _no_other(task_ids, opened)
            await self._coordinators.check_thread_start(key)
            now = self._clock()
            thread = await self._store.add(
                NewThread(key, title, text, opener, project_ids, task_ids, now)
            )
        await self._conversations.add(
            NewEntry(
                key, EntryKind.YOU, text, now, author=opener.name, thread_id=thread.id
            )
        )
        where = ", ".join(str(n) for n in (await self._project_names_of(thread)))
        said = f'{opener.name} opened thread {thread.id} "{title}" on {where}.'
        event = ThreadEvent(
            thread.id,
            ThreadEventKind.OPENED,
            title,
            opener.name,
            by_you=not opener.coordinator,
        )
        await self._conversations.add(
            NewEntry(key, EntryKind.THREAD, said, now, thread=event)
        )
        self._changed()
        await self._start(thread)
        return thread

    async def _start(
        self, thread: CoordinatorThread, reason: str | None = None
    ) -> None:
        """Its agent starts on it, or takes `reason`. A refusal after the checks (its session refused between them)
        is kept in its run's `error`, which the board shows: writing in it again starts it."""
        try:
            await self._coordinators.wake_thread(thread.key, thread.id, reason)
        except CoordinatorError as refused:
            log.info("thread %s's agent didn't start: %s", thread.id, refused)
        self._changed()

    async def _check_cap(self, place: Place, opened: list[CoordinatorThread]) -> None:
        cap = (await self._coordinators.settings()).max_open_threads
        mine = [t for t in opened if t.key == place.key]
        if len(mine) >= cap:
            listed = "; ".join(f'{t.id} "{t.title}"' for t in mine)
            raise ThreadRefused(
                f"{place.label} has {len(mine)} open threads, as many as Settings → Coordinators allows ({cap}): wrap "
                f"up or close one first. Open: {listed}."
            )

    # Writing in one

    async def message(
        self,
        key: CoordinatorKey,
        thread_id: int,
        author: str,
        text: object,
        by: str,
        in_person: bool = True,
    ) -> LogEntry:
        """A message in the thread from its coordinator's person (`by`, their principal id, always given; `author`, their
        name), typed into its agent marked "From <author>:" (it starts, resuming its conversation, if need be). Written
        `in_person` (not by an agent or a key acting for them), it starts its agent after a failed start too. A
        wrapped-up or closed thread opens again first, unless the cap is full or one of its tasks has another open thread
        now. Raises OutOfScope (another person), ThreadRefused, StartRefused (its coordinator off, its session refused:
        nothing is kept), CoordinatorNotFound or InvalidRequest."""
        if by != key.person:
            raise OutOfScope(NOT_YOUR_COORDINATOR)
        text = message_text(text)
        author = author_name(author)
        await self.of(key, thread_id)
        async with self._thread_locks[thread_id]:
            # A wrap-up or Close under way has stopped its agent by now: what this message reopens stays reopened.
            before = await self.get(thread_id)
            if not before.is_open:
                await self._reopen(before)
            try:
                await self._coordinators.wake_thread(
                    key,
                    thread_id,
                    from_sender(author, text),
                    message=True,
                    again=in_person,
                )
            except CoordinatorError:
                if not before.is_open:
                    # Its agent can't take it after all (its session refused, its coordinator off): the thread is
                    # as it was, holding no slot of the cap and none of its tasks, and nothing is kept.
                    await self._store.save(before)
                raise
            entry = await self._conversations.add(
                NewEntry(
                    key,
                    EntryKind.YOU,
                    text,
                    self._clock(),
                    author=author,
                    thread_id=thread_id,
                )
            )
        self._changed()
        return entry

    async def _reopen(self, thread: CoordinatorThread) -> CoordinatorThread:
        """Open again, under its thread's lock: the cap and the one-open-thread-per-task rule apply again. The last
        wrap-up's summary and end go: the main chat's card keeps them. Raises ThreadRefused or StartRefused."""
        async with self._lock:
            opened = await self._store.opened()
            try:
                await self._check_cap(await self._place(thread.key), opened)
                _no_other(thread.tasks, opened)
            except ThreadRefused as refused:
                raise ThreadRefused(
                    f"Thread {thread.id} can't open again: {refused}"
                ) from None
            await self._coordinators.check_thread_start(thread.key)
            now = self._clock()
            # It follows its tasks again from now: a wait that began while it was ended isn't its.
            thread = replace(
                thread.refollowed(now),
                status=ThreadStatus.OPEN,
                updated_at=now,
                summary="",
                ended_at=None,
            )
            await self._store.save(thread)
        return thread

    # What its agent does

    async def follow(
        self, thread: CoordinatorThread, task_id: object
    ) -> tuple[CoordinatorThread, LogEntry | None]:
        """The thread follows the task, one of its coordinator's scope: a task of another project there adds that project
        to the thread's, and its log says so. Following it again changes nothing (None). Raises InvalidRequest (no such
        task, or the thread ended meanwhile), OutOfScope (outside its coordinator's scope), ThreadRefused (another open
        thread follows it)."""
        number = whole_number(
            task_id,
            "`coordinator_follow` takes a task number, like `coordinator_follow(task=44)`",
        )
        task = await self._task(number)
        place = await self._place(thread.key)
        if task.project_id not in {p.id for p in place.projects}:
            raise OutOfScope(
                f"#{number} is in a project outside your coordinator's scope."
            )
        if not place.owns(task.owner_id):
            raise OutOfScope(NOT_THEIRS.format(task=number))
        async with self._lock:
            thread = _still_open(
                await self.get(thread.id)
            )  # a Close or wrap-up may have won the race
            if number in thread.tasks:
                return thread, None
            joins = task.project_id not in thread.projects
            if len(thread.tasks) >= MAX_THREAD_TASKS:
                raise InvalidRequest(
                    f"This thread follows {len(thread.tasks)} tasks, the most a thread follows: unfollow one first."
                )
            if joins and len(thread.projects) >= MAX_THREAD_PROJECTS:
                raise InvalidRequest(
                    f"#{number}'s project would be this thread's {len(thread.projects) + 1}th: a thread works on up to "
                    f"{MAX_THREAD_PROJECTS} projects."
                )
            _no_other(
                (number,), [t for t in await self._store.opened() if t.id != thread.id]
            )
            now = self._clock()
            # Since now: a wait on it that began before stays where routing put it.
            thread = replace(
                thread.with_tasks((*thread.tasks, number), since=now),
                projects=_joined(thread.projects, task.project_id),
                updated_at=now,
            )
            await self._store.save(thread)
        done = f'Followed #{number} "{task.title}".'
        if joins:
            name = next(
                n
                for n in await self._project_names_of(thread)
                if n.id == task.project_id
            )
            done += f" Its project {name} joins this thread's projects."
        entry = await self._conversations.action(thread.key, done, number, thread.id)
        self._changed()
        return thread, entry

    async def unfollow(
        self, thread: CoordinatorThread, task_id: object
    ) -> tuple[CoordinatorThread, LogEntry]:
        """The thread no longer follows the task; its projects stay. Raises InvalidRequest when it didn't follow it or the
        thread ended meanwhile, or ThreadRefused while it holds a wait on it."""
        number = whole_number(
            task_id,
            "`coordinator_unfollow` takes a task number, like `coordinator_unfollow(task=44)`",
        )
        async with self._lock:
            thread = _still_open(await self.get(thread.id))
            if number not in thread.tasks:
                followed = ", ".join(f"#{t}" for t in thread.tasks) or "none"
                raise InvalidRequest(
                    f"This thread doesn't follow #{number}: it follows {followed}."
                )
            await self._ending.check_unfollow(
                thread, number
            )  # not while it holds a wait on it
            thread = replace(
                thread.with_tasks(tuple(t for t in thread.tasks if t != number)),
                updated_at=self._clock(),
            )
            await self._store.save(thread)
        entry = await self._conversations.action(
            thread.key, f"Stopped following #{number}.", number, thread.id
        )
        self._changed()
        return thread, entry

    async def wrap_up(
        self, thread: CoordinatorThread, summary: object
    ) -> tuple[CoordinatorThread, LogEntry]:
        """Its agent wraps the thread up once the thing is done: it stops, its tasks are free again, and the summary goes
        in the main chat as a `thread` entry that wakes nobody. Raises InvalidRequest (no summary) or ThreadRefused (it
        holds a wait)."""
        text = summary_text(summary)
        async with self._thread_locks[thread.id]:
            async with self._lock:
                thread = _still_open(await self.get(thread.id))
                if await self._coordinators.thread_queued(thread.key, thread.id):
                    # Written in the thread, or a wait or news of a task, not typed into the agent yet: its wrap-up
                    # would drop it unread.
                    raise InvalidRequest(
                        "Something for this thread hasn't reached you yet (a message, a wait or news of a task it "
                        "follows): read it, then wrap up."
                    )
                await self._ending.check_wrap_up(thread)
                now = self._clock()
                thread = replace(
                    thread,
                    status=ThreadStatus.WRAPPED_UP,
                    summary=text,
                    updated_at=now,
                    ended_at=now,
                )
                await self._store.save(thread)
            # Stopped before a message can reopen it (it waits on the thread's lock): the stop clears what waited to go in.
            await self._stop(thread)
        await self._conversations.action(
            thread.key, f"Wrapped up:\n\n{text}", thread=thread.id
        )
        said = f'Thread {thread.id} "{thread.title}" wrapped up:\n\n{text}'
        event = ThreadEvent(
            thread.id,
            ThreadEventKind.WRAPPED_UP,
            thread.title,
            await self._label(thread.key),
            text,
        )
        entry = await self._conversations.add(
            NewEntry(thread.key, EntryKind.THREAD, said, now, thread=event)
        )
        self._changed()
        return thread, entry

    # Closing

    async def close(
        self, key: CoordinatorKey, thread_id: int, author: str, by: str
    ) -> CoordinatorThread:
        """Its person's Close (`by`, their principal id, always given; `author`, their name): always works. It stops the
        thread's agent, frees its tasks, hands what it still holds to them, and logs a `thread` entry in the main chat. A
        closed thread stays as it is. Raises OutOfScope (another person) or CoordinatorNotFound."""
        if by != key.person:
            raise OutOfScope(NOT_YOUR_COORDINATOR)
        thread = await self.of(key, thread_id)
        if thread.status is ThreadStatus.CLOSED:
            return thread
        return await self._close(thread, author_name(author), by_you=True)

    async def _close(
        self, thread: CoordinatorThread, by: str, by_you: bool, why: str = ""
    ) -> CoordinatorThread:
        async with self._thread_locks[thread.id]:
            async with self._lock:
                thread = await self.get(thread.id)
                if thread.status is ThreadStatus.CLOSED:
                    return thread
                now = self._clock()
                thread = replace(
                    thread, status=ThreadStatus.CLOSED, updated_at=now, ended_at=now
                )
                await self._store.save(thread)
            # Stopped before a message can reopen it (it waits on the thread's lock).
            await self._stop(thread)
        try:
            await self._ending.closed(thread)
        except Exception:
            log.exception(
                "what thread %s held wasn't handed back at its close", thread.id
            )
        said = (
            f'{by[:1].upper()}{by[1:]} closed thread {thread.id} "{thread.title}"{why}.'
        )
        event = ThreadEvent(
            thread.id, ThreadEventKind.CLOSED, thread.title, by, by_you=by_you
        )
        try:
            await self._conversations.add(
                NewEntry(thread.key, EntryKind.THREAD, said, now, thread=event)
            )
        except Exception:
            log.exception(
                "thread %s closed, but its coordinator's chat didn't log it", thread.id
            )
        self._changed()
        return thread

    async def _stop(self, thread: CoordinatorThread) -> None:
        try:
            await self._coordinators.stop_thread(thread.key, thread.id)
        except CoordinatorError as refused:
            log.warning("thread %s's agent didn't stop: %s", thread.id, refused)
        self._changed()

    # Places gone

    def prune_soon(self) -> None:
        """`prune` in the background, for a listener that can't wait (projects changed). Never fails the caller."""
        try:
            task = asyncio.get_running_loop().create_task(self.prune())
        except RuntimeError:
            return  # no loop: the API's start prunes
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    async def settled(self) -> None:
        """Until the prunes under way are done: for tests."""
        while running := [task for task in self._pending if not task.done()]:
            await asyncio.gather(*running, return_exceptions=True)

    async def stop(self) -> None:
        """At shutdown: the prunes under way are cancelled."""
        for task in list(self._pending):
            task.cancel()
        await asyncio.gather(*self._pending, return_exceptions=True)

    async def prune(self) -> None:
        """Each thread not closed loses the projects removed, or gone out of its coordinator's scope, its log saying
        which; one with none left, or whose coordinator is gone, closes."""
        names = await self._project_names()
        # A wrapped-up thread may open again: it keeps its projects up to date too.
        for thread in await self._store.unclosed():
            try:
                await self._prune(thread, names)
            except Exception:
                log.exception("looking at thread %s's projects failed", thread.id)

    async def unclosed_keys(self) -> set[CoordinatorKey]:
        """The coordinators with a thread that is not closed."""
        return {thread.key for thread in await self._store.unclosed()}

    async def person_gone(self, key: CoordinatorKey) -> int:
        """The coordinator's person has no role left, and its agents ended (`Coordinators.end`): each of its threads
        closes, so that its record says so. How many."""
        closed = 0
        for thread in await self._store.of(key):
            if thread.status is not ThreadStatus.CLOSED:
                await self._close(
                    thread,
                    WORK,
                    by_you=False,
                    why=": its person has no role here any more",
                )
                closed += 1
        return closed

    async def _prune(
        self, thread: CoordinatorThread, names: dict[int, ProjectName]
    ) -> None:
        try:
            place = await self._places.place(thread.key)
        except LookupError:
            await self._close(
                thread,
                WORK,
                by_you=False,
                why=": its coordinator's project or workspace was removed",
            )
            return
        scope = {p.id for p in place.projects}
        gone = [p for p in thread.projects if p not in scope]
        if not gone:
            return
        async with self._thread_locks[thread.id], self._lock:
            thread = await self.get(thread.id)
            kept = tuple(p for p in thread.projects if p in scope)
            thread = replace(thread, projects=kept, updated_at=self._clock())
            await self._store.save(thread)
        listed = ", ".join(
            str(self._names.get(p) or names.get(p) or f"project {p}") for p in gone
        )
        await self._conversations.action(
            thread.key,
            f"{listed} {'is' if len(gone) == 1 else 'are'} gone from this thread's scope: removed, or moved "
            "to another workspace.",
            thread=thread.id,
        )
        if not kept:
            await self._close(
                thread, WORK, by_you=False, why=": none of its projects is left"
            )
        else:
            self._changed()

    async def handed_over(self, task_id: int, after: str | None) -> None:
        """The board's owner change hook: the task is `after`'s now. Each open thread of another person's that followed
        it stops following it, with a line in its log; its projects stay. Its waits left that chain first (routing's
        `handed_over`): nothing it held stops this."""
        async with self._lock:
            left = []
            for thread in await self._store.opened():
                if task_id not in thread.tasks or thread.key.person == after:
                    continue
                thread = replace(
                    thread.with_tasks(tuple(t for t in thread.tasks if t != task_id)),
                    updated_at=self._clock(),
                )
                await self._store.save(thread)
                left.append(thread)
        for thread in left:
            try:
                await self._conversations.action(
                    thread.key,
                    f"Stopped following #{task_id}: it was handed over to another person.",
                    task_id,
                    thread.id,
                )
            except Exception:
                log.exception(
                    "could not log that thread %s stopped following #%s",
                    thread.id,
                    task_id,
                )
        if left:
            self._changed()

    # Helpers

    async def _task(self, task_id: int):
        task = await self._tasks.task(task_id)
        if task is None:
            raise InvalidRequest(f"No task #{task_id}.")
        return task

    async def _place(self, key: CoordinatorKey) -> Place:
        try:
            return await self._places.place(key)
        except LookupError:
            raise CoordinatorNotFound(
                f"There is no {key.kind.value} {key.id}."
            ) from None

    async def _label(self, key: CoordinatorKey) -> str:
        try:
            return (await self._places.place(key)).label
        except LookupError:
            return (
                ORGANISATION_LABEL
                if key.kind is Kind.ORGANISATION
                and key.id == self._places.organisation_id
                else str(key)
            )

    async def _project_names(self) -> dict[int, ProjectName]:
        """Every project's name, from the organisation's place: it covers every project of every workspace. Kept, to name a project
        once it is gone."""
        try:
            whole = await self._places.place(
                organisation_key(self._places.organisation_id, ANYONE)
            )
        except LookupError:
            return dict(self._names)
        names = {p.id: ProjectName(p.id, p.name, p.workspace) for p in whole.projects}
        self._names.update(names)
        return names

    async def _project_names_of(self, thread: CoordinatorThread) -> list[ProjectName]:
        names = await self._project_names()
        return [
            names.get(p, ProjectName(p, f"project {p}", "")) for p in thread.projects
        ]

    def _changed(self) -> None:
        for listener in self._listeners:
            try:
                listener()
            except Exception:
                log.exception("a threads listener failed")


def _joined(ids: tuple[int, ...], new: int) -> tuple[int, ...]:
    return ids if new in ids else (*ids, new)


def _within(place: Place, project_ids: tuple[int, ...]) -> None:
    """Every project in the coordinator's scope. Raises OutOfScope, naming its scope."""
    scope = {p.id: p for p in place.projects}
    outside = [p for p in project_ids if p not in scope]
    if outside:
        listed = ", ".join(_named(p) for p in place.projects) or "none"
        raise OutOfScope(
            f"Project {', '.join(str(p) for p in outside)} is outside the scope of {place.label}: {listed}."
        )


def _named(project: ScopeProject) -> str:
    return f"{project.workspace}/{project.name}" if project.workspace else project.name


def _no_other(task_ids: tuple[int, ...], opened: list[CoordinatorThread]) -> None:
    """None of the tasks is followed by one of `opened`. Raises ThreadRefused, naming the thread that has one."""
    for task_id in task_ids:
        other = next((t for t in opened if task_id in t.tasks), None)
        if other is not None:
            raise ThreadRefused(
                f'#{task_id} is followed by thread {other.id} "{other.title}": a task is followed by one open thread at '
                "most."
            )


def _coordinator_name(key: CoordinatorKey) -> str:
    if key.kind is Kind.ORGANISATION:
        return "the organisation coordinator"
    return f"the coordinator of {key.kind.value} {key.id}"

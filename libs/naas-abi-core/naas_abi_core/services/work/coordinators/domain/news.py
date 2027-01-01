"""News of the tasks a thread follows: a thread works its tasks to the end, so it hears what happens
to each.

An open thread wakes, with a line in its log about the task, when a task it follows moves column, lands, fails to land
(why, cut short as a wait's wake is) or is held (why). What it last heard of each task is kept (`TaskMarks`): its column,
its latest landing (status and start) and whether it was held. Each check compares the tasks as they are with it, so one
change wakes the thread once, and a restart neither repeats a wake nor loses one: the mark is saved once the wake went in.
Changes that happen together (a move to Done and its landing) go in one wake.

A task the thread starts following (opening, `follow`, reopening) is marked as it is then, with no wake. Its mark goes when
the thread stops following it, or is no longer open. While the thread's agent can't start (its coordinator off or
gone), its news waits, kept unmarked, and goes in at the first check once it can.
One refused after that check goes in its log alone, so it isn't tried again on every change of the board.

A failed landing or a hold usually opens a wait too. When that wait is the thread's (`taken`: the waits read again first, so
routing has decided), its wake says what happened, and the news leaves the line out: one wake per event. A move or a
landing told in the same check still goes in.

`changed` is what the board, the landings and the threads call on each of their changes: the check runs in the background,
once for a burst."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from naas_abi_core.services.work.coordinators.domain.conversations import Conversations
from naas_abi_core.services.work.coordinators.domain.coordinators import Coordinators
from naas_abi_core.services.work.coordinators.domain.models import (
    MAX_REASON,
    CoordinatorError,
    CoordinatorThread,
    EntryKind,
    NewEntry,
    TaskMark,
    TaskView,
)
from naas_abi_core.services.work.coordinators.domain.routing import SAID, cut_short
from naas_abi_core.services.work.coordinators.ports import (
    CoordinatorThreads,
    TaskAgents,
    TaskMarks,
)

log = logging.getLogger(__name__)

LANDED = "landed"
NOTHING_LANDED = "It finished with nothing to land: its project named no repository, and its work is only in its sandbox and files."
FAILED = ("failed", "conflict")
# What each kind of change is, and the kinds of wait that tell it too: a held task in a final column waits as its landing.
MOVED, LANDS, LANDING_FAILED, HELD = "moved", "landed", "landing", "held"
WAITS_FOR = {
    LANDING_FAILED: frozenset({"landing"}),
    HELD: frozenset({"held", "landing"}),
}
Taken = Callable[[int, int, frozenset[str]], Awaitable[bool]]
# Whether a person has a role where a project is. Raises on a read error.
Sees = Callable[[str, int], Awaitable[bool]]


def mark_of(thread_id: int, task: TaskView) -> TaskMark:
    """What a thread hears of the task now."""
    return TaskMark(
        thread_id,
        task.id,
        task.stage,
        task.landing,
        task.landing_at,
        task.held is not None,
        task.project_id,
    )


def news(before: TaskMark, task: TaskView) -> list[tuple[str, str]]:
    """What changed for the task since `before`, each as its kind and its line: its move, its landing (landed, or failed
    with why), its hold (with why). Empty when nothing a thread hears of changed."""
    whole = f"`coordinator_show(task={task.id})` has it whole"
    changes = []
    if task.stage != before.stage:
        changes.append(
            (
                MOVED,
                f"It moved from {task.label(before.stage)} to {task.label(task.stage)}.",
            )
        )
    if (task.landing, task.landing_at) != (before.landing, before.landing_at):
        if task.landing == LANDED:
            changes.append(
                (LANDS, "It landed." if task.nothing is None else NOTHING_LANDED)
            )
        elif task.landing in FAILED:
            why = task.landing_error or (
                "its rebase hit a conflict."
                if task.landing == "conflict"
                else "no reason given."
            )
            changes.append(
                (LANDING_FAILED, f"Its landing failed: {cut_short(why, SAID, whole)}")
            )
    if task.held is not None and not before.held:
        changes.append((HELD, f"It is held: {cut_short(task.held, SAID, whole)}"))
    return changes


def told(task: TaskView, lines: list[str]) -> str:
    """The wake: the task, then each change, within MAX_REASON."""
    head = f'#{task.id} "{task.title}", which this thread follows:'
    text = head + "\n" + "\n".join(f"- {line}" for line in lines)
    return text if len(text) <= MAX_REASON else text[: MAX_REASON - 1].rstrip() + "…"


class ThreadNews:
    def __init__(
        self,
        threads: CoordinatorThreads,
        marks: TaskMarks,
        tasks: TaskAgents,
        coordinators: Coordinators,
        conversations: Conversations,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        taken: Taken | None = None,
        sees: Sees | None = None,
    ) -> None:
        """`taken(thread, task, kinds)`: whether the thread holds a wait of one of `kinds` on the task once the waits are
        read again (routing's `holds`); without it, every change is told. `sees(person, project)`: whether the person
        still has a role where the task is: they hear nothing of it while they have none (None: no IAM, they do)."""
        self._taken = taken
        self._sees = sees
        self._clock = clock
        self._threads = threads
        self._marks = marks
        self._tasks = tasks
        self._coordinators = coordinators
        self._conversations = conversations
        self._stale = False
        self._checking: asyncio.Task | None = None
        self._lock = asyncio.Lock()
        # No mark is kept, as last read: with no task followed either, a check reads nothing more (it runs on every change
        # of the board).
        self._none_kept = False

    def changed(self) -> None:
        """A task, a landing or a thread changed: the followed tasks are checked again, once for a burst. Never fails the
        caller."""
        self._stale = True
        if self._checking is not None and not self._checking.done():
            return
        try:
            self._checking = asyncio.get_running_loop().create_task(
                self._check_while_stale()
            )
        except RuntimeError:
            self._checking = None  # no loop: the API's start checks

    async def _check_while_stale(self) -> None:
        while self._stale:
            self._stale = False
            try:
                await self.check()
            except Exception:
                log.exception("could not check the tasks threads follow")

    async def settled(self) -> None:
        """Until the checks under way are done: for tests."""
        while self._checking is not None and not self._checking.done():
            await asyncio.gather(self._checking, return_exceptions=True)

    async def close(self) -> None:
        if self._checking is not None:
            self._checking.cancel()
            await asyncio.gather(self._checking, return_exceptions=True)

    async def check(self) -> None:
        """Each open thread hears what changed for each task it follows, once."""
        async with self._lock:
            opened = await self._threads.opened()
            followed = {
                (thread.id, task_id): thread
                for thread in opened
                for task_id in thread.tasks
            }
            if not followed and self._none_kept:
                return
            kept = {(m.thread_id, m.task_id): m for m in await self._marks.all()}
            if gone := [key for key in kept if key not in followed]:
                await self._marks.remove(gone)
            self._none_kept = not followed
            views: dict[int, TaskView | None] = {}
            wakes: dict[
                int, bool
            ] = {}  # whether each thread's agent can start now, read once a check
            for (thread_id, task_id), thread in followed.items():
                if task_id not in views:
                    views[task_id] = await self._tasks.task(task_id)
                task = views[task_id]
                if task is None:
                    continue  # deleted: the thread's agent finds it gone when it looks
                before = kept.get((thread_id, task_id))
                if before is None:
                    await self._marks.save(
                        mark_of(thread_id, task)
                    )  # followed now: as it is, no news
                    continue
                if changes := news(before, task):
                    if not await self._may_hear(thread, task):
                        continue  # unmarked, as when its agent can't start: it hears of it once they see it again
                    if thread_id not in wakes:
                        wakes[thread_id] = await self._can_wake(thread)
                    if not wakes[thread_id]:
                        continue  # its agent can't start now: the news waits, unmarked, and its waits aren't read for it
                    if lines := await self._untold(thread, task, changes):
                        await self._tell(thread, task, lines)
                if (now := mark_of(thread_id, task)) != before:
                    await self._marks.save(now)

    async def _untold(
        self, thread: CoordinatorThread, task: TaskView, changes: list[tuple[str, str]]
    ) -> list[str]:
        """The lines to tell: a failed landing or a hold whose wait the thread holds is left out, its wake saying it. When
        that can't be read, everything is told: twice is better than never."""
        lines = []
        for kind, line in changes:
            kinds = WAITS_FOR.get(kind)
            if kinds is not None and self._taken is not None:
                try:
                    if await self._taken(thread.id, task.id, kinds):
                        continue
                except Exception:
                    log.exception(
                        "could not read whether thread %s holds #%s's wait",
                        thread.id,
                        task.id,
                    )
            lines.append(line)
        return lines

    async def _may_hear(self, thread: CoordinatorThread, task: TaskView) -> bool:
        """Whether the thread's person may still read the task. A read that fails tells nothing now, and the next check
        asks again."""
        if self._sees is None:
            return True
        try:
            return await self._sees(thread.key.person, task.project_id)
        except Exception:
            log.exception(
                "could not read whether the person of thread %s sees #%s",
                thread.id,
                task.id,
            )
            return False

    async def _can_wake(self, thread: CoordinatorThread) -> bool:
        """Whether the thread's agent can start now (its coordinator on):
        checked before anything is read for its news, so a thread that can't wake costs no read of the waits."""
        try:
            await self._coordinators.check_thread_start(thread.key)
        except CoordinatorError:
            return False
        return True

    async def _tell(
        self, thread: CoordinatorThread, task: TaskView, lines: list[str]
    ) -> None:
        """Wakes the thread with the news, in its log, once `_can_wake` said it can: a wake refused after that check goes
        in its log alone."""
        text = told(task, lines)
        try:
            await self._conversations.wake_thread(thread.key, thread.id, text, task.id)
        except CoordinatorError as refused:
            log.info(
                "thread %s wasn't woken with #%s's news: %s",
                thread.id,
                task.id,
                refused,
            )
            entry = NewEntry(
                thread.key,
                EntryKind.WOKE,
                text,
                self._clock(),
                task_id=task.id,
                thread_id=thread.id,
            )
            await self._conversations.add(entry)

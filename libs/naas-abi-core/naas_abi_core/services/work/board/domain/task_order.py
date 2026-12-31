"""Tasks that come after other tasks, across projects: the links, and the conductor that lifts them.

`TaskOrder` keeps each task's links (see comes_after.py for the rules), says what holds a task, and follows the board:

- When a task lands (`task_landed`), or reaches its final column with its landing off, or enters the column that lands
  with nothing to land, the links to it are marked landed. A waiting task whose last link held it is let go: a note says
  so ("#N landed: the build starts", "…: it lands now"), and `on_lift` listeners hear it, with what lifted. The runs
  domain starts its build, the family conductor releases its subtasks, the landing service lands it.
- A task deleted, or archived, without landing cuts the links to it, with a note on each waiting task, which is let go the
  same way when that was the last link holding it.
- Adding or removing a link, or changing its kind, lets a task go too when it no longer holds it.
- A link that would hold work already under way (a build running, a landing) is refused: a hold claims only what it
  really holds back.

Links you set write no note; links set on your behalf (a coordinator's) say who set them on the task. A
lift lets go of nothing on a task that moved on meanwhile: whoever starts or lands reads its holds again."""

import asyncio
import dataclasses
import logging
from collections.abc import Callable, Coroutine, Iterable, Sequence
from datetime import UTC, datetime
from typing import Any

from naas_abi_core.services.work.board.domain.board import TaskBoard
from naas_abi_core.services.work.board.domain.comes_after import (
    check_link,
    hold_of,
    is_done,
    lands_text,
    lift_note,
    link_note,
    off_text,
    pending,
    starts_text,
    unlink_note,
)
from naas_abi_core.services.work.board.domain.models import (
    WORK,
    AfterHold,
    AfterKind,
    AfterState,
    InvalidTask,
    LinkView,
    Task,
    TaskError,
    TaskLink,
    Workflow,
)
from naas_abi_core.services.work.board.ports import (
    ColumnSessions,
    LandingStatus,
    ProjectLabels,
    TaskLinks,
)

log = logging.getLogger(__name__)

YOU = "you"
NOTHING = AfterState()


@dataclasses.dataclass(frozen=True)
class LinkWaits:
    """What a task's links hold back, wherever it is, for the runs domain: its build (`starts`, the mark's text, while a
    starts-after link hasn't landed) and its landing (`lands`, while any link hasn't, its landing on and not landed yet).
    `links` are the tasks it comes after, `before` those that come after it."""

    starts: str | None = None
    lands: str | None = None
    links: tuple[LinkView, ...] = ()
    before: tuple[LinkView, ...] = ()


class TaskOrder:
    def __init__(
        self,
        board: TaskBoard,
        links: TaskLinks,
        work: LandingStatus,
        labels: ProjectLabels,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        follow: bool = True,
        sessions: ColumnSessions | None = None,
    ) -> None:
        """`work` says whether a task's work landed, `labels` name projects. `follow` hears the board's moves, deletions,
        archives and landing switches; landings come from `task_landed`. `sessions` say which agents are live in a task's
        column, so a link never claims to hold a build already running (without them, only landings are checked)."""
        self._board = board
        self._links = links
        self._work = work
        self._labels = labels
        self._clock = clock
        self._sessions = sessions
        self._lock = asyncio.Lock()
        self._pending: set[asyncio.Task] = set()
        self._lift_listeners: list[Callable[[Task, AfterKind, TaskLink], None]] = []
        self._listeners: list[Callable[[], None]] = []
        if follow:
            board.on_move(self.task_moved)
            board.on_delete(self.task_deleted)
            board.on_archive(self.task_archived)
            board.on_landing_choice(self.landing_chosen)

    def on_lift(self, listener: Callable[[Task, AfterKind, TaskLink], None]) -> None:
        """Hears each task its links no longer hold where it is: its build may start (`starts`), or it may land (`lands`).
        The task as it is now, and the link whose change let it go (landed, cut, removed, or of another kind now), with
        when it was made (`TaskLink.created_at`)."""
        self._lift_listeners.append(listener)

    def on_change(self, listener: Callable[[], None]) -> None:
        """Hears each change of links: added, removed, changed, marked landed or cut."""
        self._listeners.append(listener)

    # Reads

    async def links(self, task_id: int) -> list[LinkView]:
        """The tasks `task_id` comes after, by number. Raises TaskNotFound."""
        return list((await self.state(await self._board.task(task_id))).links)

    async def state(self, task: Task) -> AfterState:
        """`states` for one task, reading only its own links."""
        return (await self._states([task], await self._links.touching(task.id)))[0][
            task.id
        ]

    async def states(self, tasks: Sequence[Task]) -> dict[int, AfterState]:
        """Each task's links both ways and what holds it, by id, with the links, the tasks they join and the projects read
        once: what the board stream carries."""
        return (
            await self._states(
                tasks, await self._links_of({task.project_id for task in tasks})
            )
        )[0]

    async def _links_of(self, project_ids: Iterable[int]) -> list[TaskLink]:
        """The links of the projects' tasks either way, each once: their own, and those of any task to them."""
        read = await asyncio.gather(
            *(
                links_of(project_id)
                for project_id in sorted(set(project_ids))
                for links_of in (self._links.of_project, self._links.to_project)
            )
        )
        found = {
            (link.task_id, link.other_id): link for links in read for link in links
        }
        return [found[key] for key in sorted(found)]

    async def _graph(self, task_id: int, other_id: int) -> list[TaskLink]:
        """What `check_link` needs to link `task_id` after `other_id`: the task's own links, and every link the other
        task reaches by the tasks it comes after, read task by task."""
        links = await self._links.of_task(task_id)
        seen, queue = {task_id}, [other_id]
        while queue:
            current = queue.pop()
            if current in seen:
                continue
            seen.add(current)
            own = await self._links.of_task(current)
            links += own
            queue += [link.other_id for link in own]
        return links

    async def _states(
        self, tasks: Sequence[Task], links: Sequence[TaskLink]
    ) -> tuple[dict[int, AfterState], dict[int, bool]]:
        """`states`, from `links` (any that touch the tasks among them), and whether each task with links of its own counts
        as landed. Only the tasks at the other end of those links are read, in one read."""
        wanted = {task.id for task in tasks}
        touching = [
            link for link in links if link.task_id in wanted or link.other_id in wanted
        ]
        if not touching:
            return dict.fromkeys(wanted, NOTHING), {}
        known = {task.id: task for task in tasks}
        known |= await self._board.find(
            {x for link in touching for x in (link.task_id, link.other_id)} - set(known)
        )
        names = await self._labels.labels()

        def view(task_id: int, link: TaskLink) -> LinkView:
            other = known.get(task_id)
            title, project = (
                (other.title, names.get(other.project_id)) if other else (None, None)
            )
            return LinkView(
                task_id,
                link.kind,
                link.landed,
                title,
                project,
                other.project_id if other else None,
            )

        own: dict[int, list[TaskLink]] = {}
        before: dict[int, list[TaskLink]] = {}
        for link in touching:
            own.setdefault(link.task_id, []).append(link)
            before.setdefault(link.other_id, []).append(link)
        holding = [task for task in tasks if own.get(task.id)]
        workflows = await self._board.workflows_of(holding)
        done = await self._done_of(holding, workflows)
        states = {}
        for task in tasks:
            mine = own.get(task.id, [])
            labels = {
                link.other_id: _label(known.get(link.other_id), names) for link in mine
            }
            states[task.id] = AfterState(
                tuple(view(link.other_id, link) for link in mine),
                tuple(view(link.task_id, link) for link in before.get(task.id, [])),
                hold_of(
                    task, workflows[task.id], mine, labels, done.get(task.id, False)
                )
                if mine
                else None,
                off_text(task, mine),
            )
        return states, done

    async def after_holds(self, tasks: Sequence[Task]) -> dict[int, str | None]:
        """What each task's links hold back where it is, by id: "starts", "lands", or None (what the waits read)."""
        return {
            task_id: state.hold.kind.value if state.hold else None
            for task_id, state in (await self.states(tasks)).items()
        }

    async def hold(self, task_id: int) -> AfterHold | None:
        """What holds the task where it is now; None for nothing (see `hold_of`). Raises TaskNotFound."""
        await self._board.task(task_id)
        return await self._hold_now(task_id)

    async def holds_start(self, task_id: int) -> bool:
        """Whether a starts-after link of the task hasn't landed: its build, and its subtasks, wait wherever it is."""
        return bool(pending(await self._links.of_task(task_id), AfterKind.STARTS))

    async def starts_waiting(self, task_ids: Iterable[int]) -> set[int]:
        """`holds_start` for many tasks in one read of the links: those among `task_ids` with a starts-after link that
        hasn't landed, wherever they sit (a quiet project's coordinator leaves them out of what it suggests)."""
        wanted = set(task_ids)
        if not wanted:
            return set()
        mine: dict[int, list[TaskLink]] = {}
        projects = {
            task.project_id for task in (await self._board.find(wanted)).values()
        }
        for link in [
            link
            for project_id in projects
            for link in await self._links.of_project(project_id)
        ]:
            if link.task_id in wanted:
                mine.setdefault(link.task_id, []).append(link)
        return {
            task_id
            for task_id, links in mine.items()
            if pending(links, AfterKind.STARTS)
        }

    async def waits(self, task: Task | int) -> LinkWaits:
        """What the task's links hold back, wherever it is (see `LinkWaits`): one read of its links for a task without
        any, which is most. Takes the task, or its number. Raises TaskNotFound."""
        task = task if isinstance(task, Task) else await self._board.task(task)
        touching = await self._links.touching(task.id)
        if not touching:
            return LinkWaits()
        states, done = await self._states([task], touching)
        state = states[task.id]
        mine = [link for link in touching if link.task_id == task.id]
        # By number alone: these go out in refusals and briefs, whoever reads them.
        labels: dict[int, str | None] = {}
        starts = pending(mine, AfterKind.STARTS)
        lands = pending(mine) if task.lands and not done.get(task.id, False) else ()
        return LinkWaits(
            starts_text(starts, labels) if starts else None,
            lands_text(lands, labels) if lands else None,
            state.links,
            state.before,
        )

    # Writes

    async def add(
        self,
        task_id: int,
        other_id: int,
        kind: AfterKind = AfterKind.STARTS,
        by: str = YOU,
    ) -> list[LinkView]:
        """`link`, then the tasks `task_id` comes after. Raises as `link` does."""
        await self.link(task_id, other_id, kind, by)
        return await self.links(task_id)

    async def link(
        self,
        task_id: int,
        other_id: int,
        kind: AfterKind = AfterKind.STARTS,
        by: str = YOU,
    ) -> bool:
        """Links `task_id` to come after `other_id`, of `kind`; again with another kind, it changes the link's kind,
        keeping when and by whom it was first linked. `by`: "you", or who links it on your behalf ("The organisation coordinator"),
        named in a note on the task. Whether anything changed: the same link of the same kind writes nothing. Raises
        InvalidTask with why it can't (see `check_link`, and `_check_running`: a link never holds work already under way),
        TaskNotFound."""
        async with self._lock:
            task, other = (
                await self._board.task(task_id),
                await self._board.task(other_id),
            )
            check_link(task, other, await self._graph(task.id, other.id))
            existing = next(
                (
                    link
                    for link in await self._links.of_task(task.id)
                    if link.other_id == other.id
                ),
                None,
            )
            if existing is not None and existing.kind is kind:
                return False
            before = await self.hold(task.id)
            now = self._clock()
            landed = (
                existing.landed_at
                if existing is not None
                else (now if await self._done(other) else None)
            )
            link = (
                dataclasses.replace(existing, kind=kind)
                if existing is not None
                else TaskLink(task.id, other.id, kind, now, by, landed)
            )
            await self._check_running(task, before, link)
            await self._links.put(link, task.project_id, other.project_id)
            if by != YOU:
                await self._note(task.id, link_note(by, task.id, other.id, kind))
            await self._let_go(task.id, before, link)
        self._changed()
        return True

    async def remove(self, task_id: int, other_id: int, by: str = YOU) -> bool:
        """Removes the link that has `task_id` come after `other_id`, if there is one: whether there was, read under its
        lock, so two removals at once can't both say they removed it. `by` as for `add`."""
        async with self._lock:
            task = await self._board.task(task_id)
            before = await self.hold(task.id)
            removed = await self._links.remove(task.id, other_id)
            if removed is not None:
                if by != YOU:
                    await self._note(task.id, unlink_note(by, task.id, other_id))
                await self._let_go(task.id, before, removed)
        if removed is not None:
            self._changed()
        return removed is not None

    # What it follows

    def task_landed(self, task_id: int) -> None:
        self._spawn(self._check(task_id))

    def task_moved(self, task: Task, before: Task) -> None:
        self._spawn(self._check(task.id))

    def landing_chosen(self, task: Task) -> None:
        self._spawn(self._check(task.id))

    def task_deleted(self, task: Task) -> None:
        self._spawn(self._cut(task, "deleted"))

    def task_archived(self, task: Task) -> None:
        self._spawn(self._archived(task))

    async def waiting_projects(self) -> set[int]:
        """The board's projects whose tasks have links that haven't all landed: what `adopt` may start or land on."""
        return {
            project_id
            for project_id in await self._board.project_ids()
            if any(not link.landed for link in await self._links.of_project(project_id))
        }

    async def adopt(self) -> None:
        """After a restart: the tasks that landed meanwhile let go of the board's tasks waiting on them."""
        links = [
            link
            for project_id in await self._board.project_ids()
            for link in await self._links.of_project(project_id)
        ]
        for other_id in sorted({link.other_id for link in links if not link.landed}):
            await self._check(other_id)

    async def settled(self) -> None:
        """Waits for work in flight (tests, shutdown)."""
        while pending_work := [task for task in self._pending if not task.done()]:
            await asyncio.gather(*pending_work, return_exceptions=True)

    # What it does

    async def _check(self, other_id: int) -> None:
        """Marks the links to `other_id` landed once it counts as landed, letting go of the tasks it held."""
        async with self._lock:
            waiting = [
                link for link in await self._links.to_task(other_id) if not link.landed
            ]
            if not waiting:
                return
            other = await self._task(other_id)
            if other is None or not await self._done(other):
                return
            workflow = await self._board.workflow_of(other)
            # With its landing off, or on a workflow that never lands, it counts once in its final column.
            why = (
                "done"
                if not other.lands
                else "final"
                if workflow.landing is None
                else "landed"
            )
            for link in await self._links.mark_landed(other_id, self._clock()):
                await self._lifted(link, why)
        self._changed()

    async def _archived(self, task: Task) -> None:
        if await self._done(task):
            await self._check(task.id)
        else:
            await self._cut(task, "archived")

    async def _cut(self, gone: Task, why: str) -> None:
        """`gone` left the board without landing (or was deleted): the links to it go, with a note on each task it held
        back; a deleted task's own links go too."""
        async with self._lock:
            waiting = await self._links.to_task(gone.id)
            own = await self._links.of_task(gone.id) if why == "deleted" else []
            if own:
                await self._links.delete_task(
                    gone.id
                )  # the tasks it came after no longer list it
            if not waiting and not own:
                return
            for link in await self._links.cut(gone.id) if waiting else []:
                if not link.landed:
                    await self._lifted(link, why)
        self._changed()

    async def _lifted(self, link: TaskLink, why: str) -> None:
        """`link` landed or was cut: a note says so when it held its task, and the task is let go when nothing holds it
        there any more. What it held is read now, where the task is, as if the link were still waiting: a task that moved
        into its build or landing column while the other landed is let go all the same."""
        task_id, other_id = link.task_id, link.other_id
        before = await self._hold_now(
            task_id, dataclasses.replace(link, landed_at=None)
        )
        if before is None or other_id not in before.ids:
            if why in ("deleted", "archived"):
                await self._note(task_id, lift_note(other_id, why, None))
            return
        after = await self._hold_now(task_id)
        lifted = before.kind if after is None or after.kind is not before.kind else None
        await self._note(task_id, lift_note(other_id, why, lifted))
        if lifted is not None:
            await self._tell(task_id, lifted, link)

    async def _let_go(
        self, task_id: int, before: AfterHold | None, link: TaskLink
    ) -> None:
        """After `link` of `task_id` was added, removed or changed: let go of what no longer holds it."""
        after = await self.hold(task_id)
        if before is not None and (after is None or after.kind is not before.kind):
            await self._tell(task_id, before.kind, link)

    async def _check_running(
        self, task: Task, before: AfterHold | None, link: TaskLink
    ) -> None:
        """Refuses `link` when it would hold, where the task is, work already under way: a build running in its build
        column (its own agents', or its subtasks'), or its landing. A hold claims only what it really holds back."""
        after = await self._hold_now(task.id, link)
        if after is None or (before is not None and before.kind is after.kind):
            return
        if after.kind is AfterKind.STARTS:
            if await self._building(task):
                raise InvalidTask(
                    f"#{task.id}'s build is running: stop it first, or link it to land after."
                )
        elif await self._landing_now(task):
            raise InvalidTask(
                f"#{task.id} is landing: stop its landing first, or link it once the landing has ended."
            )

    async def _building(self, task: Task) -> bool:
        """Whether an agent the work service started works on the task or one of its subtasks, live in the column each is in."""
        if self._sessions is None:
            return False
        family = [task, *await self._board.subtasks(task.id)]
        return any(
            any(agents.values())
            for agents in (await self._sessions.started_of(family)).values()
        )

    async def _landing_now(self, task: Task) -> bool:
        """Whether the task's landing is under way: a landing in progress, or an agent live in the column that lands."""
        workflow = await self._board.workflow_of(task)
        work = (await self._work.of([task], {task.id: workflow.landing})).get(task.id)
        if work is not None and work.landing == "landing":
            return True
        return self._sessions is not None and any(
            (await self._sessions.started(task)).values()
        )

    async def _tell(self, task_id: int, lifted: AfterKind, link: TaskLink) -> None:
        task = await self._task(task_id)
        if task is None:
            return
        for listener in self._lift_listeners:
            listener(task, lifted, link)

    async def _hold_now(
        self, task_id: int, waiting: TaskLink | None = None
    ) -> AfterHold | None:
        """What holds the task now (None for a task gone), its links as stored, or with `waiting` in place of the link to
        the same task: what it held while that one hadn't landed, or before it was cut."""
        task = await self._task(task_id)
        if task is None:
            return None
        mine = [
            link
            for link in await self._links.of_task(task_id)
            if waiting is None or link.other_id != waiting.other_id
        ]
        if waiting is not None:
            mine = sorted([*mine, waiting], key=lambda link: link.other_id)
        if not mine:
            return None
        workflow = await self._board.workflow_of(task)
        names = await self._labels.labels()
        others = await self._board.find({link.other_id for link in mine})
        labels = {
            link.other_id: _label(others.get(link.other_id), names) for link in mine
        }
        done = (await self._done_of([task], {task.id: workflow}))[task.id]
        return hold_of(task, workflow, mine, labels, done)

    async def _done(self, task: Task) -> bool:
        workflow = await self._board.workflow_of(task)
        return (await self._done_of([task], {task.id: workflow})).get(task.id, False)

    async def _done_of(
        self, tasks: Iterable[Task], workflows: dict[int, Workflow]
    ) -> dict[int, bool]:
        """Whether each task counts as landed (see `is_done`), with where tasks' work stands read once, for those in the
        column that lands only."""
        tasks = list(tasks)
        landing = [
            task
            for task in tasks
            if not task.landed and workflows[task.id].landing == task.stage
        ]
        work = (
            await self._work.of(
                landing, {task.id: workflows[task.id].landing for task in landing}
            )
            if landing
            else {}
        )
        return {
            task.id: is_done(
                task, workflows[task.id], task.id in work and work[task.id].landed
            )
            for task in tasks
        }

    async def _task(self, task_id: int) -> Task | None:
        try:
            return await self._board.task(task_id)
        except TaskError:
            return None

    async def _note(self, task_id: int, body: str) -> None:
        try:
            await self._board.add_note(task_id, body, author=WORK)
        except TaskError as gone:
            log.info("no note on #%s: %s", task_id, gone)

    def _changed(self) -> None:
        for listener in self._listeners:
            listener()

    def _spawn(self, work: Coroutine[Any, Any, None]) -> None:
        task = asyncio.create_task(self._quietly(work))
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    async def _quietly(self, work: Coroutine[Any, Any, None]) -> None:
        try:
            await work
        except TaskError as gone:
            log.info("links: %s", gone)
        except Exception:
            log.exception("links: could not follow a task's links")


def _label(task: Task | None, names: dict[int, str]) -> str | None:
    return names.get(task.project_id) if task is not None else None

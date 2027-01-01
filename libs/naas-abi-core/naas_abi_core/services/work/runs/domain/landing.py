"""Lands a task's branch once it enters the column that lands, keeps its work when its landing is off, and throws that
work away when you say so."""

import asyncio
import dataclasses
import logging
from collections.abc import Callable, Coroutine, Iterable
from contextlib import AbstractContextManager, nullcontext
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from naas_abi_core.services.work.runs.domain.builds import (
    build_to_land,
    builders,
    cloned,
    cut,
    has_no_clone,
    landed_for_good,
    lands_on_new_branch,
    no_clone,
    parent_family_branch,
    whole_cut_from,
)
from naas_abi_core.services.work.runs.domain.models import (
    NO_REPOSITORY,
    By,
    DiscardSpec,
    Ending,
    GitRefused,
    HeadNotReviewed,
    LandingChanged,
    LandingFailed,
    LandingStatus,
    LandSpec,
    MovedIn,
    NotPushed,
    Origin,
    ProjectInfo,
    PullOutcome,
    Role,
    Run,
    RunRefused,
    RunStatus,
    SandboxUnreachable,
    SecretFound,
    TaskChanged,
    TaskInfo,
    TaskLanding,
    Workflow,
    is_real_run,
)
from naas_abi_core.services.work.runs.domain.moves import lower_first
from naas_abi_core.services.work.runs.domain.providers import AgentPreset
from naas_abi_core.services.work.runs.ports import (
    Acting,
    Clearance,
    LandingRepository,
    Lands,
    ProjectSource,
    RunRepository,
    TaskSource,
)

if TYPE_CHECKING:
    from naas_abi_core.services.work.runs.domain.pull_landing import PullLanding

log = logging.getLogger(__name__)
# `_started`'s person by default: the caller's (`Acting.who`).
_CALLER = object()
# Seconds between two questions whether a merge that is held may take place.
HELD_EVERY = 30.0

# How long the head of a task's branch may take to be read before its landing is approved without it.
HEAD_SECONDS = 20.0

# Nothing can land, or be discarded, while one of these goes on, or after it.
BUSY = {
    LandingStatus.LANDING: "It is landing already.",
    LandingStatus.DISCARDING: "Its work is being discarded already.",
}


class LandingService:
    """Lands a task's branch once it enters the column of its workflow that lands (Done, on Standard), and again when
    you retry. Only a build on a branch of its own lands.

    Landing (`Lands`: on `source_control`, forge only) lands the branch the agent pushed from its sandbox onto the base
    it was cut from: through a pull request merged at once, pinned to its head, then the branch is deleted. A conflict
    sends the task back to its builder's column (In progress) with a note, to rebase the branch in its sandbox. Any other
    failure keeps the task where it lands with the reason, and says whether it was refused in a way its landing agent
    can clear (a branch it did not push): those are counted on the task.

    What would land is scanned for the values of the secrets given to the project's agents (`SecretScan`, by the
    secret service: no value enters the work service): a value found sends the task back to its builder as a conflict
    does, with a note naming the secret and the file, never the value.

    A parent with a family branch lands it, with every subtask on it, like any task's branch: from its checkout, which
    is opened on the branch first when no agent did. The first subtask that lands makes that branch on the forge.

    A task of a project that names no repository has nothing to land, when no build of it (for a parent, none of its
    subtasks' either) cloned one: it finishes, landed, with why on its landing (`TaskLanding.nothing`) and a note, once
    its agents stopped. Its sandbox and its files hold the only copy of the work. When a build cloned a repository that
    the project no longer names, the work may be on a branch there: the landing fails, with the reason.

    A task that lands on a new branch it made has it pushed with an upstream instead, for a pull request: its landing
    keeps where it went and the link the remote printed, or why it stays in the project's checkout. Discarding its work
    deletes that branch too, when it holds none, else says why it stays.

    A task on a project with pull requests lands through the pull request opened at QA (`PullLanding`): the forge merges
    it, pinned to the head that was read, then its branch goes. While checks run the landing waits, recorded on it
    ("Waiting for checks on PR #N"), and leaving the column ends the wait; a restart resumes it. Right before each merge
    it is asked whether its person may still land and whether all agents are stopped (`Clearance`): a landing that may
    not fails with the reason, and one that is held, or whose answer can't be read, waits and asks again. A new-branch task lands
    on its new branch (made on the forge when it isn't there), its pull request left open for others.

    A task whose landing is off enters that column without landing: its checkout and branch stay, for you to take what
    you need, then discard them. Turned back on, it lands when you say so, as a Retry does.

    Landing and discarding first wait for the task's agent sessions to stop. A task that leaves the column meanwhile
    ends them: nothing lands, nothing is deleted. Once git carries them out, they finish.

    A task's landing is one document of its project, saved by CAS on the version it was read at. Within one process, a
    task's landing is decided one step at a time (its lock); a save another process made meanwhile is refused and
    logged, and nothing is overwritten."""

    def __init__(
        self,
        tasks: TaskSource,
        projects: ProjectSource,
        lander: Lands,
        runs: RunRepository,
        landings: LandingRepository,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        stop_wait: float = 150.0,
        poll: float = 1.0,
        pull_landing: "PullLanding | None" = None,
        acting: Acting | None = None,
        clearance: Clearance | None = None,
        held_every: float = HELD_EVERY,
    ) -> None:
        """The task's agents leave its stages first: landing waits `stop_wait` seconds at most for the ones in its
        sandbox to stop. Without `pull_landing`, every task lands through `Lands.land`. `acting`: whom each landing
        acts for, kept on it, so that one waiting for checks goes on for that person after a restart; without it, it
        goes on as the adoption's caller. `clearance`: whether its person may still land, asked right before the merge
        of a landing with no pull request of its own (`PullLanding` asks for the others), and every `held_every`
        seconds while the answer holds it."""
        self._clearance = clearance
        self._held_every = held_every
        self._tasks = tasks
        self._projects = projects
        self._lander = lander
        self._runs = runs
        self._landings = landings
        self._clock = clock
        self._stop_wait = stop_wait
        self._poll = poll
        self._pull_landing = pull_landing
        self._acting = acting
        # The landings that sleep between two reads of their pull request's checks (`_Wait`), and whether the service
        # stops: a landing that comes to its wait after that stops there.
        self._waiting: set[asyncio.Task[Any]] = set()
        self._stopping = False
        self._listeners: list[Callable[[], None]] = []
        self._start_listeners: list[Callable[[int], None]] = []
        self._failure_listeners: list[Callable[[TaskLanding], None]] = []
        self._settled_listeners: list[Callable[[int], None]] = []
        self._landed_listeners: list[Callable[[int], None]] = []
        self._pending: set[asyncio.Task[Any]] = set()
        self._locks: dict[int, asyncio.Lock] = {}
        # Moves whose callbacks have not finished: a move may have entered the column that lands, until its landing is
        # recorded or skipped; and any move of a task that lands has taken it out of that column.
        self._entering: dict[int, int] = {}
        self._leaving: dict[int, int] = {}
        self._at_work: set[int] = (
            set()
        )  # tasks whose work git lands or discards now, until it is saved

    def on_change(self, listener: Callable[[], None]) -> None:
        self._listeners.append(listener)

    def on_start(self, listener: Callable[[int], None]) -> None:
        """Hears each task about to land, before landing waits for its agent sessions to stop."""
        self._start_listeners.append(listener)

    def on_failure(self, listener: Callable[[TaskLanding], None]) -> None:
        """Hears each landing that failed, once it is saved: whether git refused it, and why."""
        self._failure_listeners.append(listener)

    def on_landed(self, listener: Callable[[int], None]) -> None:
        """Hears each task whose branch landed, once its landing is saved and the task knows."""
        self._landed_listeners.append(listener)

    def on_settled(self, listener: Callable[[int], None]) -> None:
        """Called with a task whose work landed or was discarded, once that is saved."""
        self._settled_listeners.append(listener)

    async def landing(self, task_id: int) -> TaskLanding | None:
        """The task's latest landing; None when it never had one."""
        return await self._landings.get(task_id)

    async def nothing_to_land(self, task_id: int) -> bool:
        """The work service never built the task on a branch of its own. A parent with a family branch always has the
        whole job to land."""
        return await self._build_of(task_id) is None

    def landing_starting(self, task_id: int) -> bool:
        """Whether a landing of the task may be on its way but not recorded yet: from the moment it moves, or you
        retry, until its landing is saved as landing, or it turns out there is nothing to land."""
        lock = self._locks.get(task_id)
        return self._entering.get(task_id, 0) > 0 or (
            lock is not None and lock.locked()
        )

    async def stop_waiting(self) -> None:
        """At a stop: the landings that wait for the checks of their pull request stop waiting now, not when their
        checks end. Their records stay as saved (landing, `waiting`): the next adoption goes on with them. One that reads
        its checks now stops at its next wait, once its record is saved."""
        self._stopping = True
        waiting = [task for task in self._waiting if not task.done()]
        self._waiting.clear()
        for task in waiting:
            task.cancel()
        if waiting:
            await asyncio.gather(*waiting, return_exceptions=True)

    async def settled(self) -> None:
        """Waits for landings in flight (tests, shutdown)."""
        while pending := [task for task in self._pending if not task.done()]:
            await asyncio.gather(*pending, return_exceptions=True)

    def task_moved(self, task_id: int, stage: str, previous: str) -> None:
        """Entering the column of its workflow that lands lands the task; leaving it ends a landing or discard still
        waiting for its agents. Counted at once, before the task's workflow says which it is, so archiving can't slip
        in before the landing looks at the task, and a landing waiting meanwhile knows the task left."""
        if stage == previous:
            return
        self._entering[task_id] = self._entering.get(task_id, 0) + 1
        self._leaving[task_id] = self._leaving.get(task_id, 0) + 1
        self._spawn(self._moved(task_id, stage, previous))

    async def _moved(self, task_id: int, stage: str, previous: str) -> None:
        workflow = None
        try:
            try:
                workflow = (await self._tasks.task(task_id)).workflow
            except LookupError:
                pass  # deleted: forgetting its landing follows
            # Only a task in the column that lands lands, or has its work discarded: any move of one leaves it.
            await self._left_done(task_id, _here(workflow))
        except BaseException:
            _uncount(self._entering, task_id)
            raise
        finally:
            _uncount(self._leaving, task_id)
        if (
            workflow is not None
            and workflow.lands_in(stage)
            and not workflow.lands_in(previous)
        ):
            await self._land_on_entering(task_id)
        else:
            _uncount(self._entering, task_id)

    async def head_now(self, task_id: int) -> str | None:
        """The head of the branch the task's work is on, read now for the caller: what a move into the column that lands,
        or a person's Retry, approves ("" when the forge has no such branch). None when nothing was built on a branch,
        with no repository, and when it can't be read: a landing that needs it then fails for a Retry."""
        try:
            build = await self._build_of(task_id)
            if build is None:
                return None
            project = await self._projects.project(build.project_id)
            if project.forge is None or project.forge.repository is None:
                return None
            return await asyncio.wait_for(
                self._lander.head(project.forge.repository, _branch(build)),
                HEAD_SECONDS,
            )
        except Exception:
            log.warning(
                "work: the head of task %s's branch was not read for its landing",
                task_id,
                exc_info=True,
            )
            return None

    async def _head_moved_in(self, task_id: int) -> str | None:
        """The head kept with the task's move into the column it is in (`MovedIn.head`); None when it has none."""
        try:
            moved = await self._tasks.moved_in(task_id)
        except LookupError:
            return None
        return moved.head if moved is not None else None

    async def _head_kept(self, task_id: int) -> str | None:
        """The head a person or the workflow approved last, which an agent's retry lands: the one of the task's latest
        landing, or of its move into the column that lands when that came later or the landing has none."""
        try:
            moved = await self._tasks.moved_in(task_id)
        except LookupError:
            moved = None
        landing = await self._landings.get(task_id)
        if (
            landing is not None
            and landing.approved is not None
            and (moved is None or landing.started_at >= moved.at)
        ):
            return landing.approved
        return moved.head if moved is not None else None

    def task_deleted(self, task_id: int) -> None:
        self._spawn(self._forget(task_id))

    def links_lifted(self, task_id: int, linked_at: datetime | None = None) -> None:
        """The last link that held the task's landing lifted: in the column that lands, it lands now, as on entering
        it. `linked_at`: when the link that lifted was made. Counted at once, as a move is."""
        self._entering[task_id] = self._entering.get(task_id, 0) + 1
        self._spawn(self._land_lifted(task_id, linked_at))

    async def _land_lifted(self, task_id: int, linked_at: datetime | None) -> None:
        """It lands for the person whose move put it into the column that lands (`TaskSource.moved_in`), never for the
        caller that lifted its last link (the work service's refresh, the person who landed the other task, or who
        changed a link). Only when that move is what the lift lets go on (`_lift_refusal`): a landing that ran since
        the move stays as it is, for a Retry; no person, a link made after the move, or a hold fails it for a Retry. It
        lands the head of its branch kept with that move, never what was pushed while it waited."""
        moved: MovedIn | None
        try:
            moved = await self._tasks.moved_in(task_id)
        except LookupError:
            moved = None
        person = moved.by if moved is not None else None
        approved = moved.head if moved is not None else None
        refusal: str | None = None
        try:
            async with self._lock(task_id):
                try:
                    task = await self._tasks.task(task_id)
                except LookupError:
                    return
                if task.archived or not task.workflow.lands_in(task.stage):
                    return  # it moved on meanwhile: entering the column again lands it
                if self._acting is not None:
                    stays, refusal = await self._lift_refusal(task, moved, linked_at)
                    if stays:
                        return
                if refusal is not None:
                    person = None  # it acts for no one: it only fails
                ready = await self._record_entering(
                    task_id, person=person, approved=approved
                )
        finally:
            _uncount(self._entering, task_id)
        if ready is None:
            return
        if refusal is not None:
            await self._end_if_still(ready[0], LandingStatus.FAILED, error=refusal)
            return
        acting: AbstractContextManager[object] = (
            self._acting.acting_for(person)
            if self._acting is not None and person is not None
            else nullcontext()
        )
        with acting:
            await self._land(*ready)

    async def _lift_refusal(
        self, task: TaskInfo, moved: MovedIn | None, linked_at: datetime | None
    ) -> tuple[bool, str | None]:
        """Whether a lift lands the task for the person who moved it in: (stays, refusal). `stays`: a landing started
        since that move (it ran, failed, or kept the work), so the lift changes nothing and only a Retry lands it. Else
        the reason it fails for a Retry, or None when it lands for that person."""
        if moved is not None:
            landing = await self._landings.get(task.id)
            if landing is not None and landing.started_at >= moved.at:
                return True, None
        if moved is None or moved.by is None:
            return False, NO_PERSON_LIFTED
        if linked_at is not None and linked_at > moved.at:
            return False, LINKED_AFTER_MOVE
        if task.held:
            return False, held_lifted(task.held)
        return False, None

    def landing_chosen(self, task_id: int, lands: bool) -> None:
        """You turned the task's landing off, or back on. Off in Done, a landing that failed becomes work kept for you;
        back on, nothing lands until you say so."""
        if not lands:
            self._spawn(self._keep_off(task_id))

    async def land(
        self,
        task_id: int,
        by: str | None = None,
        *,
        allow_held: bool = True,
        expect: str | None = None,
        unchanged_since: datetime | None = None,
        reopen: bool = False,
    ) -> TaskLanding:
        """Retry, or `task.land` from the agent session `by`: lands the task now, in the background. Raises RunRefused
        with the reason, LookupError for an unknown task. Your Retry lands a held task too; `allow_held=False` (a
        coordinator's `coordinator_retry_landing`) refuses one under the task's lock, since only you lift a hold. With
        `expect` (and `unchanged_since`), a landing you approved from a coordinator's request starts only while the
        task is still in that column (and last saved then), checked under the same lock: TaskChanged otherwise. With
        `reopen` (Reopen and retry), the task's pull request, closed on the forge without being merged, is reopened
        once the task may land, then it lands: a refused reopen raises RunRefused, and nothing lands.

        A person's Retry approves the head its branch has now. An agent's (`by`, or `allow_held=False`) lands the head
        that was approved before (`_head_kept`): a branch pushed to since fails again, for a person."""
        async with self._lock(task_id):
            task = await self._tasks.task(task_id)
            if not allow_held and task.held and not task.archived:
                raise RunRefused(
                    f"#{task.id} is held, a hold only the owner lifts: {task.held}"
                )
            if expect is not None and task.stage != expect:
                moved = f"{task.workflow.label(expect)} to {task.workflow.label(task.stage)}"
                raise TaskChanged(f"#{task_id} moved from {moved} meanwhile.")
            if unchanged_since is not None and task.updated_at != unchanged_since:
                raise TaskChanged(f"#{task_id} changed meanwhile.")
            if task.lands_after and not task.archived:
                raise RunRefused(
                    f"#{task.id} {lower_first(task.lands_after)}: it lands by itself then. Remove the link to land it "
                    "now."
                )
            build, project = await self._landable(task)
            if by is not None and await self._linked_by_hand(task_id, by):
                raise RunRefused(
                    "Only a landing agent the work service started can land the task: the work service doesn't stop "
                    "agent sessions you linked by hand, and landing waits for the agent sessions of the task. Ask for "
                    "a Retry instead."
                )
            if reopen:  # after every refusal: a reopened pull request is followed by its landing
                if self._pull_landing is None:
                    raise RunRefused(
                        f"#{task.id} has no pull request the work service opened: there is nothing to reopen."
                    )
                await self._pull_landing.reopen(task_id)
            agents = by is not None or not allow_held
            approved = await (
                self._head_kept(task_id) if agents else self.head_now(task_id)
            )
            landing = await self._started(task_id, build, approved=approved)
            if landing is None:
                raise RunRefused(SAVED_ELSEWHERE)
        self._spawn(self._land(landing, build, project))
        return landing

    async def discard(self, task_id: int) -> TaskLanding:
        """Throws the work of a task whose landing is off away, in the background: its checkout, uncommitted files
        included, and its branch. Raises RunRefused with the reason, LookupError for an unknown task."""
        async with self._lock(task_id):
            task = await self._tasks.task(task_id)
            if task.archived:
                raise RunRefused("This task is archived: unarchive it first.")
            if not task.workflow.lands_in(task.stage):
                raise RunRefused(
                    f"Move the task to {_here(task.workflow)} to discard its work."
                )
            if task.lands:
                raise RunRefused("Turn landing off to discard its work.")
            build = await self._build_of(task_id)
            if build is None:
                raise RunRefused(
                    "Nothing to discard: the work service never built this task on a branch of its own."
                )
            landing = await self._landings.get(task_id)
            if landing is not None and landing.status in BUSY:
                raise RunRefused(BUSY[landing.status])
            if await self._for_good(landing):
                raise RunRefused("It has landed already.")
            if discarded(landing, build):
                raise RunRefused("Its work is discarded already.")
            project = await self._projects.project(task.project_id)
            discarding = await self._save(
                TaskLanding(
                    task_id,
                    task.project_id,
                    LandingStatus.DISCARDING,
                    _branch(build),
                    self._clock(),
                    base=build.base,
                    version=landing.version if landing is not None else 0,
                )
            )
            if discarding is None:
                raise RunRefused(SAVED_ELSEWHERE)
        self._spawn(self._discard(discarding, build, project))
        return discarding

    async def rebase(self, task_ids: Iterable[int], old: str, new: str) -> None:
        """The tasks' work lands on `new` instead of `old` now: a landing of theirs onto `old` that didn't land, failed
        or kept for you, says `new`, so its landing agent and the Done box read it. One that landed stays as it went."""
        for task_id in task_ids:
            async with self._lock(task_id):
                landing = await self._landings.get(task_id)
                if (
                    landing is not None
                    and landing.base == old
                    and landing.status not in (*BUSY, LandingStatus.LANDED)
                ):
                    await self._save(dataclasses.replace(landing, base=new))

    async def adopt(self) -> None:
        """At start, project by project: a landing cut short by a stop never finished: it can be retried, as can a
        discard. A landing waiting for the checks of its pull request goes on. A task whose landing is saved as landed
        but the board never heard it learns it did. One that finished with nothing to land and left its column since is
        no longer finished (`_left_done`)."""
        for project_id in await self._tasks.project_ids():
            tasks = [
                *await self._tasks.tasks_in(project_id),
                *await self._tasks.archived_in(project_id),
            ]
            unaware = {task.id for task in tasks if not task.landed}
            left = {task.id for task in tasks if not task.workflow.lands_in(task.stage)}
            for landing in await self._landings.of_project(project_id):
                if landing.nothing is not None and landing.task_id in left:
                    await self._forget(landing.task_id)
                else:
                    await self._adopt(landing, unaware)

    async def _adopt(self, landing: TaskLanding, unaware: set[int]) -> None:
        if (
            landing.status is LandingStatus.LANDING
            and landing.waiting is not None
            and landing.pull_number is not None
            and self._pull_landing is not None
        ):
            # Waiting for checks on its pull request: it goes on, for the person it acts for.
            if self._acting is None:
                self._spawn(self._resume(landing))
            elif landing.acting_for is None:
                await self._end(
                    landing,
                    LandingStatus.FAILED,
                    error="The work service restarted while it waited for checks, and the landing names no person "
                    "to go on for: Retry.",
                )
            else:
                with self._acting.acting_for(landing.acting_for):
                    self._spawn(self._resume(landing))
        elif landing.status is LandingStatus.LANDING:
            await self._end(
                landing,
                LandingStatus.FAILED,
                error="The work service restarted while it was landing: Retry.",
            )
        elif landing.status is LandingStatus.DISCARDING:
            error = (
                "The work service restarted while it discarded its work: Discard again."
            )
            await self._end(landing, LandingStatus.NOT_LANDED, error=error)
        elif (
            landing.status is LandingStatus.LANDED
            and landing.nothing is None  # the board is never told of that one
            and landing.task_id in unaware
        ):
            await self._landed(landing.task_id)

    async def _resume(self, landing: TaskLanding) -> None:
        """A landing that waited for checks when the work service stopped goes on; it fails, for a Retry, when the task
        can't land any more."""
        restarted = "The work service restarted while it waited for checks: Retry."
        try:
            task = await self._tasks.task(landing.task_id)
            async with self._lock(landing.task_id):
                if not await self._still(landing):
                    return
                try:
                    build, project = await self._landable(task, again=True)
                except RunRefused as refusal:
                    await self._end(
                        landing, LandingStatus.FAILED, error=f"{restarted} {refusal}"
                    )
                    return
        except LookupError:
            return  # deleted meanwhile: forgetting its landing follows
        await self._land(landing, build, project)

    async def _forget(self, task_id: int) -> None:
        await self._landings.delete(task_id)
        for listener in self._listeners:
            listener()

    async def _land_on_entering(self, task_id: int) -> None:
        try:
            async with self._lock(task_id):
                ready = await self._record_entering(
                    task_id, approved=await self._head_moved_in(task_id)
                )
        finally:
            _uncount(self._entering, task_id)
        if ready is not None:
            await self._land(*ready)

    async def _record_entering(
        self,
        task_id: int,
        *,
        approved: str | None,
        person: str | None | object = _CALLER,
    ) -> tuple[TaskLanding, Run, ProjectInfo] | None:
        """The landing of a task that entered the column that lands, saved as landing; None when nothing lands (it
        failed, with the reason, when there was something to land). With its landing off, its work stays for you.
        `approved`: the head of its branch kept with its move there."""
        try:
            task = await self._tasks.task(task_id)
            if not task.lands and not task.archived:
                await self._not_landed(task_id)
                return None
            if task.lands_after and not task.archived:
                return None  # it lands after tasks that haven't landed: it lands once they have
            build, project = await self._landable(task)
        except LookupError:
            return None
        except RunRefused as refusal:
            if await self._off_the_board(task_id):
                return None  # archived or deleted meanwhile: nothing to land, nothing to retry
            found = await self._build_of(task_id)
            landed = await self._landings.get(task_id)
            if (
                found is None
                or await self._for_good(landed)
                or discarded(landed, found)
            ):
                return None  # nothing to land, or done already
            if landed is not None and landed.status in BUSY:
                return None  # back in Done while git lands or discards its work: that finishes
            # The task waits where it lands with the reason, for a Retry.
            started = await self._started(task_id, found, person, approved=approved)
            if started is not None:
                await self._end(started, LandingStatus.FAILED, error=str(refusal))
            return None
        landing = await self._started(task_id, build, person, approved=approved)
        if landing is None:
            return None  # saved elsewhere meanwhile: what is stored stands
        return landing, build, project

    async def _left_done(self, task_id: int, here: str) -> None:
        """A landing or discard still waiting for the task's agents ends: a new build may use its checkout. A task that
        finished with nothing to land is no longer finished: its landing goes, so nothing says that it is while it is
        worked on again, and the column that lands decides anew."""
        async with self._lock(task_id):
            if task_id in self._at_work:
                return  # git is at it: it finishes
            landing = await self._landings.get(task_id)
            if landing is not None and landing.status in BUSY:
                await self._left(landing, here)
            elif landing is not None and landing.nothing is not None:
                await self._forget(task_id)

    async def _off_the_board(self, task_id: int) -> bool:
        try:
            return (await self._tasks.task(task_id)).archived
        except LookupError:
            return True

    async def _keep_off(self, task_id: int) -> None:
        async with self._lock(task_id):
            try:
                task = await self._tasks.task(task_id)
            except LookupError:
                return
            if (
                task.workflow.lands_in(task.stage)
                and not task.lands
                and not task.archived
            ):
                await self._not_landed(task_id)

    async def _not_landed(self, task_id: int) -> None:
        """The task's work stays, its checkout and branch: unless there is none, it landed, or it is landing or being
        discarded right now."""
        build = await self._build_of(task_id)
        landing = await self._landings.get(task_id)
        if build is None or discarded(landing, build):
            return
        if landing is not None and landing.status in BUSY:
            return
        if await self._for_good(landing):
            return
        now = self._clock()
        await self._save(
            TaskLanding(
                task_id,
                build.project_id,
                LandingStatus.NOT_LANDED,
                _branch(build),
                now,
                base=build.base,
                ended_at=now,
                version=landing.version if landing is not None else 0,
            )
        )

    async def _landable(
        self, task: TaskInfo, again: bool = False
    ) -> tuple[Run, ProjectInfo]:
        """The build that lands, and its project, when the task may land now. Raises RunRefused with why not. `again`:
        its landing is the one being resumed after a restart, which is not in the way."""
        task_id = task.id
        if task.archived:
            raise RunRefused("This task is archived: unarchive it first.")
        if not task.workflow.lands_in(task.stage):
            raise RunRefused(f"Move the task to {_here(task.workflow)} to land it.")
        if not task.lands:
            raise RunRefused("Landing is off for this task.")
        build = await self._build_of(task_id)
        if build is None:
            raise RunRefused(
                "Nothing to land: the work service never built this task on a branch of its own."
            )
        if task.new_branch and not task.target:
            # Its build can only have been cut from another branch: its work must not land there.
            raise RunRefused(
                "Its new branch has no name, so it can't land: turn landing off, then discard its work."
            )
        # A build that recorded no base (its project named no repository then, or it was stored before a subtask's build
        # recorded its family branch) says nothing against the family's: `_land_steps` lands it there.
        if (
            task.parent_id is not None
            and task.base is not None
            and build.base is not None
            and build.base != task.base
        ):
            raise RunRefused(
                f"Its checkout was cut from {build.base}, but its family lands on {task.base}. "
                "Its checkout is kept for you; it cannot land on another branch."
            )
        landing = await self._landings.get(task_id)
        if landing is not None and landing.status in BUSY and not again:
            raise RunRefused(BUSY[landing.status])
        if await self._for_good(landing):
            raise RunRefused("It has landed already.")
        if (
            landing is not None
            and landing.nothing is not None
            and not await self._cloned(task)
        ):
            # It would fail, and end the finish that the tasks after it go on from: only a new build lands it.
            raise RunRefused(has_no_clone(task, build))
        if discarded(landing, build):
            raise RunRefused("Its work was discarded: there is nothing left to land.")
        project = await self._projects.project(task.project_id)
        return build, project

    async def _for_good(self, landing: TaskLanding | None) -> bool:
        """`landed_for_good`, by the project as it is now. A read of it that fails is raised: it changes nothing."""
        if landing is None or landing.nothing is None:
            return landed_for_good(landing, False)
        project = await self._projects.project(landing.project_id)
        return landed_for_good(landing, project.forge is not None)

    async def _parent_checkout(self, task: TaskInfo) -> int | None:
        """A subtask's parent, when its agents opened its checkout on the family branch, where the subtask lands."""
        if task.parent_id is None:
            return None
        try:
            parent = await self._tasks.task(task.parent_id)
        except LookupError:
            return None
        if parent_opened(parent, await self._runs.of_task(parent.id)):
            return parent.id
        return None

    async def _linked_by_hand(self, task_id: int, session_id: str) -> bool:
        live = (
            r
            for r in await self._runs.of_task(task_id)
            if r.live and r.session_id == session_id
        )
        return any(r.origin is Origin.LINKED for r in live)

    async def _build_of(self, task_id: int) -> Run | None:
        """The task's work to land: its latest build on a branch of its own, or for a parent, its family branch."""
        sessions = await self._runs.of_task(task_id)
        if (build := build_to_land(sessions)) is not None:
            return build
        try:
            task = await self._tasks.task(task_id)
        except LookupError:
            return None
        if not _family_parent(task):
            return None
        return family_work(task, sessions)

    async def _started(
        self,
        task_id: int,
        build: Run,
        person: str | None | object = _CALLER,
        *,
        approved: str | None,
    ) -> TaskLanding | None:
        """The landing saved as landing; None when another process saved the task's landing meanwhile. It acts for
        `person`, by default the caller's (`Acting.who`), and lands the head `approved`."""
        current = await self._landings.get(task_id)
        if person is _CALLER:
            acting_for = self._acting.who() if self._acting is not None else None
        else:
            acting_for = person if isinstance(person, str) else None
        return await self._save(
            TaskLanding(
                task_id,
                build.project_id,
                LandingStatus.LANDING,
                _branch(build),
                self._clock(),
                base=build.base,
                acting_for=acting_for,
                approved=approved,
                version=current.version if current is not None else 0,
            )
        )

    async def _land(
        self, landing: TaskLanding, build: Run, project: ProjectInfo
    ) -> None:
        """Lands it. An error that no step names (the store, a forge, an adapter failing in a way it doesn't say) ends
        the landing failed, with LAND_BROKE, instead of leaving it landing until a restart: a Retry tries again."""
        try:
            await self._land_steps(landing, build, project)
        except Exception:
            log.exception("could not land #%s", landing.task_id)
            await self._broke(landing, LandingStatus.FAILED, LAND_BROKE)

    async def _land_steps(
        self, landing: TaskLanding, build: Run, project: ProjectInfo
    ) -> None:
        for listener in self._start_listeners:
            listener(landing.task_id)
        approved = await self._approved(landing, project)
        if blocker := await self._agents_left(build, landing, "Retry"):
            await self._end_if_still(landing, LandingStatus.FAILED, error=blocker)
            return
        async with self._lock(landing.task_id):
            if not await self._still(landing):
                return  # it left the column that lands meanwhile
            try:
                task = await self._tasks.task(landing.task_id)
            except LookupError:
                return  # deleting the task forgets its landing
            if not task.lands:
                # Turned off while it waited for the agent sessions: its work stays for you.
                await self._end(landing, LandingStatus.NOT_LANDED)
                return
            if not task.workflow.lands_in(task.stage) or self._leaving.get(
                landing.task_id
            ):
                await self._left(landing, _here(task.workflow))
                return
            if task.base is not None and task.base != build.base:
                # Its branch changed since the landing read its build: it lands where the task does now.
                build = dataclasses.replace(build, base=task.base)
            self._at_work.add(landing.task_id)
        try:
            await self._land_at(landing, build, project, task, approved)
        finally:
            self._at_work.discard(landing.task_id)

    async def _approved(
        self, landing: TaskLanding, project: ProjectInfo
    ) -> str | LandingFailed | None:
        """The head that was approved (`LandSpec.approved`), as its landing keeps it. None with no repository, or where
        no head is read. The failure when none was kept: nothing says then what was approved, so a landing that needs it
        fails, for a person's Retry."""
        if landing.approved is not None:
            return landing.approved
        if project.forge is None or project.forge.repository is None:
            return None
        try:
            now = await self._lander.head(project.forge.repository, landing.branch)
        except LandingFailed as failed:
            return failed
        return None if now is None else LandingFailed(NO_HEAD_KEPT)

    async def _land_at(
        self,
        landing: TaskLanding,
        build: Run,
        project: ProjectInfo,
        task: TaskInfo,
        approved: str | LandingFailed | None = None,
    ) -> None:
        """A new branch the task made, and a subtask's family branch, are made on the forge from where they start when
        they aren't there. A task that lands on a new branch and started a review in the column that opens its pull
        request lands only the head of its branch that was reviewed (`LandSpec.pin`): at any other head, or with no head
        reviewed, nothing merges and the landing fails, saying so; a Retry refuses again. With no repository, and no
        review started, a task whose builds cloned none has nothing to land."""
        if project.forge is None:
            # As it is now: it may name one since the landing started to wait for the task's agents. The move that
            # started it asked for no right to land there (`host.landing_rules.landable`): a Retry does.
            project = await self._projects.project(task.project_id)
            if project.forge is not None:
                error = await self._no_clone(task, build) or NAMED_MEANWHILE
                await self._end(landing, LandingStatus.FAILED, error=error)
                return
        elif build.base is None and (why := await self._no_clone(task, build)):
            # It was cut from no branch of the repository, so it lands on none: only a new build does.
            await self._end(landing, LandingStatus.FAILED, error=why)
            return
        if self._pull_landing is not None and await self._pull_landing.takes(
            task, project, build
        ):
            wait = _Wait(self, landing)
            outcome = await self._pull_landing.land(task, project, build, wait)
            landing = wait.landing
            if outcome is not None:
                await self._by_pull(landing, build, outcome)
                return
        new_branch = lands_on_new_branch(task, build.base)
        lease = pin = None
        if new_branch and self._pull_landing is not None:
            # Its pull request was opened at QA from the branch pushed there.
            lease = await self._pull_landing.lease(task, build)
            try:
                pin = await self._pull_landing.reviewed(task)
            except HeadNotReviewed as moved:
                await self._end(
                    landing,
                    LandingStatus.FAILED,
                    error=self._pull_landing.unreviewed(task, moved),
                )
                return
        if project.forge is None and pin is None and not await self._cloned(task):
            await self._nothing_lands(landing)
            return
        if pin is not None:
            approved = None  # the head that was reviewed says more
        if isinstance(approved, LandingFailed):
            await self._end(landing, LandingStatus.FAILED, error=str(approved))
            return
        family = await self._parent_checkout(task)
        spec = LandSpec(
            landing.task_id,
            project.id,
            _branch(build),
            build.base,
            repository=project.forge.repository if project.forge else None,
            opens=_family_parent(task),
            new_branch=new_branch,
            made_from=task.made_from if new_branch else None,
            family_task=family,
            lease=lease,
            create_from=await self._created_from(task, new_branch, project),
            title=task.title,
            body=pull_body(task),
            pin=pin,
            approved=approved,
        )
        cleared = await self._cleared_to_merge(landing)
        if cleared is None:
            return  # refused, or it left the column while it was held
        landing = cleared
        try:
            result = await self._lander.land(spec)
        except HeadNotReviewed as moved:
            # The branch moved after the review: nothing merged, and only a review of the new head lands it.
            error = (
                self._pull_landing.unreviewed(task, moved)
                if self._pull_landing is not None
                else f"{moved}, so nothing merged."
            )
            await self._end(landing, LandingStatus.FAILED, error=error)
            return
        except GitRefused as refusal:
            if isinstance(refusal, NotPushed) and (why := no_clone(task, build)):
                # No agent can push it, so no landing agent clears the way: a person has it built again.
                await self._end(landing, LandingStatus.FAILED, error=why)
                return
            await self._count_refusal(landing.task_id)
            await self._end(
                landing, LandingStatus.FAILED, error=str(refusal), git_refused=True
            )
            return
        except LandingFailed as failure:
            # A checkout gone, or git failing: Retry once it's fixed.
            await self._end(landing, LandingStatus.FAILED, error=str(failure))
            return
        except SandboxUnreachable:
            error = (
                "The task's sandbox did not answer. A slow git hook may keep it landing a while: Retry once it's done, "
                "and a landing that went through counts as landed."
            )
            await self._end(landing, LandingStatus.FAILED, error=error)
            return
        if result.secrets_found:
            await self._stopped_by_secrets(
                landing, result.base, result.secrets_found, result.against
            )
            return
        if result.conflict:
            # On the forge: it names no file. The builder rebases in its sandbox and pushes the branch again.
            await self._end(landing, LandingStatus.CONFLICT, base=result.base)
            await self._conflict_back(landing, result.base, result.conflict_detail)
            return
        if result.conflicts:
            await self._end(
                landing,
                LandingStatus.CONFLICT,
                base=result.base,
                conflicts=result.conflicts,
            )
            files = ", ".join(f"`{path}`" for path in result.conflicts)
            # Against the remote branch it tracks: the local base may be behind it, or ahead.
            onto = result.against or result.base
            stopped = f"Landing {landing.branch} onto {onto} stopped at a conflict in {files}, so nothing landed."
            fetch = "`git fetch`, then " if result.against else ""
            fix = f"Rebase the branch onto {onto} ({fetch}`git rebase {onto}`), resolve the conflict, commit"
            await self._send_back(landing, stopped, fix)
            return
        link, number = result.pull_request, result.pull_number
        if new_branch and self._pull_landing is not None:
            # The one opened at QA, left for others. The branch landed: reading it can't fail the landing.
            try:
                opened, number = await self._pull_landing.left_open(landing.task_id)
            except Exception:
                log.exception(
                    "could not note the pull request left open by #%s", landing.task_id
                )
                opened = None
            link = opened or link
        landed = await self._end(
            landing,
            LandingStatus.LANDED,
            base=result.base,
            commit=result.commit,
            pushed_to=result.pushed_to,
            onto=result.onto,
            pull_request=link,
            pull_number=number,
            branch_note=" ".join(filter(None, (result.unpushed, result.note))) or None,
        )
        if landed is None:
            return  # saved elsewhere meanwhile: what is stored stands, and the next event reads it
        # A note on an empty branch can only say its checkout couldn't go: nothing landed to follow.
        await self._say_if_nothing(landed, cleaned=not result.note)
        if result.note and not nothing_landed(
            landed
        ):  # nothing to land says it all, its branch note included
            await self._note_local_base(landing.task_id, result.note)
        await self._landed_and_told(landing.task_id)

    async def _cleared_to_merge(self, landing: TaskLanding) -> TaskLanding | None:
        """Right before the merge: the landing as it goes on, once its person may still land. None: it ended (refused,
        or the task left while the answer held it). It asks again while the answer holds it, and says why on the
        landing. Such a wait names no pull request, so a restart ends it for a Retry (`_adopt`): what its branch holds
        by then is not what was there when the landing began."""
        if self._clearance is None:
            return landing
        wait = _Wait(self, landing)
        while True:
            answer = await self._clearance.merge(landing.task_id)
            if answer.refused is not None:
                await self._end(
                    wait.landing, LandingStatus.FAILED, error=answer.refused
                )
                return None
            if answer.held is None:
                return wait.landing
            if not await wait.waiting(None, None, answer.held):
                return None
            await asyncio.sleep(self._held_every)
            if not await wait.resume():
                return None

    async def _cloned(self, task: TaskInfo) -> bool:
        """Whether a build of the task, or of a subtask of it, cloned a repository: its work may be on a branch there. A
        parent's recorded base says so too, also once the subtask whose build recorded it is deleted; a subtask's is
        its family branch, which it has with no clone. A subtask's build stored before a build recorded its clone
        recorded no base either: it cloned when its parent has one."""
        if task.parent_id is None and task.base is not None:
            return True
        runs = [
            run
            for run in await self._runs.of_tasks((task.id, *task.subtasks))
            if run.role is Role.BUILDS
        ]
        if any(cloned(run) for run in runs):
            return True
        if task.parent_id is None or not any(
            run.cloned is None and run.session_id is not None for run in runs
        ):
            return False
        try:
            return (await self._tasks.task(task.parent_id)).base is not None
        except LookupError:
            return False  # its parent is gone: a task of its own, whose builds recorded no base

    async def _no_clone(self, task: TaskInfo, build: Run) -> str | None:
        """`no_clone`, also for a build nobody recorded the clone of, and for a parent whose family branch no session
        opened: they have none when no build of the task, or of a subtask of it, cloned one."""
        if (why := no_clone(task, build)) or await self._cloned(task):
            return why
        return has_no_clone(task, build)

    async def _nothing_lands(self, landing: TaskLanding) -> None:
        """The task finishes with nothing on a branch: landed, so all that waits for it goes on, with the reason on its
        landing and in a note. One that left the column that lands while this was decided finishes nothing. The board
        is not told that it landed (`Task.landed`): that says that its work is on a branch for good, and nothing asks
        for the right to land it again (`host.landing_rules.landable`). This one can land later: once the project names
        a repository and a new build cloned it. Git has nothing to do for it, so it is not at work once this is saved: a
        move out of the column ends the finish at once (`_left_done`), however slow the note is."""
        async with self._lock(landing.task_id):
            try:
                task = await self._tasks.task(landing.task_id)
            except LookupError:
                return  # deleting the task forgets its landing
            if not task.workflow.lands_in(task.stage) or self._leaving.get(
                landing.task_id
            ):
                await self._left(landing, _here(task.workflow))
                return
            landed = await self._end(
                landing, LandingStatus.LANDED, nothing=NO_REPOSITORY
            )
        if landed is None:
            return  # saved elsewhere meanwhile: what is stored stands, and the next event reads it
        self._spawn(self._note_nothing_lands(landed))

    async def _note_nothing_lands(self, landing: TaskLanding) -> None:
        try:
            notes = await self._tasks.notes(landing.task_id)
            if all(note.body != NOTHING_LANDED for note in notes):  # finished so before
                await self._tasks.add_note(landing.task_id, NOTHING_LANDED)
        except LookupError:
            pass  # deleted or archived meanwhile: its landing says so
        except Exception:
            # The task has landed: a note that can't be written must not keep the tasks after it waiting.
            log.exception(
                "could not note that #%s has nothing to land", landing.task_id
            )
        self._tell_landed(landing.task_id)

    async def _created_from(
        self, task: TaskInfo, new_branch: bool, project: ProjectInfo
    ) -> str | None:
        """Where the task's base is made from on the forge when it isn't there: a new branch from the branch it was made
        from, a subtask's family branch from where its family's is cut (`whole_cut_from`: a parent's new branch is not
        on the forge before the parent's own review). None for any other base."""
        if new_branch:
            return task.made_from or task.new_from
        if task.parent_id is None or task.family_branch is None:
            return None
        try:
            parent = await self._tasks.task(task.parent_id)
        except LookupError:
            return None
        return whole_cut_from(parent, project.default_branch)

    async def _conflict_back(
        self, landing: TaskLanding, base: str, detail: str | None = None
    ) -> None:
        """The forge can't merge the branch into `base`: it goes back to its builder, who rebases it in its sandbox and
        pushes it again. `detail`: what the forge said of the conflict (Forgejo names the paths), which the note
        gives."""
        stopped = f"Landing {landing.branch} onto {base} stopped: it conflicts with {base} on the forge, so nothing landed."
        if detail:
            stopped += f" The forge says: {detail.rstrip('.')}."
        fix = (
            f"In your sandbox, rebase the branch onto the forge's {base} (`git fetch`, then `git rebase origin/{base}`), "
            "resolve the conflict, commit, and push the branch (`git push --force-with-lease`)"
        )
        await self._send_back(landing, stopped, fix)

    async def _note_local_base(self, task_id: int, note: str) -> None:
        """It landed on the remote branch, and the project's base couldn't follow or the task's checkout couldn't go:
        the task says where they stay and how to update or remove them, written by the work service. Advisory: the
        landing went through whatever happens to the note."""
        try:
            await self._tasks.add_note(task_id, note)
        except LookupError:
            pass  # deleted meanwhile
        except Exception:
            log.exception(
                "could not write the note about the project's base of task #%s", task_id
            )

    async def _stopped_by_secrets(
        self,
        landing: TaskLanding,
        base: str,
        found: tuple[SecretFound, ...],
        against: str | None = None,
        pull_number: int | None = None,
    ) -> None:
        """Not a git refusal: no landing agent can rewrite the branch. It goes back to its builder, as a conflict does.
        `against`: the remote branch the commits were scanned against, which the recipe's range uses (git's landing,
        which scans before it pushes). Without it, the landing is on the forge: the agent pushed the branch before the
        scan, so the value is on the forge already (`pull_number`: the open pull request that holds it too), and the
        note asks for the secret to be rotated."""
        scanned = against or base
        if against is None:
            stopped = (
                f"Landing {landing.branch} onto {scanned} stopped: {_found(found)}, so nothing merged. "
                + on_the_forge(
                    landing.branch, found, pull_number or landing.pull_number
                )
            )
            fix = rewrite_on_the_forge(scanned)
        else:
            stopped = f"Landing {landing.branch} onto {scanned} stopped: {_found(found)}, so nothing landed."
            # No editor: agents run git without a terminal, so no `rebase -i`. From where the branch left the base, so
            # whatever the base gained since isn't undone; landing rebases onto it.
            fix = (
                "Rewrite the branch so that no commit holds the value, and refer to the secret by name instead: "
                f"`git fetch`, then `git reset --soft $(git merge-base {scanned} HEAD)`, take the value out of the "
                f"files, commit again, and check with `git log -p {scanned}..` that the value is gone"
            )
        sent = f"{stopped} The work service sent the task back to its builder to rewrite the branch."
        await self._end(landing, LandingStatus.CONFLICT, base=base, error=sent)
        await self._send_back(landing, stopped, fix)

    async def _by_pull(
        self, landing: TaskLanding, build: Run, outcome: PullOutcome
    ) -> None:
        """What came of landing through the task's pull request."""
        pull: dict[str, Any] = {
            key: value
            for key, value in (
                ("pull_request", outcome.url),
                ("pull_number", outcome.number),
            )
            if value is not None
        }
        if outcome.ending is Ending.LEFT:
            return  # the task left the column while the landing waited: it ended already
        if outcome.ending is Ending.SECRETS:
            await self._stopped_by_secrets(
                landing,
                build.base or "its target",
                outcome.found,
                pull_number=outcome.number,
            )
        elif outcome.ending is Ending.CONFLICT:
            base = build.base or "its target"
            await self._end(landing, LandingStatus.CONFLICT, base=base, **pull)
            await self._conflict_back(landing, base, outcome.conflict_detail)
        elif outcome.ending is Ending.REFUSED:
            # git refusing the push: the landing agent clears the way, as for git's other refusals.
            await self._count_refusal(landing.task_id)
            await self._end(
                landing,
                LandingStatus.FAILED,
                error=outcome.error,
                git_refused=True,
                **pull,
            )
        elif outcome.ending is Ending.FAILED:
            await self._end(landing, LandingStatus.FAILED, error=outcome.error, **pull)
        else:
            # MERGED, or NOTHING: the branch had no commits ahead of its target, so nothing merged; the checkout was
            # cleaned up as after a merge, and the landing is landed with `onto == commit`, the target's head.
            merged = outcome.merged
            assert merged is not None
            landed = await self._end(
                landing,
                LandingStatus.LANDED,
                base=build.base,
                commit=merged.commit,
                pushed_to=merged.pushed_to,
                onto=merged.onto,
                branch_note=merged.note,
                **pull,
            )
            if landed is None:
                return  # saved elsewhere meanwhile: what is stored stands, and the next event reads it
            await self._say_if_nothing(landed)
            await self._landed_and_told(landing.task_id)

    async def _say_if_nothing(self, landed: TaskLanding, cleaned: bool = True) -> None:
        """A task that landed with nothing to land gets a note saying so: agents and coordinators read notes, not the
        panel. It adds what became of its pull request and its remote branch. `cleaned`: its checkout and branch were
        removed; when they couldn't be, the branch note says so instead."""
        if not nothing_landed(landed):
            return
        said = (
            f"Nothing to land: `{landed.branch}` had no commits ahead of `{landed.base or 'its base'}`, so the work "
            "service finished it without landing"
            + ("; its checkout and branch are gone." if cleaned else ".")
        )
        try:
            await self._tasks.add_note(
                landed.task_id, " ".join(filter(None, (said, landed.branch_note)))
            )
        except LookupError:
            pass  # deleted or archived meanwhile: its landing says so

    async def _landed_and_told(self, task_id: int) -> None:
        if await self._landed(task_id):
            self._tell_landed(task_id)

    def _tell_landed(self, task_id: int) -> None:
        for listener in self._landed_listeners:
            listener(task_id)

    async def _landed(self, task_id: int) -> bool:
        """Tells the board the task landed. False when the task was deleted meanwhile."""
        try:
            await self._tasks.task_landed(task_id)
        except LookupError:
            return False
        return True

    async def _discard(
        self, discarding: TaskLanding, build: Run, project: ProjectInfo
    ) -> None:
        """Discards the work. An error that no step names ends the discard as not landed, with DISCARD_BROKE, instead
        of leaving it discarding until a restart: Discard again tries again."""
        try:
            await self._discard_steps(discarding, build, project)
        except Exception:
            log.exception("could not discard the work of #%s", discarding.task_id)
            await self._broke(discarding, LandingStatus.NOT_LANDED, DISCARD_BROKE)

    async def _discard_steps(
        self, discarding: TaskLanding, build: Run, project: ProjectInfo
    ) -> None:
        if blocker := await self._agents_left(build, discarding, "Discard again"):
            await self._end_if_still(
                discarding, LandingStatus.NOT_LANDED, error=blocker
            )
            return
        async with self._lock(discarding.task_id):
            if not await self._still(discarding):
                return  # it left the column that lands meanwhile
            try:
                task = await self._tasks.task(discarding.task_id)
            except LookupError:
                return  # deleting the task forgets its landing
            # Moved on, turned back on, or archived while it waited for the agent sessions: nothing is deleted.
            if not task.workflow.lands_in(task.stage) or self._leaving.get(
                discarding.task_id
            ):
                await self._left(discarding, _here(task.workflow))
                return
            if task.lands or task.archived:
                reason = (
                    "Landing was turned back on" if task.lands else "It was archived"
                )
                error = f"{reason} before its work was discarded: nothing was deleted."
                await self._end(discarding, LandingStatus.NOT_LANDED, error=error)
                return
            self._at_work.add(discarding.task_id)
        try:
            await self._discard_at(discarding, build, project, task)
        finally:
            self._at_work.discard(discarding.task_id)

    async def _discard_at(
        self, discarding: TaskLanding, build: Run, project: ProjectInfo, task: TaskInfo
    ) -> None:
        """A new branch the task made, its build's base, goes too, unless it holds work, which the discard says, or
        another task still lands on it."""
        spec = DiscardSpec(
            discarding.task_id,
            project.id,
            _branch(build),
            repository=project.forge.repository if project.forge else None,
        )
        shared = None
        if lands_on_new_branch(task, build.base):
            if (shared := await self._landing_on(build.base or "", task)) is None:
                spec = dataclasses.replace(
                    spec,
                    base=build.base,
                    new_branch=True,
                    made_from=task.made_from or task.new_from,
                )
        try:
            result = await self._lander.discard(spec)
        except LandingFailed as failure:
            await self._end(
                discarding,
                LandingStatus.NOT_LANDED,
                error=f"Couldn't discard its work: {failure}",
            )
            return
        except SandboxUnreachable:
            error = "The task's sandbox did not answer: Discard again once it does."
            await self._end(discarding, LandingStatus.NOT_LANDED, error=error)
            return
        kept = (
            f"{build.base} stays: #{shared} lands on it too."
            if shared is not None
            else result.kept
        )
        if self._pull_landing is not None:
            # Its open pull request is closed on the forge, with a comment naming why. The work is gone already:
            # a failure here is said on the discard, and doesn't undo it.
            try:
                closed = await self._pull_landing.discarded(task, project)
            except Exception:
                log.exception(
                    "could not close the pull request of #%s", discarding.task_id
                )
                closed = PULL_NOT_CLOSED
            kept = " ".join(filter(None, (kept, closed))) or None
        await self._end(discarding, LandingStatus.DISCARDED, branch_note=kept)

    async def _landing_on(self, branch: str, task: TaskInfo) -> int | None:
        """Another task of the project, on the board, whose work still lands on the new branch `branch`: nothing is
        deleted under another task's build, whether it chose the same new branch or picked it as an ordinary target,
        or was cut from it with no target. By its family's id. None when no such task is left: it landed, or its work
        was discarded."""
        for other in await self._tasks.tasks_in(task.project_id):
            if other.id == task.id or other.parent_id == task.id or other.landed:
                continue
            if (other.target or other.base) != branch:
                continue
            landing = await self._landings.get(other.id)
            if landing is None or landing.status is not LandingStatus.DISCARDED:
                return other.parent_id or other.id
        return None

    async def _agents_left(
        self, build: Run, landing: TaskLanding, again: str
    ) -> str | None:
        """Waits for the task's agent sessions to stop, as they do when the task leaves their stage, a build starting
        included, unless `landing` ends meanwhile. Every agent session of a task works in its sandbox. Why it can't go
        on, ending with how to try `again`, or None."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._stop_wait
        while await self._still(landing):
            inside = await self._live(build.task_id)
            if not inside:
                return None
            if loop.time() >= deadline:
                agent = inside[0]
                if agent.session_id is None:
                    return f"Its build is starting in its sandbox: stop it once it runs, then {again}."
                return f"An agent session still works in its sandbox ({agent.session_id}): stop it, then {again}."
            await asyncio.sleep(self._poll)
        return None

    async def _live(self, task_id: int) -> list[Run]:
        """The task's live agent sessions, by the rule for readers: a run of a stage change counts once its card names
        it. One that waits for a free place runs no agent in the sandbox."""
        try:
            stage_ops = (await self._tasks.task(task_id)).stage_ops
        except LookupError:
            return []
        return [
            r
            for r in await self._runs.of_task(task_id)
            if r.live
            and r.status is not RunStatus.WAITING
            and is_real_run(r, stage_ops)
        ]

    async def _left(self, landing: TaskLanding, here: str) -> None:
        status, error = _LEFT_DONE[landing.status]
        await self._end(landing, status, error=error.format(here=here))

    async def _still(self, landing: TaskLanding) -> bool:
        """Whether the landing is still the task's, as it was saved: nothing ended it meanwhile."""
        return await self._landings.get(landing.task_id) == landing

    async def _send_back(self, landing: TaskLanding, stopped: str, fix: str) -> None:
        """What stopped the landing (a conflict, a secret's value in a commit) goes back to the task's builder, in its
        column (In progress), with a note saying what `stopped` it and how to `fix` it, unless the task's workflow has
        no builder: the task then stays where it is, with the note. A system move: the loop guard doesn't count it."""
        try:
            task = await self._tasks.task(landing.task_id)
            build = await self._build_of(landing.task_id)
            column = builders(task.workflow, build)
            onward = next(
                (
                    e.target
                    for e in task.workflow.edges_from(column or "")
                    if not task.workflow.backward(e) and e.by is By.AGENTS
                ),
                None,
            )
            then = f"then run `task.move {onward}`" if onward else "then tell me"
            note = f"{stopped} {fix}, {then}."
            await self._tasks.add_note(landing.task_id, note)
            if column is not None:
                await self._tasks.send_back(landing.task_id, column)
        except LookupError:
            # Deleted or archived meanwhile: it stays where it is. An archived task keeps the conflict on its landing.
            current = await self._landings.get(landing.task_id)
            if current is not None and not await self._deleted(landing.task_id):
                await self._save(
                    dataclasses.replace(
                        current,
                        error=f"{stopped} The task was archived meanwhile, so it stayed where it lands.",
                    )
                )

    async def _deleted(self, task_id: int) -> bool:
        try:
            await self._tasks.task(task_id)
        except LookupError:
            return True
        return False

    async def _count_refusal(self, task_id: int) -> None:
        """Counted on the task, until it lands or changes stage."""
        try:
            await self._tasks.landing_refused(task_id)
        except LookupError:
            pass  # the task was deleted meanwhile

    async def _end_if_still(
        self, landing: TaskLanding, status: LandingStatus, **changes: Any
    ) -> None:
        """Ends the landing unless something ended it first, such as the task leaving Done."""
        async with self._lock(landing.task_id):
            if await self._still(landing):
                await self._end(landing, status, **changes)

    async def _end(
        self, landing: TaskLanding, status: LandingStatus, **changes: Any
    ) -> TaskLanding | None:
        """Ends the landing as `status`; the failure listeners hear a failure that is saved. None when another process
        saved the task's landing meanwhile: nothing is ended here, and nobody hears it."""
        changes.setdefault("waiting", None)
        ended = await self._save(
            dataclasses.replace(
                landing, status=status, ended_at=self._clock(), **changes
            )
        )
        if ended is None:
            return None
        if status is LandingStatus.FAILED:
            log.info(
                "landing #%s failed%s: %s",
                ended.task_id,
                " (git refused it)" if ended.git_refused else "",
                ended.error,
            )
            for listener in self._failure_listeners:
                listener(ended)
        if status in (LandingStatus.LANDED, LandingStatus.DISCARDED):
            for settled in self._settled_listeners:
                settled(ended.task_id)
        return ended

    async def _broke(
        self, started: TaskLanding, status: LandingStatus, error: str
    ) -> None:
        """Ends the landing or discard `started`, still busy as it was started, as `status` with `error`. One that
        ended meanwhile stays as it is. When the store fails here too, a restart ends it (`adopt`)."""
        try:
            async with self._lock(started.task_id):
                current = await self._landings.get(started.task_id)
                if (
                    current is not None
                    and current.status is started.status
                    and current.started_at == started.started_at
                ):
                    await self._end(current, status, error=error)
        except Exception:
            log.exception("could not end the landing of #%s", started.task_id)

    def _lock(self, task_id: int) -> asyncio.Lock:
        return self._locks.setdefault(task_id, asyncio.Lock())

    def _spawn(self, work: Coroutine[Any, Any, None]) -> None:
        task = asyncio.create_task(work)
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    async def _save(self, landing: TaskLanding) -> TaskLanding | None:
        """Saves by CAS on the version it was read or saved at. None when another process saved the task's landing
        meanwhile: that one is left as it is, and logged, and the caller does not go on as if this one was saved."""
        try:
            saved = await self._landings.save(landing)
        except LandingChanged:
            log.warning(
                "the landing of #%s was saved elsewhere meanwhile: not saved here",
                landing.task_id,
            )
            return None
        for listener in self._listeners:
            listener()
        return saved


NAMED_MEANWHILE = (
    "The project named a repository while the landing waited for the task's agents, so nothing landed: Retry to land it "
    "there."
)
NOTHING_LANDED = (
    "Nothing to land: the project named no repository, so nothing landed. The work is only in the task's sandbox and "
    "files."
)
LAND_BROKE = "The landing failed without saying why: Retry, and ask for help when it fails again."
DISCARD_BROKE = "The discard failed without saying why: Discard again, and ask for help when it fails again."
PULL_NOT_CLOSED = "Its pull request may still be open on the forge: close it there."
SAVED_ELSEWHERE = "Its landing was saved elsewhere meanwhile: look again."
NO_HEAD_KEPT = (
    "The head of its branch was not read when its landing was approved, so nothing says which code to land: read its "
    "changes, then Retry, and the head it has then lands."
)
LINKED_AFTER_MOVE = (
    "The link that held it was made after it was moved into this column, so it lands for no one: Retry, and it lands "
    "for you."
)


def held_lifted(held: str) -> str:
    """Why a held task did not land once its links lifted."""
    return f"It is held, a hold only the owner lifts: {held}. Nothing landed: Retry once it is lifted."


NO_PERSON_LIFTED = (
    "The tasks it waited for landed, but no person moved it into this column to land it for (an agent or the work "
    "service did): Retry, and it lands for you."
)
ARCHIVED_WAITING = "It was archived while it waited for the checks of its pull request: nothing landed."


class _Wait:
    """A landing waiting for the checks of its pull request, or for its merge to be allowed. While it waits git is not at work, so leaving the column
    that lands ends it; `landing` is the record as last saved."""

    def __init__(self, service: LandingService, landing: TaskLanding) -> None:
        self._service = service
        self.landing = landing

    async def waiting(self, number: int | None, url: str | None, text: str) -> bool:
        service, task_id = self._service, self.landing.task_id
        async with service._lock(task_id):
            if not await service._still(self.landing):
                return False
            service._at_work.discard(task_id)
            if self.landing.waiting != text:
                saved = await service._save(
                    dataclasses.replace(
                        self.landing, pull_request=url, pull_number=number, waiting=text
                    )
                )
                if saved is None:
                    return False  # saved elsewhere meanwhile: this landing is no longer the task's
                self.landing = saved
            if (current := asyncio.current_task()) is not None:
                # It sleeps until `resume`: a stop may cut it there. Once the service stops, it ends at that sleep.
                service._waiting.add(current)
                if service._stopping:
                    current.cancel()
            return True

    async def resume(self) -> bool:
        service, task_id = self._service, self.landing.task_id
        if (current := asyncio.current_task()) is not None:
            service._waiting.discard(current)
        async with service._lock(task_id):
            if not await service._still(self.landing):
                return False  # it left the column meanwhile: that ended it
            try:
                task = await service._tasks.task(task_id)
            except LookupError:
                return False
            if not task.lands and not task.archived:
                # Turned off while it waited: its work stays.
                await service._end(self.landing, LandingStatus.NOT_LANDED)
                return False
            if task.archived:
                await service._end(
                    self.landing, LandingStatus.FAILED, error=ARCHIVED_WAITING
                )
                return False
            if not task.workflow.lands_in(task.stage) or service._leaving.get(task_id):
                await service._left(self.landing, _here(task.workflow))
                return False
            service._at_work.add(task_id)
            return True


# How leaving Done ends a landing or discard that git hasn't started.
_LEFT_DONE = {
    LandingStatus.LANDING: (
        LandingStatus.FAILED,
        "It left {here} before it landed: nothing landed.",
    ),
    LandingStatus.DISCARDING: (
        LandingStatus.NOT_LANDED,
        "It left {here} before its work was discarded: nothing was deleted.",
    ),
}


NAMED_SECRETS = 5  # places named in a note; the rest are counted


def on_the_forge(
    branch: str, found: tuple[SecretFound, ...], pull_number: int | None = None
) -> str:
    """Where a value the scan found is already, and what the person does first: on the forge, the agent pushed the
    branch before the scan, and a rewrite does not take the old commits off the forge (GitHub keeps a pull request's
    head, `refs/pull/N/head`, after a push over it). Names the secrets, never a value."""
    names = sorted({f.name for f in found})
    secrets = ", ".join(names)
    where = f"in branch {branch}" + (
        f" and in pull request #{pull_number}" if pull_number is not None else ""
    )
    return (
        f"The value is on the forge already, {where}: the agent pushed it before the scan, and a rewrite of the "
        f"branch does not take the old commits off the forge. Rotate {secrets} first: give "
        + ("it" if len(names) == 1 else "each")
        + " a new value where it is issued, and in the secret service."
    )


def rewrite_on_the_forge(base: str) -> str:
    """How the builder takes a secret's value out of its branch on the forge, in its sandbox: from where the branch
    left the forge's `base`, so whatever the base gained since isn't undone. No editor: agents run git without a
    terminal, so no `rebase -i`."""
    return (
        "In your sandbox, rewrite the branch so that no commit holds the value, and refer to the secret by name "
        f"instead: `git fetch`, then `git reset --soft $(git merge-base origin/{base} HEAD)`, take the value out of "
        f"the files, commit again, check with `git log -p origin/{base}..` that the value is gone, and push the "
        "branch (`git push --force-with-lease`)"
    )


def _found(found: tuple[SecretFound, ...]) -> str:
    """Where commits hold secrets' values, by secret, commit and file: never the value."""
    places = [
        f"commit {f.commit} holds the value of {f.name} "
        + (f"in `{f.path}`" if f.path is not None else "in its message")
        for f in found
    ]
    named = "; ".join(places[:NAMED_SECRETS])
    return (
        f"{named}; and {len(places) - NAMED_SECRETS} more"
        if len(places) > NAMED_SECRETS
        else named
    )


def pull_body(task: TaskInfo, closes: int | None = None) -> str:
    """The task's summary, or else its description, then a line naming the task, and for a task made from an issue of
    the pull request's repository a line `Closes #N`: the forge closes the issue when the pull request merges. Nothing
    else."""
    text = (task.summary.text if task.summary is not None else task.description).strip()
    line = f"Task #{task.id}" + (f"\nCloses #{closes}" if closes is not None else "")
    return f"{text}\n\n{line}" if text else line


def _uncount(counts: dict[int, int], task_id: int) -> None:
    remaining = counts.get(task_id, 1) - 1
    if remaining:
        counts[task_id] = remaining
    else:
        counts.pop(task_id, None)


def _here(workflow: Workflow | None) -> str:
    """The label of the column that lands tasks on the workflow."""
    landing = workflow.landing if workflow else None
    return landing.label if landing else "the column that lands it"


def _branch(build: Run) -> str:
    """The branch a build worked on: what lands. `build_to_land` and `family_work` only give builds that have one."""
    assert build.branch is not None
    return build.branch


def nothing_landed(landing: TaskLanding | None) -> bool:
    """Whether the task landed with nothing to land: its branch had no commits ahead of its target, so its landing is
    landed with the target's head as both where it landed onto and what it landed. No status of its own: everything
    that waits for a task to land reads it as landed."""
    return (
        landing is not None
        and landing.status is LandingStatus.LANDED
        and landing.onto is not None
        and landing.onto == landing.commit
    )


def family_work(task: TaskInfo, sessions: Iterable[Run]) -> Run | None:
    """A parent's work to land when it has no build of its own: its family branch, where its subtasks landed, in the
    checkout its final reviewer opened, or the one landing opens on the branch to land it. None for a task without a
    family branch."""
    if (family := parent_family_branch(task)) is None:
        return None
    opened = next((r for r in sessions if r.branch == family and cut(r)), None)
    if opened is not None:
        return opened
    return Run(
        f"family-{task.id}",
        task.id,
        task.project_id,
        Role.BUILDS,
        AgentPreset(""),
        RunStatus.STOPPED,
        NEVER,
        "",
        "",
        branch=family,
        base=task.base,
        base_remote=task.base_remote,
    )


def parent_opened(parent: TaskInfo, sessions: Iterable[Run]) -> bool:
    """Whether a parent's agents opened its checkout on its family branch: its final reviewer, or its own build (a
    plain task that took its first subtask). Its subtasks land inside it while it stays open."""
    family = parent_family_branch(parent)
    return bool(family) and any(r.branch == family and cut(r) for r in sessions)


# When a family branch no agent opened was "built": before any landing or discard of it.
NEVER = datetime.min.replace(tzinfo=UTC)


def _family_parent(task: TaskInfo) -> bool:
    return parent_family_branch(task) is not None


def discarded(landing: TaskLanding | None, build: Run) -> bool:
    """Whether the build's work was thrown away. A build started since you discarded it has work of its own: one that
    started while its checkout was deleted got a new one once it was gone."""
    return (
        landing is not None
        and landing.status is LandingStatus.DISCARDED
        and build.started_at <= landing.started_at
    )

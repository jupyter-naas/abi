"""When the agent session of a run closes, and its sandbox with it.

A session is stopped between columns: its next round goes on in it, with its conversation. It closes for good only once
the work of its task is settled, or once its task is archived or deleted. `fate` is the whole rule:

| The task | The sandbox of its run |
|---|---|
| Archived or deleted | Goes |
| Landed, or discarded | Goes |
| Landed, by another build than the run's own, in another sandbox | Goes once a look finds nothing in it that is not on the forge |
| Nothing to land, in a project with a repository | Goes once a look finds nothing in it that is not on the forge |
| Nothing to land, as the project has no repository | Stays: it is the only copy |
| Landing failed, in conflict, turned off, or in progress | Stays |
| Not finished | Stays: its next round goes on in it |

Two cases need more than the landing's record. A build with no clone keeps its sandbox whatever the record says, but
for a discard: once its project names a repository, a Retry, a new landing or a landing turned off writes a record that
no longer says that the work was never on a branch. (An agent that builds nothing never has a clone when it works on no
branch, as in Scoping: the record alone decides. And a run that ended before its sandbox came has none to keep.) A
build stored before that was recorded (`builds.cloned`) is looked into, whatever landed since. And a landing that ended
before the task was built again says nothing of that new work: the sandbox goes only once a look finds none in it.

A person who has no role left in the workspace: their agent stops, and their keys, logins and git tokens leave the
sandbox. The sandbox itself goes by the same rule; a workspace admin can take its work over (`Closing.take_over`).
While that runs, nothing else here touches the sandboxes of the task: no check takes the credential of the push away,
no look starts, no session closes.

**A read error decides nothing.** `Closing` reads the task, its runs and its landing again under the engine's lock
before each close. A read that fails closes nothing, takes nothing away and gives nothing back: the next check tries
again. What the first read found has to be so still: a close that needed no look is not good for a task that needs one
now. A look that fails keeps the sandbox and says so (`Kept.UNREAD`). A session that a person linked by hand is
theirs: it never closes here."""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import shlex
from collections.abc import Awaitable, Callable, Iterable, Sequence
from datetime import UTC, datetime, timedelta

from naas_abi_core.services.work.runs.domain.builds import build_to_land, cloned
from naas_abi_core.services.work.runs.domain.models import (
    NO_REPOSITORY,
    Kept,
    KeysStay,
    LandingStatus,
    Look,
    PushUnsafe,
    Role,
    Run,
    RunError,
    SandboxUnread,
    SessionFailed,
    Taken,
    TakeOverRefused,
    Taker,
    TaskInfo,
    TaskLanding,
)
from naas_abi_core.services.work.runs.domain.service import RunService
from naas_abi_core.services.work.runs.ports import (
    LandingRepository,
    RunRepository,
    RunSandboxes,
    TaskSource,
)

log = logging.getLogger(__name__)

# A person and a workspace: whether they have a role there. It raises when it can't tell.
Member = Callable[[str], Awaitable[bool]]

# How long the answer "it holds work that is not on the forge" is good for, while its agent did not run since: a look
# starts a sandbox that is stopped.
LOOK_AGAIN = timedelta(hours=6)
# How long a sandbox that could not be looked into waits for the next look: twice as long each time.
UNREAD_AGAIN = (timedelta(minutes=1), timedelta(hours=1))
# A task that finishes is checked at once, then after these waits while something of it still has to close: its agents
# may end their turn first. After them, each sweep checks it.
SOON = (0.0, 5.0, 30.0, 120.0)
LEFT = "its person has no role in this workspace any more"
NOTHING = (
    "nothing"  # `Run.saved` of a sandbox that a take-over found with no work of its own
)
# How long a call waits for a look or a take-over: the work goes on after it, and the task's page follows it.
CALL_WAIT = 20.0
# How many agents of people who left are stopped at the same time.
ENDS_AT_ONCE = 8
TAKING = "Its work is being taken over already."
NONE_KEPT = (
    "#{task} has no sandbox of a person who left: there is nothing to take over."
)
CAME_BACK = "The person of this work has a role in this workspace again: it is theirs."
NOT_NOW = (
    "The sandbox can't be read now, so nothing was taken over: try again in a minute."
)
KEYS_STAY = (
    "The keys of the person who left are not all taken away, so nothing was taken over: {what}. ABI tries again by "
    "itself: take the work over once it did."
)
SAVED_ONLY = "Its work is saved, but the task could not be given to you: try again in a minute. The sandbox stays."
TAKEN_NOTE = "{name} took over the work of a person who left the workspace: {where}."
ON_BRANCH = "it is on `{branch}` at {commit}. The next run of a build starts from there"
IN_FILE = "its work folder is in the files of the task, as `{file}`"
IN_BUNDLE = (
    "it is in the files of the task, as `{file}`. Its sandbox was made before ABI could push from it safely, so it is "
    "not on `{branch}`. Get it in a clone of the repository with `git fetch {path} {branch}:{branch}`, and push it "
    "before the next run of a build"
)
ALL_THERE = "the forge has all of its last commit already, so there was nothing to save"
STAYS = " The old sandbox stays, as this could not be saved: {left}."


@dataclasses.dataclass(frozen=True)
class Fate:
    """Whether the sandbox of a run goes. `look`: only once a look finds no work in it. `why`: why it stays, until a
    look finds that."""

    goes: bool = False
    look: bool = False
    why: Kept | None = None


GOES = Fate(goes=True)
LOOK = Fate(look=True)
# The sandbox of a build with no clone is the only copy, whatever is in it: a look only finds whether there is one.
ONLY_COPY = Fate(look=True, why=Kept.ONLY_COPY)


def _stays(why: Kept) -> Fate:
    return Fate(why=why)


_UNSETTLED = {
    LandingStatus.LANDING: Kept.LANDING,
    LandingStatus.DISCARDING: Kept.LANDING,
    LandingStatus.FAILED: Kept.FAILED,
    LandingStatus.CONFLICT: Kept.CONFLICT,
    LandingStatus.NOT_LANDED: Kept.NOT_LANDED,
}


def fate(
    run: Run,
    task: TaskInfo | None,
    runs: Sequence[Run],
    landing: TaskLanding | None,
) -> Fate:
    """What becomes of the sandbox of `run` (see the module's table). `task`: None once deleted. `runs`: every run of
    the task, newest first. `landing`: the task's latest, None without one."""
    if task is None or task.archived or run.saved is not None:
        return GOES
    if not _finished(task):
        return _stays(Kept.IN_WORK)
    anew = landing is not None and _built_since(landing, runs)
    if landing is not None and landing.status is LandingStatus.DISCARDED:
        if not anew:
            return GOES
        landing = None  # the work made since is not discarded
    if run.cloned is False and (
        run.role is Role.BUILDS
        or (landing is not None and landing.nothing == NO_REPOSITORY)
    ):
        return ONLY_COPY
    if run.role is Role.BUILDS and not cloned(run):
        return LOOK  # nobody recorded whether it had a clone
    if landing is None:
        if build_to_land(runs) is None or not task.workflow.lands_in(task.stage):
            return LOOK
        return _stays(Kept.LANDING if task.lands else Kept.NOT_LANDED)
    if landing.status is not LandingStatus.LANDED:
        return _stays(_UNSETTLED[landing.status])
    if landing.nothing is not None or landing.onto == landing.commit:
        return LOOK
    # A task lands once: what was built after that lands no more. And the work of a person who left may have gone on
    # without them, in a new build: theirs is what an admin takes over.
    if anew or run.left_at is not None:
        return LOOK
    return LOOK if _another_build(run, runs) else GOES


def _ended(run: Run) -> bool:
    """Whether nothing of its person, who left, acts in the run's sandbox any more."""
    return run.left_at is not None and run.stripped and not run.live


def _finished(task: TaskInfo) -> bool:
    """In the column that lands, or in the last one of a workflow that never lands."""
    if task.workflow.landing is not None:
        return task.workflow.lands_in(task.stage)
    columns = task.workflow.columns
    return bool(columns) and columns[-1].id == task.stage


def _built_since(landing: TaskLanding, runs: Iterable[Run]) -> bool:
    """Whether a build worked on the task after this landing ended: it says nothing of that work."""
    end = landing.ended_at
    return end is not None and any(
        r.role is Role.BUILDS and r.session_id and (r.asked_at or r.started_at) > end
        for r in runs
    )


def _another_build(run: Run, runs: Sequence[Run]) -> bool:
    """Whether the run is a build in another sandbox than the one whose work landed: the task went on in a new session,
    from what was pushed, so the landing says nothing of what this one did not push."""
    lands = build_to_land(runs)
    return run.role is Role.BUILDS and (
        lands is None or run.session_id != lands.session_id
    )


@dataclasses.dataclass(frozen=True)
class KeptSandbox:
    """A sandbox that stays after its task finished, or after its person left, as the task page shows it. `why`:
    None while nobody looked yet. `only_copy`: whether it holds work that is nowhere else; None when that is not
    known. `taking`: its work is being taken over now. `refused`: why the last take-over did not end."""

    run: Run
    why: Kept | None
    left: bool
    only_copy: bool | None = None
    taking: bool = False
    refused: str | None = None


@dataclasses.dataclass(frozen=True)
class TakeOver:
    """A take-over that ended: the run whose work was saved, and where: a commit on its branch, or a file of the
    task. `left`: what stays only in the old sandbox, in a few words each."""

    run: Run
    commit: str | None
    file: str | None
    left: tuple[str, ...]


class Closing:
    """Closes the sessions of a workspace's runs by `fate`, watches the people who left, and lets an admin take their
    work over. `sandboxes`: None on an engine with no sandboxes, where nothing can be looked into: what needs a look
    then stays. `member`: whether a person has a role in the workspace; None where nobody can tell: nobody is then
    found to have left."""

    def __init__(
        self,
        engine: RunService,
        tasks: TaskSource,
        runs: RunRepository,
        landings: LandingRepository | None,
        sandboxes: RunSandboxes | None,
        member: Member | None,
        hand_over: Callable[[int, str], Awaitable[object]],
        add_file: Callable[[int, str, bytes], Awaitable[str]],
        archive_limit: int,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        soon: Sequence[float] = SOON,
        look_again: timedelta = LOOK_AGAIN,
        call_wait: float = CALL_WAIT,
    ) -> None:
        self._engine = engine
        self._tasks = tasks
        self._runs = runs
        self._landings = landings
        self._sandboxes = sandboxes
        self._member = member
        self._hand_over = hand_over
        self._add_file = add_file
        self._archive_limit = archive_limit
        self._clock = clock
        self._soon = tuple(soon)
        self._look_again = look_again
        self._call_wait = call_wait
        # The runs whose sandbox holds work: when it was last looked into, and when its agent had ended then.
        self._looked: dict[str, tuple[datetime, datetime | None]] = {}
        # The runs whose sandbox was not read: when, how long to wait then, and when its agent had ended.
        self._unread: dict[str, tuple[datetime, timedelta, datetime | None]] = {}
        self._pending: dict[int, asyncio.Task[None]] = {}
        self._sweeping: asyncio.Task[None] | None = None
        # The checks that run now (tests and shutdown wait for them), not those that wait to try again.
        self._busy: set[object] = set()
        # The agents of people who left that are being ended, by run, a few at once.
        self._ending: dict[str, asyncio.Task[bool]] = {}
        self._ends = asyncio.Semaphore(ENDS_AT_ONCE)
        # The take-overs that run, by task, and why the last one of a task did not end.
        self._taking: dict[int, asyncio.Task[TakeOver]] = {}
        self._refused: dict[str, str] = {}  # by run, when the store did not take it
        # By run: the credential that could not be taken away.
        self._stay: dict[str, str] = {}
        self._looking: set[asyncio.Task[Look | None]] = set()

    # Once a task is settled

    def task_settled(self, task_id: int) -> None:
        """The task finished, landed, was discarded, archived or deleted: what can close closes now, in the
        background."""
        if (waits := self._pending.get(task_id)) is not None:
            waits.cancel()  # this one starts at once
        check = object()
        self._busy.add(check)
        job = asyncio.ensure_future(self._settle_soon(task_id, check))
        self._pending[task_id] = job

        def over(done: asyncio.Task[None]) -> None:
            self._busy.discard(check)  # also when it was cancelled before it started
            if self._pending.get(task_id) is done:
                del self._pending[task_id]

        job.add_done_callback(over)

    async def _settle_soon(self, task_id: int, check: object) -> None:
        for wait in self._soon:
            if wait:
                self._busy.discard(check)
                await asyncio.sleep(wait)
                self._busy.add(check)
            try:
                if await self.settle_task(task_id):
                    return
            except Exception:
                log.exception("the sessions of #%s were not closed", task_id)

    def sweep(self, project_ids: Iterable[int]) -> None:
        """Checks each project in the background, one at a time: what an event, a restart or an earlier failure left,
        and the tasks settled before their sessions closed at all. Nothing while the last sweep still runs."""
        if self._sweeping is not None and not self._sweeping.done():
            return
        self._sweeping = asyncio.ensure_future(self._sweep(list(project_ids)))
        self._busy.add(self._sweeping)
        self._sweeping.add_done_callback(self._busy.discard)

    async def _sweep(self, project_ids: Sequence[int]) -> None:
        for project_id in project_ids:
            try:
                await self.settle(project_id)
            except Exception:
                log.exception("the sessions of project %s were not read", project_id)

    async def settled(self) -> None:
        """Waits for the checks that run now (tests, shutdown), not for those that wait to try again."""
        while self._busy:
            await asyncio.sleep(0.01)

    def stop(self) -> None:
        """The host stops: the checks end. The next sweep, there or here, does them."""
        jobs = (*self._pending.values(), *self._taking.values(), *self._looking)
        ends = (*self._ending.values(), *filter(None, (self._sweeping,)))
        for job in (*jobs, *ends):
            job.cancel()

    async def settle(self, project_id: int) -> bool:
        """`settle_task` for each task of the project with a session that is not closed. Whether nothing is left that
        goes now."""
        done = True
        runs = await self._runs.of_project(project_id)
        for task_id in sorted({r.task_id for r in runs if r.closes}):
            try:
                done = await self.settle_task(task_id) and done
            except Exception:
                log.exception("the sessions of #%s were not closed", task_id)
                done = False
        return done

    async def settle_task(self, task_id: int) -> bool:
        """Whether nothing of the task still has to close now: what stays by the rule has not to."""
        done = True
        for run in await self._runs.of_task(task_id):
            if run.closes and not await self._settle_run(run.id, task_id):
                done = False
        return done

    async def _settle_run(self, run_id: str, task_id: int) -> bool:
        if task_id in self._taking:
            return False  # its end settles the task
        read = await self._read(run_id, task_id)
        if read is None:
            return True
        run, what = read
        if what.goes:
            return await self._close(run, task_id, None)
        if what.why is Kept.ONLY_COPY:
            there = await self._there(run)
            if there is not False:
                return there is True  # not read: again soon
        elif what.look:
            found = await self._look(run)
            if found is not True:
                return found is False  # not read: again soon
        else:
            return True
        return await self._close(run, task_id, what)

    async def _read(self, run_id: str, task_id: int) -> tuple[Run, Fate] | None:
        """The run and what becomes of its sandbox, all read now. None when there is nothing to close. A read that
        fails raises."""
        try:
            task = await self._tasks.task(task_id)
        except LookupError:
            task = None
        runs = await self._runs.of_task(task_id)
        run = next((r for r in runs if r.id == run_id), None)
        if run is None or not run.closes:
            return None
        landing = await self._landings.get(task_id) if self._landings else None
        return run, fate(run, task, runs, landing)

    async def _look(self, run: Run) -> bool | None:
        """Whether nothing in the run's sandbox is only there: True, it can go; False, it holds work; None, nobody can
        tell now. An agent at work there could still change it: not now."""
        assert run.session_id is not None
        if run.live:
            return None
        if run.kept in (Kept.UNPUSHED, Kept.ONLY_COPY):
            at, end = self._looked.get(run.id, (None, None))
            if (
                at is not None
                and end == run.ended_at
                and self._clock() - at < self._look_again
            ):
                return False
        tried, wait, end = self._unread.get(run.id, (None, UNREAD_AGAIN[0], None))
        if tried is None or end != run.ended_at:
            wait = UNREAD_AGAIN[0]
        elif self._clock() - tried < wait:
            return None
        else:
            wait = min(wait * 2, UNREAD_AGAIN[1])
        found = await self.look(run)
        kept = None
        if found is None:
            kept = Kept.UNREAD
        elif found.work:
            kept = Kept.UNPUSHED if found.clone else Kept.ONLY_COPY
        await self._engine.note_kept(run.id, kept)
        if found is None:
            self._unread[run.id] = self._clock(), wait, run.ended_at
            return None
        self._unread.pop(run.id, None)
        if found.work:
            self._looked[run.id] = self._clock(), run.ended_at
        return not found.work

    async def _there(self, run: Run) -> bool | None:
        """Whether the run has a sandbox; None when nobody can tell now."""
        if self._sandboxes is None or run.session_id is None:
            return None
        try:
            return await self._sandboxes.exists(run.session_id)
        except SandboxUnread as unread:
            log.info("the sandbox of %s was not read: %s", run.id, unread)
            return None

    async def look(self, run: Run) -> Look | None:
        """What the run's sandbox holds that is not on the forge, read now; None when it can't be read."""
        if self._sandboxes is None or run.session_id is None:
            return None
        try:
            return await self._sandboxes.look(run.session_id)
        except SandboxUnread as unread:
            log.info("the sandbox of %s was not read: %s", run.id, unread)
            return None

    async def _close(self, run: Run, task_id: int, looked: Fate | None) -> bool:
        """`looked`: the fate that the look into the sandbox answered; None when it goes with no look."""
        again_soon = False

        async def still() -> bool:
            """Under the engine's lock, so that no resume of the run starts meanwhile: is it still to close? A look is
            good only for what it answered, and only while the agent did not run since."""
            nonlocal again_soon
            if task_id in self._taking:
                again_soon = True
                return False
            again = await self._read(run.id, task_id)
            if again is None:
                return False
            now, what = again
            if what.goes or (what == looked and now.ended_at == run.ended_at):
                return True
            again_soon = what.look
            return False

        try:
            closed = await self._engine.close_session(run.id, still)
        except SessionFailed as failed:
            log.warning("the session of %s was not closed: %s", run.id, failed)
            return False
        if closed and not again_soon:
            self._looked.pop(run.id, None)
            self._unread.pop(run.id, None)
        return closed and not again_soon

    # The people who left

    async def check_people(self, project_ids: Iterable[int]) -> None:
        """Each person of a run whose session is not closed: one with no role left in the workspace has their agent
        stopped and their keys taken away, until none is left; one who came back has their runs back, once that is done. A role that is
        not read changes nothing. Each run ends by itself, so that one that takes long holds up no other person, nor
        the next check; what becomes of its sandbox is settled after, in the background."""
        if self._member is None:
            return
        roles: dict[str, bool | None] = {}
        ends: set[asyncio.Task[bool]] = set()
        for project_id in project_ids:
            try:
                runs = await self._runs.of_project(project_id)
            except Exception:
                log.exception("the people of project %s were not checked", project_id)
                continue
            for run in runs:
                if not run.closes:
                    continue
                person = run.person or await self._person_of(run)
                if person is None:
                    continue
                if person not in roles:
                    roles[person] = await self._has_role(person)
                has_role = roles[person]
                if has_role is None or run.task_id in self._taking:
                    continue  # a take-over ends the run itself, and takes away what it lent
                if not has_role:
                    if run.id not in self._ending and not _ended(run):
                        ends.add(self._end_soon(run))
                elif run.left_at is not None and run.id not in self._ending:
                    if self._may_hold(run):
                        ends.add(self._end_soon(run))  # given back by the next check
                        continue
                    try:
                        await self._engine.person_back(run.id)
                    except Exception:
                        log.exception("the run %s was not given back", run.id)
        if ends:
            await asyncio.wait(ends, timeout=self._call_wait)

    def _may_hold(self, run: Run) -> bool:
        """Whether the sandbox of a person who left can hold a credential still: theirs, or the one of a take-over that
        ABI did not end."""
        return (
            not run.stripped
            and run.session_id is not None
            and self._sandboxes is not None
        )

    async def _person_of(self, run: Run) -> str | None:
        """The owner of the session of a run stored before it named its person; None when it can't be read."""
        if self._sandboxes is None or run.session_id is None:
            return None
        try:
            person = await self._sandboxes.owner(run.session_id)
            await self._engine.name_person(run.id, person)
        except (SandboxUnread, RunError) as unread:
            log.info("the person of %s was not read: %s", run.id, unread)
            return None
        return person

    async def _has_role(self, person: str) -> bool | None:
        assert self._member is not None
        try:
            return await self._member(person)
        except Exception:
            log.exception("the role of %s was not read", person)
            return None

    def _end_soon(self, run: Run) -> asyncio.Task[bool]:
        async def end() -> bool:
            try:
                async with self._ends:
                    ended = await self._end_for(run)
            except Exception:
                log.exception("the run %s of a person who left was not ended", run.id)
                return False
            if ended:
                self.task_settled(run.task_id)
            return ended

        job = asyncio.ensure_future(end())
        self._ending[run.id] = job
        self._busy.add(job)

        def over(done: asyncio.Task[bool]) -> None:
            self._busy.discard(done)
            del self._ending[run.id]

        job.add_done_callback(over)
        return job

    async def _end_for(self, run: Run) -> bool:
        """Whether nothing of the person who left acts there any more: their agent is stopped, and their keys, logins
        and git tokens are gone."""
        if run.left_at is None:
            log.info("%s stops: %s", run.id, LEFT)
            run = await self._engine.person_left(run.id)
        if run.live and not await self._engine.stop_for_good(run.id, LEFT):
            return False
        return run.stripped or await self._strip(run)

    async def _strip(self, run: Run) -> bool:
        if self._sandboxes is None or run.session_id is None:
            return False
        try:
            await self._sandboxes.strip(run.session_id)
        except SandboxUnread as unread:
            if isinstance(unread, KeysStay):
                self._stay[run.id] = str(unread)
            log.warning("%s still holds keys: %s", run.id, unread)
            return False
        self._stay.pop(run.id, None)
        await self._engine.stripped(run.id)
        return True

    # What the task page shows

    async def kept(self, task_id: int, look: bool = False) -> list[KeptSandbox]:
        """The sandboxes of the task that stay after it finished, or whose person left. `look`: every sandbox of the
        task instead, looked into now: what goes with the task when it is archived or deleted."""
        task = await self._tasks.task(task_id)
        runs = await self._runs.of_task(task_id)
        landing = await self._landings.get(task_id) if self._landings else None
        found: list[KeptSandbox] = []
        for run in runs:
            if not run.closes or run.saved is not None:
                continue
            what = fate(run, task, runs, landing)
            left = run.left_at is not None
            stays = KeptSandbox(
                run,
                what.why or run.kept,
                left,
                taking=left and task_id in self._taking,
                refused=run.not_taken or self._refused.get(run.id) if left else None,
            )
            if look:
                found.append(stays)
            elif what.goes or (what.why is Kept.IN_WORK and not left):
                continue
            elif what.why is not None or run.kept is not None or left:
                # With neither, nothing says yet that it stays: it is about to be looked into.
                found.append(stays)
        if not look:
            return found

        async def only_copy(kept: KeptSandbox) -> KeptSandbox:
            known = True if kept.why is Kept.ONLY_COPY else None
            if task_id in self._taking:
                return dataclasses.replace(kept, only_copy=known)
            # A sandbox that takes long to start is looked into all the same, and stops again: only the answer is late.
            job = asyncio.ensure_future(self.look(kept.run))
            self._looking.add(job)
            job.add_done_callback(self._looking.discard)
            done, _ = await asyncio.wait({job}, timeout=self._call_wait)
            seen = job.result() if done else None
            return dataclasses.replace(
                kept, only_copy=known if seen is None else bool(seen.work)
            )

        return list(await asyncio.gather(*map(only_copy, found)))

    # Taking work over

    async def take_over(self, task_id: int, taker: Taker) -> TakeOver | None:
        """The work of the task's newest build whose person left becomes the taker's: saved on its branch at the
        forge, or, with no clone, in the files of the task; then the task is theirs, and the old sandbox goes. Nothing
        of the person goes along: no chat, no login, no session. None when it still runs after `call_wait`: `kept`
        follows it. Raises TakeOverRefused; the sandbox then stays as it is."""
        if self._sandboxes is None or self._member is None:
            raise TakeOverRefused(NOT_NOW)
        if task_id in self._taking:
            raise TakeOverRefused(TAKING)
        job = asyncio.ensure_future(
            self._take_over(task_id, taker, self._sandboxes, self._member)
        )
        self._taking[task_id] = job

        def over(done: asyncio.Task[TakeOver]) -> None:
            if self._taking.get(task_id) is done:
                del self._taking[task_id]
            if not done.cancelled():
                done.exception()  # the caller, or the run, says it
                self.task_settled(task_id)  # what waited for its end

        job.add_done_callback(over)
        done, _ = await asyncio.wait({job}, timeout=self._call_wait)
        return job.result() if done else None

    async def _take_over(
        self, task_id: int, taker: Taker, sandboxes: RunSandboxes, member: Member
    ) -> TakeOver:
        left = [
            r
            for r in await self._runs.of_task(task_id)
            if r.closes and r.left_at is not None and r.saved is None
        ]
        run = next((r for r in left if r.role is Role.BUILDS), next(iter(left), None))
        if run is None or run.session_id is None or run.person is None:
            raise TakeOverRefused(NONE_KEPT.format(task=task_id))
        if ends := [self._ending[r.id] for r in left if r.id in self._ending]:
            # A check that takes the keys away would take the credential of the push too.
            await asyncio.wait(ends)
            run = await self._runs.get(run.id) or run
        self._refused.pop(run.id, None)
        await self._engine.not_taken(run.id, None)
        try:
            return await self._take(task_id, taker, run, left, sandboxes, member)
        except TakeOverRefused as refusal:
            # The page that reads the refusal can ask again.
            self._taking.pop(task_id, None)
            try:
                await self._engine.not_taken(run.id, str(refusal))
            except Exception:
                log.exception("could not record why #%s was not taken over", task_id)
                self._refused[run.id] = str(refusal)
            raise

    async def _take(
        self,
        task_id: int,
        taker: Taker,
        run: Run,
        left: Sequence[Run],
        sandboxes: RunSandboxes,
        member: Member,
    ) -> TakeOver:
        assert run.session_id is not None and run.person is not None
        try:
            if await member(run.person):
                raise TakeOverRefused(CAME_BACK)
            self._stay.pop(run.id, None)
            if not await self._end_for(run):
                what = self._stay.pop(run.id, None)
                raise TakeOverRefused(KEYS_STAY.format(what=what) if what else NOT_NOW)
            taken: Taken | None = None
            bundled = False
            if run.branch is not None and cloned(run):
                # The save lends the sandbox a credential of the taker: should this process end meanwhile, the next
                # check of the people takes it away.
                await self._engine.to_strip(run.id)
                try:
                    taken = await sandboxes.save_on_branch(
                        run.session_id,
                        run.branch,
                        taker,
                        f"Save the work of task {task_id}",
                    )
                except PushUnsafe:
                    # A file needs no credential.
                    bundled = True
                finally:
                    await self._strip(run)
                if taken is None:
                    taken = await sandboxes.save_as_bundle(
                        run.session_id,
                        run.branch,
                        [run.base] if run.base else [],
                        taker,
                        f"Save the work of task {task_id}",
                        run.left_at or self._clock(),
                        self._archive_limit,
                    )
            else:
                taken = await sandboxes.save_as_archive(
                    run.session_id, self._archive_limit
                )
            file = None
            if taken.archive is not None:
                file = await self._add_file(
                    task_id,
                    f"task-{task_id}-work.{'bundle' if bundled else 'tar.gz'}",
                    taken.archive,
                )
        except TakeOverRefused:
            raise
        except ValueError as refused:  # the files of the task are full
            raise TakeOverRefused(str(refused)) from refused
        except Exception as error:
            log.warning("#%s was not taken over", task_id, exc_info=True)
            raise TakeOverRefused(NOT_NOW) from error
        try:
            await self._hand_over(task_id, taker.person)
            # Saved, and read back: nothing is only in the old sandbox any more. One that holds more stays.
            if not taken.left:
                await self._engine.work_saved(run.id, file or taken.commit or NOTHING)
        except Exception as error:
            log.warning("#%s was saved and not handed over", task_id, exc_info=True)
            raise TakeOverRefused(SAVED_ONLY) from error
        for other in left:
            if other.id != run.id and not other.live:
                seen = await self.look(other)
                if seen is not None and not seen.work:
                    try:
                        await self._engine.work_saved(other.id, NOTHING)
                    except Exception:
                        log.exception("%s was not recorded as empty", other.id)
        if taken.commit is not None:
            where = ON_BRANCH.format(branch=run.branch, commit=taken.commit[:12])
        elif file is None:
            where = ALL_THERE
        elif bundled:
            where = IN_BUNDLE.format(
                file=file, path=shlex.quote(file), branch=run.branch
            )
        else:
            where = IN_FILE.format(file=file)
        note = TAKEN_NOTE.format(name=taker.name, where=where)
        if taken.left:
            note += STAYS.format(left=", ".join(taken.left))
        self._taking.pop(task_id, None)  # the page that hears of the note reads the end
        try:
            await self._tasks.add_note(task_id, note)
        except Exception:
            log.exception("could not note that #%s was taken over", task_id)
        return TakeOver(run, taken.commit, file, taken.left)

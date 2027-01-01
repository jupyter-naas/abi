"""Opens a task's pull request when it enters the column that opens one, keeps it as its forge says, and acts on what
the forge's hands did to it."""

import asyncio
import dataclasses
import logging
from collections.abc import Callable, Coroutine, Iterable
from datetime import UTC, datetime
from typing import Any

from naas_abi_core.services.work.runs.domain.builds import (
    build_to_land,
    builders,
    cloned,
    has_no_clone,
    lands_on_new_branch,
    no_clone,
    parent_family_branch,
)
from naas_abi_core.services.work.runs.domain.landing import (
    _found,
    family_work,
    on_the_forge,
    pull_body,
    rewrite_on_the_forge,
)
from naas_abi_core.services.work.runs.domain.models import (
    By,
    ForgeInfo,
    GitRefused,
    HeadNotReviewed,
    LandingFailed,
    LandingStatus,
    NothingToLand,
    ProjectInfo,
    PullFailed,
    PullGone,
    PullRequestChanged,
    PullRequestRecord,
    PullState,
    PullStatus,
    PullUnreachable,
    PushSpec,
    Run,
    RunRefused,
    SandboxUnreachable,
    SecretFound,
    SecretsInPush,
    SessionState,
    TaskInfo,
    pushed_since,
)
from naas_abi_core.services.work.runs.ports import (
    Forges,
    LandingRepository,
    Lands,
    ProjectSource,
    PullRequestRepository,
    RunRepository,
    Runs,
    TaskIssues,
    TaskSource,
)

log = logging.getLogger(__name__)

REFRESH_EVERY = 30.0  # seconds between two reads of each open pull request
NOT_READ = "Couldn't read it from the forge: "
STILL_CONFLICTS = "PR #{number} still conflicts with {base} at the commit its builder was sent back for: rebase it, or send it back by hand."
# A pull request whose base was changed on the forge is refused, never followed or undone.
BASE_MOVED = "PR #{number} now merges into {now}, not {base}. Set its base back on the forge, or change the task's branch, then Retry."
MERGED_ELSEWHERE = (
    "PR #{number} was merged on the forge into {now}, not {base}, so the work service left the project's branches and "
    "the task's checkout alone. Change the task's branch, or turn its landing off and discard it."
)
UNANSWERED = "The task's sandbox did not answer. Retry once it does."
RECORD_LOST = "The task's pull request record was saved elsewhere meanwhile: look again, then retry."


class PullRequestService:
    """A task entering the column of its workflow flagged "Opens a pull request" (QA, on Standard) has its branch pushed
    and a pull request opened on its project's forge, or the open one updated. A pull request is the task's own, from
    its branch (a parent's family branch) into its target; a new-branch task pushes its work as the new branch and opens
    it into the branch it was made from.

    Only a top-level task built on a branch of its own, with landing on, on a project that names its repository and has
    pull requests on, gets one; for the others the reason is kept ("Subtasks land on their family branch: no pull
    request."). The agent pushed its branch from its sandbox: the push (`Lands.push`) reads its head on the forge, and
    nothing is opened before the secret scan has passed over what the branch adds to its target: a value found sends
    the task back to its builder, as landing does. A branch the agent pushed again after a send-back updates the same
    pull request. Its title is the task's, its body the task's summary (or else its description) and a line naming the
    task.

    Each forge call is the caller's (the `Forges` adapter takes its `CallContext`): no token passes here. A failure (no
    access, the forge's refusal) keeps the task in the column with the reason on its record; `open` retries. Every 30
    seconds the open pull requests are read, project by project, so their
    state and checks follow the forge, merged or closed by hand included. Nothing here moves a task on a check. A pull
    request a read finds merged by hand moves its task from the column that opens it to the one that lands, which
    finishes its landing; anywhere else, the task stays with a note and a hold (see `_merged`).

    A pull request that conflicts with its base sends its task back to its builder, in the column that opens pull
    requests (see `_conflicting`): two refreshes in a row must read it conflicting at the same head commit, since a
    forge works it out again after a push. Only a top-level task with landing on that lands through it, not archived or
    held, and not while one of its agent sessions is mid-turn: the next refresh tries again. Once per head commit
    (`conflict_head`): the same head conflicting when the task comes back gets one note and the reason, not another
    send-back.

    A task's record is one document of its project, saved by CAS on the version it was read at: a save another process
    made meanwhile is refused and logged, and the next read puts it right."""

    def __init__(
        self,
        tasks: TaskSource,
        projects: ProjectSource,
        lander: Lands,
        runs: RunRepository,
        pulls: PullRequestRepository,
        forges: Forges,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        refresh_every: float = REFRESH_EVERY,
        issues: TaskIssues | None = None,
        landings: LandingRepository | None = None,
        sessions: Runs | None = None,
    ) -> None:
        """`issues` says which issue a task was made from: its pull request closes it. `landings`: each task's latest
        landing, so a pull request closed because its work was discarded is never reopened; without it, no task's work
        was discarded. `sessions` says whether an agent session is mid-turn: without it, none is."""
        self._tasks = tasks
        self._projects = projects
        self._lander = lander
        self._runs = runs
        self._pulls = pulls
        self._forges = forges
        self._clock = clock
        self._refresh_every = refresh_every
        self._issues = issues
        self._landings = landings
        self._sessions = sessions
        self._listeners: list[Callable[[], None]] = []
        self._pending: set[asyncio.Task[Any]] = set()
        self._locks: dict[int, asyncio.Lock] = {}
        self._opening: set[int] = (
            set()
        )  # tasks whose branch is being pushed or whose pull request is being opened now
        self._refreshing: asyncio.Task[None] | None = None
        # In memory (a restart takes one more read): each task's last read that saw its pull request conflicting, as
        # (number, head commit, stage, stage_since); where the task was last told about a conflict with no send-back,
        # as (head commit, stage, stage_since); and where the log last said a conflict waits for a working agent.
        self._conflicts: dict[int, tuple[Any, ...]] = {}
        self._told: dict[int, tuple[Any, ...]] = {}
        self._waiting: dict[int, tuple[Any, ...]] = {}

    def on_change(self, listener: Callable[[], None]) -> None:
        self._listeners.append(listener)

    async def pull_request(self, task_id: int) -> PullRequestRecord | None:
        return await self._pulls.get(task_id)

    def opening(self, task_id: int) -> bool:
        """Whether the task's branch is being pushed, or its pull request opened or updated, right now."""
        return task_id in self._opening

    async def settled(self) -> None:
        """Waits for what is in flight (tests, shutdown)."""
        while pending := [task for task in self._pending if not task.done()]:
            await asyncio.gather(*pending, return_exceptions=True)

    def task_moved(self, task_id: int, stage: str, previous: str) -> None:
        """Entering the column that opens the pull request opens or updates it."""
        if stage != previous:
            self._spawn(self._moved(task_id, stage))

    def task_deleted(self, task_id: int) -> None:
        self._spawn(self._forget(task_id))

    async def open(self, task_id: int) -> PullRequestRecord | None:
        """Pushes the task's branch and opens its pull request, or updates it, and waits for it. What came of it is on
        its record (the reason when it failed or there is none); None for a project without a forge. A re-open keeps
        the head that was reviewed: a branch at another head fails the record with the reason, and nothing is opened
        or updated (only entering the column again reviews another head). Raises RunRefused
        when the task can't have one now, LookupError for an unknown task."""
        async with self._lock(task_id):
            return await self._open(await self._openable(task_id))

    async def retry(self, task_id: int) -> PullRequestRecord | None:
        """`open` in the background: it answers at once with what the task has now. Raises RunRefused and LookupError
        at once."""
        task = await self._openable(task_id)
        self._spawn(self._retried(task_id))
        self._opening.add(task.id)
        self._changed()
        return await self._pulls.get(task_id)

    async def _openable(self, task_id: int) -> TaskInfo:
        task = await self._tasks.task(task_id)
        if task.archived:
            raise RunRefused("This task is archived: unarchive it first.")
        if not task.workflow.opens_pull_request_in(task.stage):
            raise RunRefused(
                f"Move the task to {_opening(task)} to open its pull request."
            )
        return task

    async def _retried(self, task_id: int) -> None:
        try:
            async with self._lock(task_id):
                await self._open(await self._openable(task_id))
        except (RunRefused, LookupError):
            pass  # it moved or went meanwhile
        except Exception:
            log.exception("could not open the pull request of #%s", task_id)
        finally:
            self._opening.discard(task_id)
            self._changed()

    async def start(self) -> None:
        """Reads the open pull requests now, then every 30 seconds."""
        if self._refreshing is None:
            self._refreshing = asyncio.create_task(self._keep_refreshing())

    async def stop(self) -> None:
        if self._refreshing is not None:
            self._refreshing.cancel()
            await asyncio.gather(self._refreshing, return_exceptions=True)
            self._refreshing = None

    async def refresh(self) -> None:
        """Reads each open pull request, project by project, and keeps what changed. Merged or closed ones are no
        longer read. Projects are read side by side, a project's pull requests one after another: one whose forge
        hangs holds up only its own."""
        await asyncio.gather(
            *(
                self._refresh_project(project_id)
                for project_id in await self._tasks.project_ids()
            )
        )

    async def _refresh_project(self, project_id: int) -> None:
        try:
            records = await self._pulls.open_of_project(project_id)
        except Exception:
            log.exception(
                "could not read the open pull requests of project %s", project_id
            )
            return
        for record in records:
            try:
                await self._read(record.task_id)
            except Exception:
                log.exception("could not read the pull request of #%s", record.task_id)

    # Entering the column

    async def _moved(self, task_id: int, stage: str) -> None:
        try:
            async with self._lock(task_id):
                task = await self._tasks.task(task_id)
                if (
                    task.stage == stage
                    and not task.archived
                    and task.workflow.opens_pull_request_in(stage)
                ):
                    await self._open(task, review=True)
        except LookupError:
            return  # deleted meanwhile
        except Exception:
            log.exception("could not open the pull request of #%s", task_id)

    async def open_for_landing(
        self, task: TaskInfo, approved: str | LandingFailed | None
    ) -> PullRequestRecord | None:
        """Done's first step on a project with pull requests: pushes the task's branch again when it moved since the
        last push, and opens the pull request, or updates it, as entering the column does. The task's checkout must
        hold nothing uncommitted. Raises GitRefused when git or the remote refused the push and SecretsInPush when a
        commit holds the value of a secret: both are the landing's, which sends the task back or starts its agent.
        Raises NothingToLand when the branch has no commits ahead of its target: nothing was pushed, and the landing
        finishes without a merge. Raises HeadNotReviewed, before NothingToLand, when the record has a pull request or
        a head that was reviewed (the one its pull request was opened or updated at in the column that opens it, kept
        when opening it failed there) and the branch's head is not that head, or there is no such head: nothing is
        published, and the record keeps it. With no review started, raises LandingFailed, before NothingToLand too, when
        the branch's head is not `approved` (the head its landing was approved at), or is that failure (it was not
        read): nothing is published, and the record keeps no head, so a person's Retry can take the new one. Anything
        else is on the record (`failed`, with the reason); a record with
        no number has no pull request to merge."""
        async with self._lock(task.id):
            return await self._open(task, landing=True, approved=approved)

    async def rebase(self, task_ids: Iterable[int], new: str) -> None:
        """The tasks' work lands on `new` now (a change of the task's branch): an open pull request of theirs moves onto
        `new` on the forge, and its record says so. A pull request the forge doesn't move keeps the reason on its
        record, and the next push moves it (`_one_pull`). Logged, never raised: the change of branch stands."""
        for task_id in task_ids:
            async with self._lock(task_id):
                record = await self._pulls.get(task_id)
                if (
                    record is None
                    or record.number is None
                    or record.forge is None
                    or record.state is not PullState.OPEN
                    or record.opened_base == new
                ):
                    continue
                try:
                    await self._forges.set_base(record.forge, record.number, new)
                except PullGone:
                    continue  # the refresh finds it gone
                except PullFailed as failure:
                    log.info(
                        "PR #%s of #%s did not move onto %s: %s",
                        record.number,
                        task_id,
                        new,
                        failure,
                    )
                    reason = f"PR #{record.number} still merges into {record.opened_base}: {failure} The next push moves it."
                    await self._store(
                        dataclasses.replace(
                            record, reason=reason, updated_at=self._clock()
                        )
                    )
                    continue
                await self._store(
                    dataclasses.replace(
                        record,
                        base=new,
                        opened_base=new,
                        moved_on_forge=False,
                        updated_at=self._clock(),
                    )
                )

    async def note(self, task_id: int, reason: str) -> PullRequestRecord | None:
        """Says something about the task's pull request on its record, as the reason it shows: None, and nothing
        written, for a task with no pull request. Raises RunRefused when the record was saved elsewhere meanwhile."""
        async with self._lock(task_id):
            record = await self._pulls.get(task_id)
            if record is None or record.number is None:
                return None
            return await self._save(
                dataclasses.replace(record, reason=reason, updated_at=self._clock())
            )

    async def read_for_landing(
        self, task: TaskInfo, project: ProjectInfo, record: PullRequestRecord
    ) -> PullStatus:
        """The task's pull request as its forge says now; the record keeps what it read. Raises PullGone,
        PullUnreachable and PullFailed."""
        assert record.number is not None and record.forge is not None
        status = await self._forges.pull_request(record.forge, record.number)
        async with self._lock(task.id):
            latest = await self._pulls.get(task.id)
            if (
                latest is not None
                and latest.number == record.number
                and (
                    latest.state is PullState.OPEN or status.state is not PullState.OPEN
                )
            ):  # a read that says open never reopens what a merge or the refresh already ended
                await self._keep(latest, status)
        return status

    async def _keep(
        self, latest: PullRequestRecord, status: PullStatus, base: str | None = None
    ) -> None:
        """Keeps what the forge said; the board is told only when it differs from what the record held. `base`: the
        branch the task lands on, when known."""
        now = self._clock()
        read = _read_as(latest, status, now, base)
        if read == dataclasses.replace(latest, read_at=now, updated_at=now):
            await self._write(
                dataclasses.replace(read, updated_at=latest.updated_at), tell=False
            )
        else:
            await self._store(read)

    async def merge_for_landing(
        self,
        task: TaskInfo,
        project: ProjectInfo,
        record: PullRequestRecord,
        commit: str,
        base: str,
    ) -> PullStatus:
        """Merges the task's pull request into `base`, pinned to `commit`, then reads what the forge made of it: the record keeps
        the state. Raises PullHeadChanged, PullConflict, PullChecksFailed, PullGone, PullUnreachable and PullFailed with
        the forge's reason."""
        assert record.number is not None and record.forge is not None
        async with self._lock(task.id):
            await self._forges.merge(record.forge, record.number, commit, base)
            status = await self._forges.pull_request(record.forge, record.number)
            if (
                latest := await self._pulls.get(task.id)
            ) is not None and latest.number == record.number:
                await self._store(_read_as(latest, status, self._clock()))
            return status

    async def close_for_discard(
        self, task: TaskInfo, project: ProjectInfo
    ) -> str | None:
        """The task's work was discarded: its pull request, when open, is closed with a comment naming why. A sentence
        saying what came of it, or None when there was none to close."""
        return await self.close(
            task,
            project,
            f"Task #{task.id}: its work was discarded without landing, so this pull request is closed.",
        )

    async def close(
        self,
        task: TaskInfo,
        project: ProjectInfo,
        comment: str,
        reason: str | None = None,
    ) -> str | None:
        """Closes the task's pull request, when open, with `comment` (its work discarded; nothing to land); when this
        call closed it, its record keeps `reason`, if one is given. A sentence saying what came of it, or None when
        there was none to close. The record is read under the task's lock, so a refresh that keeps a read meanwhile
        can't make this save a lost one."""
        async with self._lock(task.id):
            record = await self._pulls.get(task.id)
            if record is None or record.number is None or record.forge is None:
                return None
            try:
                status = await self._forges.pull_request(record.forge, record.number)
                closed_now = status.state is PullState.OPEN
                if closed_now:
                    await self._forges.close(record.forge, record.number, comment)
                    status = dataclasses.replace(status, state=PullState.CLOSED)
            except PullGone:
                return None
            except PullFailed as failure:
                return f"PR #{record.number} stays open on the forge: {failure} Close it there."
            read = _read_as(record, status, self._clock())
            await self._store(
                dataclasses.replace(read, reason=reason)
                if closed_now and reason is not None
                else read
            )
        return (
            f"PR #{record.number} was closed on the forge."
            if status.state is PullState.CLOSED
            else None
        )

    async def reopen(self, task_id: int, *, for_landing: bool = False) -> PullStatus:
        """Reopens the task's own pull request, closed on the forge without being merged (a coordinator's
        `coordinator_reopen_pr`): the one its record names, the same number, as the caller, as the other forge calls.
        The record keeps what the forge says, so the refresh reads it again and a Retry merges it. Raises
        RunRefused saying why: no pull request recorded, one open or merged, the task's work discarded (discarding is
        the owner's, so undoing one is too), the forge's own refusal. LookupError for an unknown task.

        The record, and the landing, are read under the task's pull request lock: what is reopened is the pull request
        the record names then, and a discard closing it waits for the lock.

        `for_landing`: the owner's Reopen and retry on a failed landing, which lands the task next. One open already
        (someone reopened it on the forge meanwhile) or merged isn't refused then, since the landing finds it so, and
        the forge's refusal says how to get a new one instead."""
        task = await self._tasks.task(task_id)
        async with self._lock(task.id):
            record = await self._pulls.get(task.id)
            if record is None or record.number is None or record.forge is None:
                raise RunRefused(
                    f"#{task.id} has no pull request the work service opened: there is nothing to reopen."
                )
            number, forge = record.number, record.forge
            landing = (
                await self._landings.get(task.id)
                if self._landings is not None
                else None
            )
            if landing is not None and landing.status in (
                LandingStatus.DISCARDING,
                LandingStatus.DISCARDED,
            ):
                raise RunRefused(
                    f"#{task.id}'s work was discarded: its pull request, PR #{number}, stays closed."
                )
            try:
                status = await self._forges.pull_request(forge, number)
                was = status.state
                if was is PullState.CLOSED:
                    await self._forges.reopen(forge, number)
                    # The forge said it reopened it: the refresh reads the rest of it again within 30 s.
                    status = dataclasses.replace(status, state=PullState.OPEN)
            except PullGone as gone:
                instead = (
                    f" Move the task back to {_opening(task)} to open a new one."
                    if for_landing
                    else ""
                )
                raise RunRefused(
                    f"PR #{number} isn't on the forge any more: there is nothing to reopen.{instead}"
                ) from gone
            except PullUnreachable as unreachable:
                raise RunRefused(
                    f"The forge didn't answer: PR #{number} can't be reopened now."
                ) from unreachable
            except PullFailed as failure:
                instead = (
                    f" Move the task back to {_opening(task)} to open a new one."
                    if for_landing
                    else ""
                )
                raise RunRefused(
                    f"The forge didn't reopen PR #{number}: {failure}{instead}"
                ) from failure
            if (
                latest := await self._pulls.get(task.id)
            ) is not None and latest.number == number:
                await self._store(_read_as(latest, status, self._clock()))
        if for_landing:
            return status
        if status.state is PullState.MERGED:
            raise RunRefused(
                f"PR #{number} was merged on the forge: it can't be reopened."
            )
        if was is PullState.OPEN:
            raise RunRefused(
                f"PR #{number} is open on the forge already: there is nothing to reopen."
            )
        return status

    async def _open(
        self,
        task: TaskInfo,
        landing: bool = False,
        review: bool = False,
        approved: str | LandingFailed | None = None,
    ) -> PullRequestRecord | None:
        """`review`: the task enters the column that opens its pull request. A new review starts: the record says so
        (`review_entered`) and forgets the head reviewed before, before anything is pushed; the first head this stay in
        the column reads is the one reviewed (`reviewed`), with the head of the task's own branch (`reviewed_from`,
        another commit only for a new-branch task, whose new branch took the work). A re-open (`open`, `retry`) keeps
        them once they are read (a new-branch task's push is pinned to `reviewed_from`), and `landing` (Done) merges
        only them. An entry that gives the task no pull request (no repository, or a reason
        `_why_none` gives) starts no review: the record forgets both, unless it has a pull request the work service
        follows, which Done still merges only at the head reviewed for it."""
        project = await self._projects.project(task.project_id)
        record = await self._pulls.get(task.id)
        # A task that has a pull request keeps its repository until it lands, whatever became of the project's: Done
        # merges the one on its record, as `PullLanding` reads it, and never opens a second one in another repository.
        forge = (
            record.forge
            if landing and record is not None and record.number is not None
            else None
        )
        if forge is None:
            forge = (await self._forges.detect(project)).forge
        if forge is None:
            if (
                review
                and record is not None
                and _in_review(record)
                and not _follows(record)
            ):
                record = await self._save(_unreviewed(record, self._clock()))
            return record  # the project names no repository: nothing opens, and nothing lands
        sessions = await self._runs.of_task(task.id)
        build = build_to_land(sessions) or (
            family_work(task, sessions)
            if parent_family_branch(task) is not None
            else None
        )
        kept = landing and record is not None and record.number is not None
        why = _why_none(task, project, build, kept)
        if why is None and build is not None and _base_of(task, build) is None:
            # A new branch whose origin the work service doesn't know: no pull request, so no review either (before
            # the entry's save, which would wait for a head no read can give).
            why = (
                f"The work service doesn't know which branch {task.target} was made from: no pull request."
                if cloned(build)
                else has_no_clone(task, build)
            )
        if why is not None:
            if review and record is not None and not _follows(record):
                record = _unreviewed(record, self._clock())
            return await self._none(task, record, why)
        assert build is not None
        if review:
            # Saved before the push: an entry that fails before it reads the branch still says that a review started
            # and that no head of it was read, so Done merges nothing until one is.
            record = await self._save(
                dataclasses.replace(
                    record or PullRequestRecord(task.id, task.project_id),
                    review_entered=True,
                    reviewed=None,
                    reviewed_from=None,
                    updated_at=self._clock(),
                )
            )
        self._opening.add(task.id)
        self._changed()  # the board shows it is being opened
        try:
            return await self._push_and_open(
                task, project, record, build, forge, landing, review, approved
            )
        finally:
            self._opening.discard(task.id)
            self._changed()

    async def _push_and_open(
        self,
        task: TaskInfo,
        project: ProjectInfo,
        record: PullRequestRecord | None,
        build: Run,
        forge: ForgeInfo,
        landing: bool = False,
        review: bool = False,
        approved: str | LandingFailed | None = None,
    ) -> PullRequestRecord:
        new_branch = lands_on_new_branch(task, build.base)
        base = _base_of(task, build)
        assert base is not None  # `_open` gives no pull request without it
        head = task.target if new_branch else None
        branch = build.branch
        assert branch is not None
        lease = (
            record.pushed
            if record is not None
            and record.pushed is not None
            and record.pushed_head == (head or branch)
            else None
        )
        # A re-open of a new-branch task keeps the head of its branch that was reviewed: the push puts the branch onto
        # the new branch only at that head, so the new branch, the pull request's head, never takes what nobody saw.
        pin = (
            record.reviewed_from
            if new_branch
            and not landing
            and record is not None
            and record.reviewed is not None
            else None
        )
        spec = PushSpec(
            task.id,
            project.id,
            branch,
            base,
            head,
            lease,
            clean=landing,
            repository=forge.repository,
            pin=pin,
        )
        try:
            pushed = await self._lander.push(spec)
        except HeadNotReviewed as refused:
            return await self._failed(task, record, _reopen_refused(task, refused))
        except GitRefused as refusal:
            if landing:
                raise  # Done's: the landing counts the refusal and starts its agent
            return await self._failed(task, record, str(refusal))
        except LandingFailed as failure:
            return await self._failed(task, record, str(failure))
        except SandboxUnreachable:
            return await self._failed(task, record, UNANSWERED)
        if pushed.secrets_found:
            if landing:
                raise SecretsInPush(
                    pushed.secrets_found
                )  # Done's: the landing sends the task back, as it always did
            return await self._stopped_by_secrets(
                task, record, build, spec, pushed.secrets_found
            )
        if (
            not landing
            and pushed.commit is not None
            and (record is None or record.reviewed is None)
        ):
            # The first head this stay in the column reads is the one reviewed, whatever comes of it (a pull request,
            # nothing ahead, no target, a failed open): a re-open in the same stay never moves it.
            record = dataclasses.replace(
                record or PullRequestRecord(task.id, task.project_id),
                review_entered=True,
                reviewed=pushed.commit,
                reviewed_from=pushed.branch_commit,
            )
        # Done merges only the head that was reviewed, and publishes nothing otherwise: the record keeps it, so a Retry
        # refuses again. Before "nothing to land" and "not pushed": a branch put back onto its target, or deleted, after
        # the review is not what was reviewed either.
        followed = _follows(record)
        if (
            landing
            and record is not None
            and (followed or _in_review(record))
            and (record.reviewed is None or pushed.commit != record.reviewed)
        ):
            raise HeadNotReviewed(
                record.number if followed else None, record.reviewed, pushed.commit
            )
        if landing and not followed and not in_review(record):
            # No review says what was read: the move into the column that lands does.
            if isinstance(approved, LandingFailed):
                raise LandingFailed(str(approved))
            if approved is not None and (pushed.branch_commit or "") != approved:
                raise LandingFailed(
                    pushed_since(branch, approved, pushed.branch_commit)
                )
        if pushed.nothing is not None:
            # The branch has no commits ahead of its target, so a pull request would hold nothing.
            if landing:
                raise NothingToLand(
                    pushed.nothing, base, pushed.base or base
                )  # Done's: it finishes as nothing to land
            return await self._none(task, record, nothing_ahead(pushed.base or base))
        if pushed.unpushed is not None:
            if landing and record is not None and record.number is not None:
                # Done's, with a pull request on the forge: it would merge the commit pushed before, not the branch's
                # now.
                return await self._failed(
                    task,
                    record,
                    f"{pushed.unpushed} The branch wasn't pushed, so PR #{record.number} would merge an older commit: "
                    "fix that, then Retry.",
                )
            # No branch there (`commit` None), and no agent that can push it.
            anew = no_clone(task, build) if pushed.commit is None else None
            return await self._none(task, record, anew or pushed.unpushed)
        if (
            not landing
            and not new_branch  # the push checked it, against `pin`, before it put anything on the new branch
            and record is not None
            and record.reviewed is not None
            and pushed.commit != record.reviewed
        ):
            # A re-open in the column (`open`, `retry`) keeps the head that was reviewed: only entering the column
            # again reviews another one.
            moved = HeadNotReviewed(record.number, record.reviewed, pushed.commit)
            return await self._failed(task, record, _reopen_refused(task, moved))
        assert pushed.head is not None and pushed.base is not None
        if landing and not followed and not in_review(record):
            # Done opens the pull request itself (the task started no review): it merges the head it reads now, which is
            # the one approved. A Retry or a resume after this landing compares with that head, and a push after it
            # merges nothing.
            record = dataclasses.replace(
                record or PullRequestRecord(task.id, task.project_id),
                reviewed=pushed.commit,
                reviewed_from=pushed.branch_commit,
            )
        return await self._publish(
            task, project, record, forge, pushed.head, pushed.base, pushed.commit
        )

    async def _publish(
        self,
        task: TaskInfo,
        project: ProjectInfo,
        record: PullRequestRecord | None,
        forge: ForgeInfo,
        head: str,
        base: str,
        commit: str | None,
    ) -> PullRequestRecord:
        pushed, pushed_head = (
            commit,
            head,
        )  # what a failure keeps: the branch is on the forge
        closes = (
            await self._issues.closes(task.id, forge.repository)
            if self._issues
            else None
        )
        try:
            record, stopped = await self._one_pull(
                task, record, forge, base, pushed, pushed_head
            )
            if stopped:
                assert record is not None
                return record
            status = await self._forges.open_or_update(
                forge, head, base, task.title, pull_body(task, closes)
            )
        except PullUnreachable:
            return await self._failed(
                task,
                record,
                "The forge did not answer. Retry once it does.",
                pushed=pushed,
                pushed_head=pushed_head,
            )
        except PullFailed as failure:
            return await self._failed(
                task,
                record,
                str(failure),
                pushed=pushed,
                pushed_head=pushed_head,
            )
        now = self._clock()
        saved = _record(
            task,
            status,
            forge,
            commit,
            head,
            now,
            base,
            record.version if record else 0,
        )
        if record is not None:
            saved = dataclasses.replace(
                saved,
                review_entered=record.review_entered,
                reviewed=record.reviewed,
                reviewed_from=record.reviewed_from,
            )  # the review this stay in the column started, and the head it read
        if record is not None and record.number == status.number:
            saved = dataclasses.replace(
                saved, conflict_head=record.conflict_head
            )  # the same pull request: once per head
        self._conflicts.pop(
            task.id, None
        )  # what the forge said after a push isn't a read: it works it out again
        return await self._save(saved)

    async def _one_pull(
        self,
        task: TaskInfo,
        record: PullRequestRecord | None,
        forge: ForgeInfo,
        base: str,
        pushed: str | None,
        pushed_head: str,
    ) -> tuple[PullRequestRecord | None, bool]:
        """A task has one pull request: the one on its record, read now (the refresh may be 30 s behind), before
        `open_or_update` looks for an open one from this head into `base`. Open into `base`: it is updated, as before.
        Open into the branch the work service opened it into (`opened_base`) while the task now lands on `base` (a
        change of the task's branch): its base is changed on the forge, and the record says so at once (a failed update
        after it must not leave the old `opened_base`), then it is updated. Open into any other branch (changed on the
        forge): nothing is opened or changed, and the record fails, saying so. Closed, merged or gone: a new one opens,
        as before. The record as it is now, and whether to stop there. Raises PullUnreachable and PullFailed from the
        forge."""
        if record is None or record.number is None or record.forge != forge:
            return record, False
        try:
            current = await self._forges.pull_request(forge, record.number)
        except PullGone:
            return record, False
        if current.state is not PullState.OPEN or current.base == base:
            return record, False
        read = _read_as(record, current, self._clock())
        if current.base != record.opened_base:
            log.info(
                "PR #%s of #%s now merges into %s, not %s: refused",
                record.number,
                task.id,
                current.base,
                base,
            )
            return (
                await self._failed(
                    task,
                    read,
                    base_moved(record.number, current.base, base),
                    pushed=pushed,
                    pushed_head=pushed_head,
                    moved_on_forge=True,
                ),
                True,
            )
        try:
            await self._forges.set_base(forge, record.number, base)
        except PullGone:
            return record, False  # gone meanwhile: a new one opens
        log.info(
            "PR #%s of #%s moved from %s onto %s, the task's new branch",
            record.number,
            task.id,
            current.base,
            base,
        )
        moved = await self._save(
            dataclasses.replace(
                read, base=base, opened_base=base, updated_at=self._clock()
            )
        )
        return moved, False

    # What came of it

    async def _none(
        self, task: TaskInfo, record: PullRequestRecord | None, reason: str
    ) -> PullRequestRecord:
        """No pull request now, and why. A pull request the task already has stays on its record with the reason: it
        is still on the forge, still read, and the branch it was pushed from still has its lease."""
        kept = dataclasses.replace(
            record or PullRequestRecord(task.id, task.project_id),
            reason=reason,
            failed=False,
            moved_on_forge=False,
            held_reason=None,
            held_failed=False,
            updated_at=self._clock(),
        )
        return await self._save(kept)

    async def _failed(
        self,
        task: TaskInfo,
        record: PullRequestRecord | None,
        reason: str,
        pushed: str | None = None,
        pushed_head: str | None = None,
        moved_on_forge: bool = False,
    ) -> PullRequestRecord:
        """It failed, with the reason: the task stays in the column, and a retry opens it. What the task had stays.
        `moved_on_forge`: the reason is that its base was changed on the forge, which clears once it is back."""
        base = record or PullRequestRecord(task.id, task.project_id)
        failed = dataclasses.replace(
            base,
            reason=reason,
            failed=True,
            moved_on_forge=moved_on_forge,
            held_reason=None,
            held_failed=False,
            pushed=pushed or base.pushed,
            pushed_head=pushed_head or base.pushed_head,
            updated_at=self._clock(),
        )
        log.info("pull request of #%s failed: %s", task.id, reason)
        return await self._save(failed)

    async def _stopped_by_secrets(
        self,
        task: TaskInfo,
        record: PullRequestRecord | None,
        build: Run,
        spec: PushSpec,
        found: tuple[SecretFound, ...],
    ) -> PullRequestRecord:
        """Not a git refusal: no agent can rewrite the branch. It goes back to its builder, as a landing does. The agent
        pushed the branch before the scan, so the value is on the forge already, and in the task's open pull request
        when it has one: the note asks for the secret to be rotated first."""
        open_pull = (
            record.number
            if record is not None and record.state is PullState.OPEN
            else None
        )
        stopped = (
            f"The pull request of {build.branch} stopped: {_found(found)}. "
            f"{on_the_forge(build.branch or spec.branch, found, open_pull)}"
        )
        fix = rewrite_on_the_forge(spec.base)
        lost: RunRefused | None = None
        try:
            saved = await self._none(
                task,
                record,
                f"{stopped} The work service sent the task back to its builder to rewrite the branch.",
            )
        except (
            RunRefused
        ) as refusal:  # the record was saved elsewhere: the task still goes back
            lost = refusal
        try:
            column = builders(task.workflow, build)
            await self._tasks.add_note(
                task.id, f"{stopped} {fix}, {_then(task, column)}."
            )
            if column is not None:
                await self._tasks.send_back(task.id, column)
        except LookupError:
            pass  # deleted or archived meanwhile: it stays where it is, with the reason on its record
        if lost is not None:
            raise lost
        return saved

    # Keeping it fresh

    async def _read(self, task_id: int) -> None:
        """One refresh of one pull request. The forge is asked without the task's lock, which a merge or a note would
        wait behind; what it said is applied under the lock to the record as it is then, and dropped when that is no
        longer this open pull request (merged by Done, ended, replaced) so it never puts an older state back."""
        record = await self._pulls.get(task_id)
        if (
            record is None
            or record.state is not PullState.OPEN
            or record.number is None
            or record.forge is None
        ):
            return  # ended meanwhile
        try:
            task = await self._tasks.task(task_id)
        except LookupError:
            return  # deleted: forgetting its record follows
        if task.archived:
            return
        try:
            status = await self._forges.pull_request(record.forge, record.number)
        except PullUnreachable:
            return  # the forge is busy or gone for a moment: the next round reads it
        except PullGone:
            await self._ended(
                record,
                PullState.CLOSED,
                f"Pull request #{record.number} isn't on the forge any more.",
            )
            return
        except PullFailed as failure:
            await self._read_failed(record, str(failure))
            return
        base = (
            await self._task_base(task)
            if status.state is not PullState.CLOSED
            else None
        )
        async with self._lock(task_id):
            if (latest := await self._still_open(record)) is None:
                return
            await self._keep(latest, status, base)
            await self._act_on(task, latest, status, base)

    async def _act_on(
        self,
        task: TaskInfo,
        record: PullRequestRecord,
        status: PullStatus,
        base: str | None,
    ) -> None:
        """What a refresh read of the task's open pull request leads to, in one place (call under the task's lock, with
        `record` as it was before the read was kept). Merged by hand: a move or a hold, or a hold when it was merged
        into another branch. Open into a branch the forge changed: nothing more, since the record says so and a conflict
        with that branch isn't the builder's to fix. Conflicting two reads in a row: back to the builder."""
        assert record.number is not None
        if status.state is PullState.MERGED:
            # The name the forge gave at the last push first, the local branch only when that isn't known.
            await self._merged(
                task, record.number, status.base, record.opened_base or base
            )
        elif moved_on_forge(record, status, base):
            self._conflicts.pop(task.id, None)
        elif self._confirmed(task, status):
            await self._conflicting(task, status)

    def _confirmed(self, seen: TaskInfo, status: PullStatus) -> bool:
        """Whether this read confirms the pull request conflicts with its base: the read before it saw it conflicting
        at the same head commit, with the task in the same column since the same time. A new head starts over."""
        if (
            status.state is not PullState.OPEN
            or status.mergeable is not False
            or not status.head_commit
        ):
            self._conflicts.pop(seen.id, None)
            return False
        read = (status.number, status.head_commit, seen.stage, seen.stage_since)
        if self._conflicts.get(seen.id) == read:
            return True
        self._conflicts[seen.id] = read
        return False

    async def _conflicting(self, seen: TaskInfo, status: PullStatus) -> None:
        """The task's pull request conflicts with its base, two reads in a row. In the column that opens pull requests,
        a top-level task with landing on that lands through it, not archived or held, goes back to its builder to
        rebase it onto the remote's base: the note and the move in one system move, only while the task is still where
        it was read (`conflict_back`), then the head commit it went back for is kept on the record. The same head
        conflicting again gets one note and the reason instead, so it can't loop. A workflow whose builder isn't in
        another column gets the note alone, once where it is. A task that moved meanwhile, or one with an agent session
        mid-turn (the next refresh tries again), gets nothing. Call under the task's lock."""
        try:
            task = await self._tasks.task(seen.id)
        except LookupError:
            return
        if (task.stage, task.stage_since) != (seen.stage, seen.stage_since):
            return  # it moved meanwhile
        if (
            task.archived
            or task.held is not None
            or task.parent_id is not None
            or not task.workflow.opens_pull_request_in(task.stage)
        ):
            return
        if await self._not_through(task) is not None:
            return
        here = (status.head_commit, task.stage, task.stage_since)
        if await self._working(task):
            if self._waiting.get(task.id) != here:
                self._waiting[task.id] = here
                log.info(
                    "PR #%s of #%s conflicts with %s: waiting for its agent to finish its turn",
                    status.number,
                    task.id,
                    status.base,
                )
            return
        record = await self._pulls.get(task.id)
        if record is None or record.number != status.number:
            return
        if record.conflict_head == status.head_commit:
            await self._still_conflicting(task, record)
            return
        base = status.base
        column = builders(
            task.workflow, build_to_land(await self._runs.of_task(task.id))
        )
        note = (
            f"PR #{status.number} conflicts with {base} on the forge, so it can't be merged as it is. Run `git fetch`, "
            f"rebase the branch onto the remote's {base} (`git rebase origin/{base}`), resolve each conflict, commit, "
            f"run the tests, {_then(task, column)}."
        )
        if column is None or column == task.stage:
            # No builder in another column: nothing to send it back to, so the note alone, once while it stays here.
            if self._told.get(task.id) != here:
                try:
                    await self._tasks.add_note(task.id, note)
                except LookupError:
                    return
                self._told[task.id] = here
            return
        try:
            await self._tasks.conflict_back(
                task.id, column, task.stage, task.stage_since, note
            )
        except LookupError:
            return  # deleted or archived meanwhile
        except ValueError as moved:
            log.info(
                "PR #%s of #%s conflicts with %s, but the task moved meanwhile: %s",
                status.number,
                task.id,
                base,
                moved,
            )
            return
        await self._store(
            dataclasses.replace(
                record, conflict_head=status.head_commit, updated_at=self._clock()
            )
        )
        log.info(
            "PR #%s of #%s conflicts with %s: sent back to its builder",
            status.number,
            task.id,
            base,
        )

    async def _still_conflicting(
        self, task: TaskInfo, record: PullRequestRecord
    ) -> None:
        """The task came back with the head commit it was sent back for, which still conflicts: one note, and the
        reason on the record, while it stays in the column. You rebase it, or send it back by hand."""
        assert record.number is not None
        reason = STILL_CONFLICTS.format(number=record.number, base=record.base)
        here = (record.conflict_head, task.stage, task.stage_since)
        if self._told.get(task.id) != here and record.reason != reason:
            note = (
                f"PR #{record.number} still conflicts with {record.base} at the commit its builder was sent back for, "
                "so the work service didn't send it back again: rebase it, or send it back by hand."
            )
            try:
                await self._tasks.add_note(task.id, note)
            except LookupError:
                return
        self._told[task.id] = here
        if record.reason != reason:
            await self._store(
                dataclasses.replace(record, reason=reason, updated_at=self._clock())
            )

    async def _working(self, task: TaskInfo) -> bool:
        """Whether one of the task's agent sessions is mid-turn, as the agent session service reports it."""
        if self._sessions is None:
            return False
        for session_id in task.agents:
            try:
                state = await self._sessions.state(session_id)
            except Exception:  # noqa: BLE001 - not known: counted as not mid-turn, as a session no one reports
                log.info("could not read the state of agent session %s", session_id)
                continue
            if state is SessionState.RUNNING:
                return True
        return False

    async def _merged(
        self,
        seen: TaskInfo,
        number: int,
        into: str | None = None,
        base: str | None = None,
    ) -> None:
        """The refresh saw the task's pull request go from open to merged on the forge, by hand: acted on once, since a
        merged record is never read again. `seen` is the task as it was when the forge was asked. In the column that
        opens pull requests, a task that lands through this one moves to the column that lands, whose landing finds it
        merged and does the rest; anywhere else, or one that doesn't land through it, stays with a note and a hold. So
        does one merged `into` a branch other than its `base`, wherever it is. A task that moved meanwhile (by you, most
        likely), one in the column that lands (its landing reads the merge itself) or a final one, a subtask and an
        archived task get nothing. Call under the task's lock."""
        try:
            task = await self._tasks.task(seen.id)
        except LookupError:
            return
        if (task.stage, task.stage_since) != (seen.stage, seen.stage_since):
            log.info(
                "PR #%s of #%s was merged on the forge while the task moved: left as it is",
                number,
                task.id,
            )
            return
        workflow, landing, column = (
            task.workflow,
            task.workflow.landing,
            task.workflow.column(task.stage),
        )
        if (
            task.archived
            or task.parent_id is not None
            or landing is None
            or column is None
            or column.lands
            or column.final
        ):
            return
        here, done = workflow.label(task.stage), landing.label
        try:
            if into is not None and base is not None and into != base:
                note = (
                    f"PR #{number} was merged on the forge into {into}, not {base}, the branch the task lands on, "
                    f"while the task was in {here}. The work service left it there, stopped starting agents on it and "
                    "touched nothing in its checkouts. Change the task's branch, or turn its landing off and discard "
                    "it."
                )
            elif workflow.opens_pull_request_in(task.stage):
                why = await self._not_through(task)
                if why is None:
                    note = f"PR #{number} was merged on the forge: the work service moved the task to {done}, which finishes its landing."
                    await self._tasks.land_merged(
                        task.id, landing.id, task.stage, task.stage_since, note
                    )
                    return
                note = (
                    f"PR #{number} was merged on the forge while the task was in {here}. The work service didn't move "
                    f"it to {done}: {why}"
                )
            else:
                note = (
                    f"PR #{number} was merged on the forge while the task was in {here}, so the work service left it "
                    f"there and stopped starting agents on it. If nothing else is left on its branch, move it to {done} "
                    "to finish the landing. Otherwise carry on: its newer work gets a new pull request when it "
                    f"re-enters {_opening(task)}."
                )
            await self._tasks.hold_merged(
                task.id, number, note, task.stage, task.stage_since
            )
        except LookupError:
            return  # deleted or archived meanwhile
        except ValueError as moved:
            log.info(
                "PR #%s of #%s was merged on the forge, but the task moved meanwhile: %s",
                number,
                task.id,
                moved,
            )

    async def _not_through(self, task: TaskInfo) -> str | None:
        """Why a task in the column that opens pull requests doesn't land through its own, or None when it does: as
        `PullLanding.takes` says, but for landing being off."""
        done = (
            task.workflow.landing.label
            if task.workflow.landing
            else "the column that lands"
        )
        if not task.lands:
            return "landing is off for this task. It stays here, and the work service stopped starting agents on it."
        build = build_to_land(await self._runs.of_task(task.id))
        if lands_on_new_branch(task, build.base if build is not None else task.base):
            return (
                f"it lands by pushing its new branch {task.target}, which the pull request doesn't do. It stays here, "
                f"and the work service stopped starting agents on it: move it to {done} when you want it landed."
            )
        return None

    async def _task_base(self, task: TaskInfo) -> str | None:
        """The branch the task's pull request goes into, as a push would have it: None when it isn't known."""
        sessions = await self._runs.of_task(task.id)
        build = build_to_land(sessions) or (
            family_work(task, sessions)
            if parent_family_branch(task) is not None
            else None
        )
        return _base_of(task, build) if build is not None else None

    async def _still_open(self, record: PullRequestRecord) -> PullRequestRecord | None:
        """The task's record as it is now, if it is still the open pull request `record` was (call under the task's
        lock)."""
        latest = await self._pulls.get(record.task_id)
        if (
            latest is None
            or latest.number != record.number
            or latest.state is not PullState.OPEN
        ):
            return None
        return latest

    async def _read_failed(self, record: PullRequestRecord, why: str) -> None:
        reason = f"{NOT_READ}{why}"
        async with self._lock(record.task_id):
            if (
                latest := await self._still_open(record)
            ) is not None and latest.reason != reason:
                await self._store(
                    dataclasses.replace(latest, reason=reason, updated_at=self._clock())
                )

    async def _ended(
        self, record: PullRequestRecord, state: PullState, reason: str | None = None
    ) -> None:
        async with self._lock(record.task_id):
            if (latest := await self._still_open(record)) is not None:
                now = self._clock()
                await self._store(
                    dataclasses.replace(
                        latest, state=state, reason=reason, read_at=now, updated_at=now
                    )
                )

    async def _keep_refreshing(self) -> None:
        while True:
            try:
                await self.refresh()
            except Exception:
                log.exception("could not refresh the pull requests")
            await asyncio.sleep(self._refresh_every)

    # Plumbing

    async def _forget(self, task_id: int) -> None:
        async with self._lock(task_id):
            await self._pulls.delete(task_id)
            self._conflicts.pop(task_id, None)
            self._told.pop(task_id, None)
            self._waiting.pop(task_id, None)
        self._changed()

    async def _save(self, record: PullRequestRecord) -> PullRequestRecord:
        """Saves it for a caller that goes on with what was saved. Raises RunRefused when another process saved the
        task's record meanwhile: that one stays, and the caller does not go on as if this one was saved."""
        saved = await self._write(record, tell=True)
        if saved is None:
            raise RunRefused(RECORD_LOST)
        return saved

    async def _store(self, record: PullRequestRecord) -> None:
        """Saves it for a caller that doesn't go on with it: a save lost to another process's is logged, and the next
        read finds what that process saved."""
        await self._write(record, tell=True)

    async def _write(
        self, record: PullRequestRecord, tell: bool
    ) -> PullRequestRecord | None:
        """Saves by CAS on the version it was read or saved at. None when another process saved the task's record
        meanwhile: that one is left as it is, and logged. `tell`: the board hears it."""
        try:
            saved = await self._pulls.save(record)
        except PullRequestChanged:
            log.warning(
                "the pull request record of #%s was saved elsewhere meanwhile: not saved here",
                record.task_id,
            )
            return None
        if tell:
            self._changed()
        return saved

    def _changed(self) -> None:
        for listener in self._listeners:
            listener()

    def _lock(self, task_id: int) -> asyncio.Lock:
        return self._locks.setdefault(task_id, asyncio.Lock())

    def _spawn(self, work: Coroutine[Any, Any, None]) -> None:
        task = asyncio.create_task(work)
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)


def nothing_ahead(target: str) -> str:
    """Why a task whose branch has no commits ahead of its target gets no pull request. Not a failure."""
    return f"No commits ahead of {target}: nothing to land, so no pull request."


def _why_none(
    task: TaskInfo, project: ProjectInfo, build: Run | None, kept: bool = False
) -> str | None:
    """Why the task gets no pull request, or None when it does. `kept`: it has one, which keeps its forge path until it
    lands whatever the project's switch says."""
    if not project.pull_requests and not kept:
        return f"Pull requests are off for {project.name}."
    if task.parent_id is not None:
        return "Subtasks land on their family branch: no pull request."
    if build is None:
        return "Nothing to open a pull request from: the work service never built this task on a branch of its own."
    if not task.lands:
        return "Landing is off for this task: no pull request."
    return None


def pull_expected(task: TaskInfo, project: ProjectInfo, build: Run | None) -> bool:
    """Whether the task should have a pull request now: its project has a forge and pull requests on, and it is a
    top-level task built on a branch of its own with landing on."""
    return project.forge is not None and _why_none(task, project, build) is None


def _read_as(
    record: PullRequestRecord,
    status: PullStatus,
    now: datetime,
    base: str | None = None,
) -> PullRequestRecord:
    """The record as the forge says it is now. `base`: the branch the task lands on, when known."""
    said = _base_said(
        dataclasses.replace(record, reason=_still_said(record, status)), status, base
    )
    return dataclasses.replace(
        said,
        state=status.state,
        url=status.url,
        head=status.head,
        base=status.base,
        head_commit=status.head_commit,
        mergeable=status.mergeable,
        checks=status.checks,
        read_at=now,
        updated_at=now,
    )


def _base_said(
    record: PullRequestRecord, status: PullStatus, base: str | None
) -> PullRequestRecord:
    """The record's reason and failure once the forge was read. An open pull request into neither the task's branch
    nor the one the work service opened it into was moved on the forge: the record fails with that reason, and holds
    back the reason and failure it had (a push that failed, a note). Once its base is back on either, those come back.
    Without either branch known, nothing is said about its base."""
    if (
        status.state is not PullState.OPEN
        or record.number is None
        or not (base or record.opened_base)
    ):
        return record
    if moved_on_forge(record, status, base):
        reason = base_moved(
            record.number, status.base, base or record.opened_base or ""
        )
        if record.moved_on_forge:  # held already: a read that failed in between left the held values as they were
            return dataclasses.replace(record, reason=reason, failed=True)
        return dataclasses.replace(
            record,
            reason=reason,
            failed=True,
            moved_on_forge=True,
            held_reason=record.reason,
            held_failed=record.failed,
        )
    if record.moved_on_forge:
        return dataclasses.replace(
            record,
            reason=record.held_reason,
            failed=record.held_failed,
            moved_on_forge=False,
            held_reason=None,
            held_failed=False,
        )
    return record


def moved_on_forge(
    record: PullRequestRecord, status: PullStatus, base: str | None
) -> bool:
    """Whether an open pull request merges into neither the task's branch (`base`, when known) nor the one the work
    service opened it into: its base was changed on the forge. Without either branch known, it can't be told: False."""
    known = {branch for branch in (base, record.opened_base) if branch}
    return status.state is PullState.OPEN and bool(known) and status.base not in known


def merged_elsewhere(number: int | None, now: str, base: str) -> str:
    """Why a landing leaves a pull request merged by hand into another branch alone."""
    return MERGED_ELSEWHERE.format(number=number, now=now, base=base)


def base_moved(number: int | None, now: str, base: str) -> str:
    """Why a pull request whose base was changed on the forge is refused."""
    return BASE_MOVED.format(number=number, now=now, base=base)


def _base_of(task: TaskInfo, build: Run) -> str | None:
    """The branch a task's pull request goes into: the one a new-branch task was made from, else its base."""
    return (
        (task.made_from or task.new_from)
        if lands_on_new_branch(task, build.base)
        else build.base
    )


def _still_said(record: PullRequestRecord, status: PullStatus) -> str | None:
    """A read that works clears the reason a read that failed left; the one the work service left when it closed the
    pull request for nothing to land, once it reads as open again (reopened); and the one saying the head the task was
    sent back for still conflicts, once it is mergeable, at another head or no longer open. Nothing else: a push that
    failed after a send-back stays on the record, with the pull request as the forge has it."""
    reason = record.reason
    if reason is None or reason.startswith(NOT_READ):
        return None
    if status.state is PullState.OPEN and closed_empty(reason):
        return None
    still = reason == STILL_CONFLICTS.format(number=record.number, base=record.base)
    if still and (
        status.mergeable is True
        or status.head_commit != record.conflict_head
        or status.state is not PullState.OPEN
    ):
        return None
    return reason


# What the record of a pull request the work service closed because its branch had nothing to land says: a Retry goes
# on past it, where one closed by hand stops the landing.
CLOSED_EMPTY = "Closed by the work service: {branch} has no commits ahead of {target}, so there is nothing to merge."
_EMPTY_HEAD, _EMPTY_TAIL = (
    CLOSED_EMPTY.split("{branch}")[0],
    CLOSED_EMPTY.split("{target}")[1],
)


def closed_empty(reason: str | None) -> bool:
    """Whether the record's reason says the work service closed the pull request because there was nothing to land."""
    return (
        reason is not None
        and reason.startswith(_EMPTY_HEAD)
        and reason.endswith(_EMPTY_TAIL)
    )


def _then(task: TaskInfo, column: str | None) -> str:
    """What the builder does once it is done in `column`: take the onward edge agents take from there, else tell
    you."""
    onward = next(
        (
            e.target
            for e in task.workflow.edges_from(column or "")
            if not task.workflow.backward(e) and e.by is By.AGENTS
        ),
        None,
    )
    return f"then run `task.move {onward}`" if onward else "then tell me"


def _in_review(record: PullRequestRecord) -> bool:
    """The record's task started a review in the column that opens its pull request (or holds the head one read): Done
    merges only the head that was reviewed."""
    return record.review_entered or record.reviewed is not None


def _follows(record: PullRequestRecord | None) -> bool:
    """The record has a pull request the work service follows: a number, in a repository. A number with no repository
    (a record from before repositories) is none."""
    return record is not None and record.number is not None and record.forge is not None


def _unreviewed(record: PullRequestRecord, now: datetime) -> PullRequestRecord:
    return dataclasses.replace(
        record, review_entered=False, reviewed=None, reviewed_from=None, updated_at=now
    )


def _reopen_refused(task: TaskInfo, moved: HeadNotReviewed) -> str:
    """Why a re-open in the column that opens the pull request opened or updated nothing: the branch moved after the
    review."""
    return (
        f"{moved}, so nothing was opened or updated: a re-open keeps the head that was reviewed. Send the task back (or "
        f"move it out of {_opening(task)}), then move it to {_opening(task)} again for a review of the new head."
    )


def in_review(record: PullRequestRecord | None) -> bool:
    """`_in_review`, for landing: None is no record."""
    return record is not None and _in_review(record)


def opening_label(task: TaskInfo) -> str:
    """The label of the column that opens a task's pull request: "QA" on Standard."""
    return _opening(task)


def _opening(task: TaskInfo) -> str:
    column = next((c for c in task.workflow.columns if c.pull_request), None)
    return column.label if column else "the column that opens it"


def _record(
    task: TaskInfo,
    status: PullStatus,
    forge: ForgeInfo,
    commit: str | None,
    head: str,
    now: datetime,
    opened_base: str,
    version: int,
) -> PullRequestRecord:
    return PullRequestRecord(
        task.id,
        task.project_id,
        status.number,
        status.url,
        status.state,
        status.head,
        status.base,
        status.head_commit,
        status.mergeable,
        status.checks,
        None,
        False,
        commit,
        head,
        forge,
        now,
        now,
        opened_base=opened_base,
        version=version,
    )

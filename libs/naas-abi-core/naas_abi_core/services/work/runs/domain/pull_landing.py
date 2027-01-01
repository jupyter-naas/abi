"""Lands a task through its pull request: the forge merges it, pinned to the head that was reviewed, then its branch
goes."""

import asyncio
import dataclasses
import logging

from naas_abi_core.services.work.runs.domain.builds import lands_on_new_branch
from naas_abi_core.services.work.runs.domain.models import (
    CheckState,
    Ending,
    GitRefused,
    HeadNotReviewed,
    LandingFailed,
    MergedSpec,
    NothingToLand,
    ProjectInfo,
    PullChecksFailed,
    PullConflict,
    PullFailed,
    PullGone,
    PullHeadChanged,
    PullOutcome,
    PullRequestRecord,
    PullState,
    PullStatus,
    PullUnreachable,
    Run,
    RunRefused,
    SandboxUnreachable,
    SecretsInPush,
    TaskInfo,
)
from naas_abi_core.services.work.runs.domain.pull_requests import (
    CLOSED_EMPTY,
    NOT_READ,
    REFRESH_EVERY,
    PullRequestService,
    base_moved,
    closed_empty,
    in_review,
    merged_elsewhere,
    opening_label,
    pull_expected,
)
from naas_abi_core.services.work.runs.ports import (
    Clearance,
    LandingWait,
    Lands,
    RunRepository,
)

log = logging.getLogger(__name__)

HEAD_EVERY = 3.0  # seconds between two reads while the forge still shows the commit before the one just pushed
HEAD_TRIES = 10
# A commit pushed just now has its checks listed a moment later: a pull request with none is read again for this long
# before it counts as having no checks at all.
CHECKS_GRACE = 20.0

CLOSED_BY_HAND = (
    "PR #{number} was closed on the forge without being merged. If that wasn't on purpose, reopen it and land the "
    "task: Reopen and retry, or `coordinator_reopen_pr` then `coordinator_retry_landing`."
)
GONE = "PR #{number} isn't on the forge any more. Move the task back to {opening} to open a new one, then land it."
LEFT_OPEN = "Left open on the forge for others to merge."


class PullLanding:
    """Done on a project with pull requests: merges the task's pull request on the forge, then deletes its branch
    (`Lands.merged`). No git runs here: the agent pushed the branch from its sandbox.

    The branch's head is read again first (`Lands.push`, with the secret scan), and the pull request is opened when the
    task has none (opening failed at QA, or it skipped the column), or updated. Checks still running make the landing
    wait, reading the pull request every 30 seconds, until they pass or one fails; a failed check, a required review,
    branch protection or any other refusal of the forge fails the landing with the forge's reason, for a Retry. A
    conflict sends the task back to its builder, who rebases the branch in its sandbox and pushes it again. A pull
    request merged by hand on the forge only runs what is left after a merge; one closed by hand fails with the reason.
    It never merges into a branch other than the task's: a base changed on the forge fails the landing, and so does one
    merged by hand into another branch. It merges only the head that was reviewed: the head the pull request was
    opened or updated at when the task last entered the column that opens it (`pushed` on its record). A branch at
    another head when Done reads it merges nothing and fails the landing, and so does a head that moves between that
    read and the merge, which is pinned to it (the forge refuses it). A Retry refuses again, since the record keeps the
    head that was reviewed: the task goes back through that column first. Each forge call is the caller's.

    A task with no review started there (it skipped the column, or its workflow has none) has no such head: it lands
    only the head that was approved with its move into the column that lands (`approved`, `TaskLanding.approved`). A
    branch pushed to since, or an approved head that was not read, opens nothing and merges nothing, and a person's
    Retry takes the head that the branch has then.

    A task that has a pull request keeps it until it lands, whatever the project's switch says now; a task that lands
    on a new branch, a subtask, and a task whose project has pull requests off land through `Lands.land`, which opens a
    pull request and merges it at once. A task that lands on a new branch and started a review there lands only the
    head of its own branch that was reviewed (`reviewed`): its pull request, from the new branch, stays open."""

    def __init__(
        self,
        pulls: PullRequestService,
        runs: RunRepository,
        lander: Lands,
        check_every: float = REFRESH_EVERY,
        head_every: float = HEAD_EVERY,
        head_tries: int = HEAD_TRIES,
        checks_grace: float = CHECKS_GRACE,
        clearance: Clearance | None = None,
    ) -> None:
        """`clearance`: whether its person may still land, asked right before each merge (None: only the forge's own
        check of the right to merge)."""
        self._clearance = clearance
        self._pulls = pulls
        self._runs = runs
        self._lander = lander
        self._check_every = check_every
        self._head_every = head_every
        self._head_tries = head_tries
        self._checks_grace = checks_grace

    async def lease(self, task: TaskInfo, build: Run) -> str | None:
        """The commit pushed for a new-branch task's pull request at QA: landing pushes the new branch over it."""
        record = await self._pulls.pull_request(task.id)
        if record is None or record.number is None or record.pushed_head != task.target:
            return None
        return record.pushed

    async def reviewed(self, task: TaskInfo) -> str | None:
        """The head of a new-branch task's own branch that was reviewed in the column that opens its pull request:
        `Lands.land` lands its branch on the new branch only at that head (`LandSpec.pin`). None when no review started
        there (no entry, or one that gave the task no pull request): the branch lands at its head now, as it always
        did. Raises HeadNotReviewed when a review started and read no head of the branch."""
        record = await self._pulls.pull_request(task.id)
        if record is None or not in_review(record):
            return None
        if record.reviewed_from is None:
            raise HeadNotReviewed(
                record.number if _followed(record) else None, None, None
            )
        return record.reviewed_from

    def unreviewed(
        self,
        task: TaskInfo,
        moved: HeadNotReviewed,
        project: ProjectInfo | None = None,
        record: PullRequestRecord | None = None,
    ) -> str:
        """Why a landing merged nothing: the branch is not at the head that was reviewed. A Retry refuses again."""
        return f"{moved}, so nothing merged. {_review_again(task, project, record)}"

    async def left_open(self, task_id: int) -> tuple[str | None, int | None]:
        """A new-branch task landed: its pull request stays open for others, and its record says so. Its link and its
        number, if it has one."""
        try:
            record = await self._pulls.note(task_id, LEFT_OPEN)
        except RunRefused:  # saved elsewhere meanwhile: its link and number as stored
            record = await self._pulls.pull_request(task_id)
        return (record.url, record.number) if record is not None else (None, None)

    async def discarded(self, task: TaskInfo, project: ProjectInfo) -> str | None:
        return await self._pulls.close_for_discard(task, project)

    async def reopen(self, task_id: int) -> None:
        """Reopen and retry: the task's pull request, closed on the forge without being merged, is reopened before the
        landing starts. Open already or merged is fine: the landing finds it so. Raises RunRefused with why it wasn't
        reopened."""
        await self._pulls.reopen(task_id, for_landing=True)

    async def takes(self, task: TaskInfo, project: ProjectInfo, build: Run) -> bool:
        """Whether the task lands through its pull request."""
        if task.parent_id is not None or lands_on_new_branch(task, build.base):
            return False
        record = await self._pulls.pull_request(task.id)
        if _followed(record) or in_review(record):
            return True  # a review started: only the pull request of its head lands it, never the branch as it is now
        return pull_expected(task, project, build)

    async def land(
        self,
        task: TaskInfo,
        project: ProjectInfo,
        build: Run,
        wait: LandingWait,
        approved: str | LandingFailed | None,
    ) -> PullOutcome | None:
        """`approved`: the head of the task's branch that its landing was approved at, the failure when none was kept,
        None where no head is read (`LandingService._approved`).

        None when the task lands through `Lands.land` after all: the project names no repository, or its target has
        no branch to open a pull request into, and no review started in the column that opens it."""
        record = await self._pulls.pull_request(task.id)
        has = _followed(record)
        forge = record.forge if has and record is not None else project.forge
        if forge is None:
            if in_review(record):
                return _failed(
                    f"{project.name} names no repository now, so nothing merged: the work service merges only the "
                    f"head that was reviewed, through its pull request. Name the repository again, then Retry, or "
                    f"move the task to {opening_label(task)} again.",
                    record,
                )
            return None
        return await self._land(
            task, project, build, record if has else None, wait, approved
        )

    async def _land(
        self,
        task: TaskInfo,
        project: ProjectInfo,
        build: Run,
        record: PullRequestRecord | None,
        wait: LandingWait,
        approved: str | LandingFailed | None,
    ) -> PullOutcome | None:
        if record is not None:
            # What the forge says now: the refresh may be 30 seconds behind a hand on the forge.
            try:
                status = await self._pulls.read_for_landing(task, project, record)
            except PullGone:
                return _gone(task, record)
            except PullFailed as failure:
                return _failed(_unread(failure), record)
            if status.state is PullState.CLOSED and not closed_empty(record.reason):
                return _closed(record)
            if status.state is PullState.MERGED:
                return await self._local(
                    task,
                    project,
                    build,
                    record,
                    status,
                    record.opened_base or build.base,
                )
        try:
            opened = await self._pulls.open_for_landing(task, approved)
        except SecretsInPush as stop:
            # An open pull request of an earlier stay holds the value too: the note names it.
            shown = record is not None and record.state is PullState.OPEN
            return PullOutcome(
                Ending.SECRETS,
                found=stop.found,
                number=record.number if shown and record is not None else None,
                url=record.url if shown and record is not None else None,
            )
        except NothingToLand as nothing:
            return await self._nothing(task, project, build, nothing)
        except HeadNotReviewed as moved:
            return _failed(self.unreviewed(task, moved, project, record), record)
        except GitRefused as refusal:
            return PullOutcome(
                Ending.REFUSED,
                str(refusal),
                record.number if record else None,
                record.url if record else None,
            )
        except LandingFailed as unapproved:  # after GitRefused, which is one too
            return _failed(str(unapproved), record)
        except (
            RunRefused
        ) as lost:  # its record was saved elsewhere meanwhile: a Retry reads it again
            return _failed(str(lost), record)
        if opened is None or opened.number is None:
            if opened is not None and opened.failed:
                return _failed(
                    opened.reason or "The pull request could not be opened.", opened
                )
            if opened is not None and in_review(opened):
                # A review started there: only the pull request of its head lands it, never a merge of the branch as it
                # is now.
                why = opened.reason or "No pull request could be opened."
                return _failed(
                    f"{why} The work service merges only the head that was reviewed, through its pull request: fix "
                    f"that, then Retry, or move the task to {opening_label(task)} again.",
                    opened,
                )
            return None  # the remote has no branch to open one into: this lands with git, as it always did
        if opened.failed:
            return _failed(
                opened.reason or "The pull request could not be updated.", opened
            )
        return await self._merge(
            task,
            project,
            build,
            opened,
            wait,
            fresh=opened.pushed != (record.pushed if record else None),
        )

    async def _merge(
        self,
        task: TaskInfo,
        project: ProjectInfo,
        build: Run,
        record: PullRequestRecord,
        wait: LandingWait,
        fresh: bool,
    ) -> PullOutcome:
        """`fresh`: the branch was pushed just now, so its checks may not be listed yet. Every read checks the base:
        the pull request was just opened into, or set to, the task's branch, and one moved since isn't merged."""
        number, pushed, shown, unlisted, unknown = record.number, record.pushed, 0, 0, 0
        base = record.opened_base or build.base
        assert number is not None
        if pushed is None:
            # Done pushed nothing it can pin the merge to: never merge what the forge shows unchecked.
            return _failed(
                f"PR #{number} has no head that the work service pushed, so nothing merged. {_review_again(task)}",
                record,
            )
        while True:
            if self._clearance is not None:
                # The forge calls ask IAM too: while it can't be read, none is made, and the landing does not fail on it.
                answer = await self._clearance.merge(task.id)
                if answer.unread and answer.held is not None:
                    if not await self._held(wait, record, answer.held):
                        return PullOutcome(Ending.LEFT)
                    continue
            try:
                status = await self._pulls.read_for_landing(task, project, record)
            except PullGone:
                return _gone(task, record)
            except PullFailed as failure:
                return _failed(_unread(failure), record)
            if status.state is PullState.CLOSED:
                return _closed(record)
            if status.state is PullState.MERGED:
                return await self._local(task, project, build, record, status, base)
            if base and status.base != base:
                return _failed(base_moved(number, status.base, base), record)
            if status.head_commit != pushed:
                # The forge hasn't seen the push yet: merging would pin a commit it doesn't show.
                shown += 1
                if shown > self._head_tries:
                    return _failed(
                        f"PR #{number} still shows {status.head_commit[:8]}, not the {pushed[:8]} that was reviewed, "
                        f"so nothing merged. If the branch moved: {_review_again(task)} If the forge is only slow to "
                        "show it: Retry.",
                        record,
                    )
                await asyncio.sleep(self._head_every)
                continue
            if fresh and status.mergeable is None and unknown < self._head_tries:
                # The forge hasn't worked out whether it merges (it does so after a push): read it again before asking.
                unknown += 1
                await asyncio.sleep(self._head_every)
                continue
            if status.mergeable is False:
                return _conflict(record, status.base)
            if (
                fresh
                and not status.checks
                and unlisted * self._head_every < self._checks_grace
            ):
                unlisted += 1
                await asyncio.sleep(self._head_every)
                continue
            if failing := [
                check.name
                for check in status.checks
                if check.state is CheckState.FAILING
            ]:
                return _failed(_checks(number, failing), record)
            if any(check.state is CheckState.PENDING for check in status.checks):
                if not await wait.waiting(
                    number, record.url, f"Waiting for checks on PR #{number}"
                ):
                    return PullOutcome(Ending.LEFT)
                await asyncio.sleep(self._check_every)
                if not await wait.resume():
                    return PullOutcome(Ending.LEFT)
                continue
            # Last, right before the merge: the landing may have waited for hours since its person moved the task.
            if self._clearance is not None:
                answer = await self._clearance.merge(task.id)
                if answer.refused is not None:
                    return _failed(answer.refused, record)
                if answer.held is not None:
                    if not await self._held(wait, record, answer.held):
                        return PullOutcome(Ending.LEFT)
                    continue  # the pull request is read again: it may have changed meanwhile
            break
        try:
            merged = await self._pulls.merge_for_landing(
                task, project, record, status.head_commit, base or status.base
            )
        except PullConflict as conflict:
            return _conflict(record, status.base, conflict.detail)
        except PullHeadChanged:
            return _failed(
                f"PR #{number}'s head moved after it was read at {status.head_commit[:8]}, so nothing merged. "
                f"{_review_again(task)}",
                record,
            )
        except PullChecksFailed as failure:
            return _failed(
                f"{failure} Send the task back to fix them, or run them again on the forge, then Retry.",
                record,
            )
        except PullGone:
            return _gone(task, record)
        except PullUnreachable:
            return _failed("The forge did not answer. Retry once it does.", record)
        except PullFailed as failure:
            # Merged by hand between the read and the merge: only what follows a merge is left.
            try:
                again = await self._pulls.read_for_landing(task, project, record)
            except PullFailed:
                return _failed(
                    f"The forge refused to merge PR #{number}: {failure}", record
                )
            if again.state is PullState.MERGED:
                return await self._local(task, project, build, record, again, base)
            return _failed(
                f"The forge refused to merge PR #{number}: {failure}", record
            )
        if merged.state is not PullState.MERGED:
            return _failed(
                f"The forge took the merge of PR #{number}, but it reads as {merged.state.value}: Retry.",
                record,
            )
        return await self._local(task, project, build, record, merged, base)

    async def _held(
        self, wait: LandingWait, record: PullRequestRecord, why: str
    ) -> bool:
        """The landing waits, saying why, until it asks again. False when it ended meanwhile."""
        assert record.number is not None
        if not await wait.waiting(record.number, record.url, why):
            return False
        await asyncio.sleep(self._check_every)
        return await wait.resume()

    async def _local(
        self,
        task: TaskInfo,
        project: ProjectInfo,
        build: Run,
        record: PullRequestRecord,
        status: PullStatus,
        base: str | None,
    ) -> PullOutcome:
        """The pull request is merged: the target is fetched, the project's is fast-forwarded and the task's checkout
        cleaned up, unless the branch or the checkout holds work the forge didn't merge (a merge by hand while the task
        went back for more): then nothing is removed, and the landing fails for a Retry. One merged into a branch other
        than `base`, the task's, fails the landing and leaves the checkouts alone: its work isn't on the branch the task
        lands on."""
        if base and status.base and status.base != base:
            log.info(
                "PR #%s of #%s was merged into %s, not %s: the checkouts are left alone",
                record.number,
                task.id,
                status.base,
                base,
            )
            return _failed(merged_elsewhere(record.number, status.base, base), record)
        spec = MergedSpec(
            task.id,
            project.id,
            build.branch or "",
            build.base or record.base or "",
            head=status.head or None,
            merged=status.head_commit or None,
            repository=record.forge.repository if record.forge else None,
        )
        merged = f"PR #{record.number} is merged on the forge"
        try:
            result = await self._lander.merged(spec)
        except LandingFailed as failure:
            return _failed(
                f"{merged}, but the project's checkout couldn't come up to date: {failure} Retry finishes it.",
                record,
            )
        except SandboxUnreachable:
            return _failed(
                f"{merged}, but the task's sandbox did not answer. Retry finishes it.",
                record,
            )
        if result.unmerged:
            return _failed(
                f"{merged}, but the branch has work it doesn't hold: {result.unmerged}, so nothing was removed. Move "
                "the task back to In progress to land that work in a new pull request, or take it out of the "
                "checkout and branch, then Retry.",
                record,
            )
        return PullOutcome(
            Ending.MERGED, number=record.number, url=record.url, merged=result
        )

    async def _nothing(
        self, task: TaskInfo, project: ProjectInfo, build: Run, nothing: NothingToLand
    ) -> PullOutcome:
        """The branch has no commits ahead of its target: there is nothing to merge. Its open pull request is closed
        with a comment saying so; then the checkouts are cleaned up as after a merge: the task's checkout and the local
        branch go, the remote branch an earlier push left is deleted while it still holds only what the work service
        pushed there, and the project's target comes up to date, never pushed to. A failure there fails the landing for
        a Retry, which finds the branch empty again and goes on past the pull request closed for it."""
        record = await self._pulls.pull_request(task.id)
        closed = None
        if record is not None and record.number is not None:
            comment = f"Task #{task.id}: its branch has no commits ahead of {nothing.target}, so there is nothing to merge."
            reason = CLOSED_EMPTY.format(branch=build.branch, target=nothing.target)
            closed = await self._pulls.close(task, project, comment, reason=reason)
        # Only a branch the work service knows what it pushed to: nothing merged it, so anything else on it is
        # someone's work.
        pushed = (
            record is not None
            and record.pushed_head is not None
            and record.pushed is not None
        )
        head, lease = (
            (record.pushed_head, record.pushed)
            if pushed and record is not None
            else (None, None)
        )
        forge = (record.forge if record is not None else None) or project.forge
        spec = MergedSpec(
            task.id,
            project.id,
            build.branch or "",
            nothing.base,
            head=head,
            merged=nothing.commit,
            lease=lease,
            repository=forge.repository if forge else None,
        )
        try:
            result = await self._lander.merged(spec)
        except LandingFailed as failure:
            return _failed(
                f"Nothing to land, but its checkout couldn't be cleaned up: {failure} Retry finishes it.",
                record,
            )
        except SandboxUnreachable:
            return _failed(
                "Nothing to land, but the task's sandbox did not answer. Retry finishes it.",
                record,
            )
        if result.unmerged:
            # Not expected (nothing uncommitted was pushed, nothing was ahead): work added meanwhile stays where it is.
            reopen = (
                f" PR #{record.number} was closed as having nothing to merge: reopen it on the forge if it should "
                "merge that work."
                if closed and record is not None
                else ""
            )
            return _failed(
                f"Nothing to land, but the branch has work now: {result.unmerged}, so nothing was removed.{reopen} "
                "Retry.",
                record,
            )
        landed = result.commit or nothing.commit  # the target's head: nothing moved it
        said = [closed]
        if head is not None and result.pushed_to is not None:
            remote = result.pushed_to.split("/", 1)[0]
            if f"{remote}/{head}" not in (
                result.note or ""
            ):  # the note says why it stayed, when it did
                said.append(f"{remote}/{head} is gone from the remote.")
        note = " ".join(filter(None, (*said, result.note))) or None
        merged = dataclasses.replace(result, commit=landed, onto=landed, note=note)
        number, url = (
            (record.number, record.url) if record is not None else (None, None)
        )
        return PullOutcome(Ending.NOTHING, number=number, url=url, merged=merged)


def _followed(record: PullRequestRecord | None) -> bool:
    """The record has a pull request the work service follows: a number, in a repository. A number with no repository
    (a record from before repositories) is none: nothing reads, merges or closes it."""
    return record is not None and record.number is not None and record.forge is not None


def _failed(error: str, record: PullRequestRecord | None) -> PullOutcome:
    return PullOutcome(
        Ending.FAILED,
        error,
        record.number if record else None,
        record.url if record else None,
    )


def _closed(record: PullRequestRecord) -> PullOutcome:
    return _failed(CLOSED_BY_HAND.format(number=record.number), record)


def _gone(task: TaskInfo, record: PullRequestRecord) -> PullOutcome:
    return _failed(
        GONE.format(number=record.number, opening=opening_label(task)), record
    )


def _conflict(
    record: PullRequestRecord, base: str, detail: str | None = None
) -> PullOutcome:
    """The forge can't merge it: the task goes back to its builder, who rebases the branch in its sandbox. `detail`:
    what the forge said of it."""
    error = f"PR #{record.number} conflicts with {base}, so the forge can't merge it."
    return PullOutcome(
        Ending.CONFLICT, error, record.number, record.url, conflict_detail=detail
    )


def _review_again(
    task: TaskInfo,
    project: ProjectInfo | None = None,
    record: PullRequestRecord | None = None,
) -> str:
    """What a person does once the head that was reviewed is not the branch's: a Retry would refuse again. A task with
    a pull request whose project turned pull requests off, or names no repository, gets no new review in the column
    that opens it until they are back."""
    landing = task.workflow.landing
    done = landing.label if landing else "the column that lands it"
    if (
        project is not None
        and _followed(record)
        and (not project.pull_requests or project.forge is None)
    ):
        return (
            "The work service merges only the head that was reviewed, and the task gets no new review while "
            f"{project.name} has pull requests off or names no repository. Turn pull requests on again (or name the "
            f"repository again), move the task back to {opening_label(task)} for a review of the new head, then move "
            f"it to {done} again."
        )
    return (
        "The work service merges only the head that was reviewed. Move the task back to "
        f"{opening_label(task)} (or send it back) for a review of the new head, then move it to {done} again."
    )


def _checks(number: int, failing: list[str]) -> str:
    return (
        f"Checks failed on PR #{number}: {', '.join(failing)}. Send the task back to fix them, or run them again on "
        "the forge, then Retry."
    )


def _unread(failure: PullFailed) -> str:
    if isinstance(failure, PullUnreachable):
        return "The forge did not answer. Retry once it does."
    return f"{NOT_READ}{failure}"

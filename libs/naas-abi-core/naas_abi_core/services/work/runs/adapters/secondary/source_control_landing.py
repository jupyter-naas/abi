"""Landing on `source_control`, forge only: `Forges` (`SourceControlForges`), `Lands` (`SourceControlLands`) and
`Retargeting` (`SourceControlRetargeting`). No git runs in the work service: the agent commits and pushes its task's
branch from its own sandbox, and the forge merges it. No sandbox has to be alive at QA or at Done.

**Who acts.** Each call runs in a worker thread with the `CallContext` of the work operation (`asyncio.to_thread`
copies it): at QA the person who moved the task, or the person a run acts for; at Done the person who moved it, who
needs `source_control:Merge`; the pull request refresh as the work service's account. No token passes here:
`source_control` holds each forge's login, and IAM decides each step.

**Repositories.** A project names its repository by its `source_control` id (`acme/app` on the default forge,
`github:acme/app` on a named forge): every call takes that id as it is, and `source_control` routes it to its forge.

**The scan.** Before a pull request opens and before anything merges, the files a branch changes since its target are
scanned for the values of the secrets given to the project's agents (`SecretScan`): the lines each patch adds, or the
whole file as the branch has it when the forge gives no patch (a binary file, a diff too large). A value found stops it
with the secret's name and the file, never the value."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Sequence
from typing import Any, Protocol, TypeVar

from naas_abi_core.services.iam.IAMPorts import IAMError, PermissionDeniedError
from naas_abi_core.services.source_control.opener import opener_of, with_opener
from naas_abi_core.services.source_control.SourceControlPorts import (
    CHECK_FAILURE,
    CHECK_PENDING,
    PROPOSAL_CLOSED,
    PROPOSAL_MERGED,
    PROPOSAL_OPEN,
    Branch,
    BranchNameConflictError,
    BranchNotFoundError,
    Check,
    ContentEntry,
    Diff,
    DiffFile,
    FileContent,
    MergeBlockedError,
    MergeConflictError,
    MergeResult,
    Proposal,
    ProposalHeadChangedError,
    ProposalMergedElsewhereError,
    ProposalMergedError,
    ProposalNotFoundError,
    ProposalTargetChangedError,
    RepoNotFoundError,
    SourceControlError,
)
from naas_abi_core.services.work.runs.domain.models import (
    CheckState,
    DiscardResult,
    DiscardSpec,
    ForgeFound,
    ForgeInfo,
    GitRefused,
    HeadNotReviewed,
    LandingFailed,
    LandResult,
    LandSpec,
    MergedResult,
    MergedSpec,
    NotPushed,
    ProjectInfo,
    PullCheck,
    PullChecksFailed,
    PullConflict,
    PullFailed,
    PullGone,
    PullHeadChanged,
    PullState,
    PullStatus,
    PullUnreachable,
    PushResult,
    PushSpec,
    RetargetRefused,
    RetargetResult,
    RetargetSpec,
    SecretFound,
    SecretsUnopened,
    forge_says,
)
from naas_abi_core.services.work.runs.domain.scan import (
    added_lines,
    secrets_in_files,
    too_many_files,
    unreadable_file,
    unscannable,
)
from naas_abi_core.services.work.runs.ports import SecretScan

log = logging.getLogger(__name__)

REMOVED = ("removed", "deleted")

T = TypeVar("T")

NO_REPOSITORY = "The project names no repository: name one to land its tasks."
UNANSWERED = "The forge did not answer: Retry once it does."
SKIPPED = {
    "skipped",
    "neutral",
}  # a successful check's conclusions that mean it did not run
SHORT = 8


def not_pushed(branch: str, repository: str) -> str:
    return (
        f"The agent did not push its branch {branch} to {repository}: push it from the task's sandbox "
        "(`git push -u origin HEAD`), then Retry."
    )


class SourceControl(Protocol):
    """The `source_control` service, as landing uses it."""

    def list_branches(self, *, repo_id: str) -> list[Branch]: ...

    def create_branch(self, *, repo_id: str, name: str, from_ref: str) -> Branch: ...

    def delete_branch(self, *, repo_id: str, name: str) -> None: ...

    def get_diff(self, *, repo_id: str, base: str, head: str) -> Diff: ...

    def list_contents(
        self, *, repo_id: str, path: str = "", ref: str | None = None
    ) -> list[ContentEntry]: ...

    def get_file(
        self, *, repo_id: str, path: str, ref: str | None = None
    ) -> FileContent: ...

    def create_proposal(
        self,
        *,
        repo_id: str,
        title: str,
        body: str,
        source_branch: str,
        target_branch: str,
        reviewers: list[str] | None = None,
    ) -> Proposal: ...

    def update_proposal(
        self,
        *,
        repo_id: str,
        number: int,
        state: str | None = None,
        target_branch: str | None = None,
        title: str | None = None,
        body: str | None = None,
    ) -> Proposal: ...

    def list_proposals(
        self, *, repo_id: str, state: str = "open"
    ) -> list[Proposal]: ...

    def get_proposal(self, *, repo_id: str, number: int) -> Proposal: ...

    def list_checks(self, *, repo_id: str, number: int) -> list[Check]: ...

    def add_comment(
        self,
        *,
        repo_id: str,
        number: int,
        body: str,
        path: str | None = None,
        line: int | None = None,
    ) -> Any: ...

    def merge(
        self,
        *,
        repo_id: str,
        number: int,
        method: str = "merge",
        head_sha: str | None = None,
        target_branch: str | None = None,
    ) -> MergeResult: ...


async def _as_caller(call: Callable[[], T]) -> T:
    """`call` in a worker thread, with the caller's `CallContext`."""
    return await asyncio.to_thread(call)


def _unreachable(exc: BaseException) -> bool:
    """The forge, or what reaches it, did not answer: no connection, a timeout, a gateway error. A refusal by IAM is an
    answer (`PermissionDeniedError` is a `PermissionError`, so an `OSError`): a Retry gets it again."""
    if isinstance(exc, IAMError):
        return False
    if isinstance(exc, (OSError, TimeoutError)):
        return True
    return isinstance(exc, SourceControlError) and exc.status in (502, 503, 504)


def pushed_since(branch: str, approved: str, head: str | None) -> str:
    """Why a branch pushed to after its approval lands nothing."""
    was = f"at {approved[:SHORT]}" if approved else "not on the forge"
    now = f"at {head[:SHORT]}" if head else "gone"
    return (
        f"{branch} was {was} when its landing was approved and is {now}, so nothing merged: read what changed, then "
        "Retry to land it."
    )


def merged_into_another(branch: str, number: int, base: str, said: Exception) -> str:
    """Why a landing failed whose proposal merged, but not into `base`: its code is on the forge, on another branch."""
    return (
        f"PR #{number} merged, but not into {base}: the code of {branch} is on the other branch now ({said}). Undo it "
        f"there if it must not stay, then Retry to land it on {base}."
    )


def _branches(source_control: SourceControl, repository: str) -> dict[str, str]:
    return {
        branch.name: branch.commit_sha
        for branch in source_control.list_branches(repo_id=repository)
    }


def _open_one(
    source_control: SourceControl, repository: str, head: str, base: str
) -> Proposal | None:
    for proposal in source_control.list_proposals(repo_id=repository, state="open"):
        if proposal.source_branch == head and proposal.target_branch == base:
            return proposal
    return None


# Forges


def _check(check: Check) -> PullCheck:
    """A check as the domain names its state, as the forges' adapters map them: a success whose conclusion says it did
    not run is skipped."""
    if check.status == CHECK_FAILURE:
        state = CheckState.FAILING
    elif check.status == CHECK_PENDING:
        state = CheckState.PENDING
    elif (check.conclusion or "").lower() in SKIPPED:
        state = CheckState.SKIPPED
    else:
        state = CheckState.PASSING
    return PullCheck(check.name, state)


STATES = {
    PROPOSAL_OPEN: PullState.OPEN,
    PROPOSAL_MERGED: PullState.MERGED,
    PROPOSAL_CLOSED: PullState.CLOSED,
}


def _status(proposal: Proposal, checks: Sequence[Check]) -> PullStatus:
    """`mergeable` is True when the forge says the proposal merges, else None, never False: `source_control`'s
    `mergeable` is False for a conflict and for much else (a pipeline still running, approvals missing, a draft, a forge
    still checking), so it can't say there is a conflict. A conflict shows when the merge is asked
    (`MergeConflictError`)."""
    state = STATES.get(proposal.state, PullState.CLOSED)
    return PullStatus(
        proposal.number,
        proposal.html_url,
        state,
        proposal.source_branch,
        proposal.target_branch,
        proposal.head_sha or "",
        True if state is PullState.OPEN and proposal.mergeable else None,
        tuple(_check(check) for check in checks),
    )


class SourceControlForges:
    """`Forges` on `source_control`: a pull request is a `source_control` proposal of the project's repository.

    `open_or_update` opens one only for a branch the repository has, gives back the open one for the same head and
    target when there is one, and updates its title and body when they changed (`update_proposal`). `merge` reads the
    proposal and its checks first: a closed one is gone, a failing check is named, then the merge is pinned to the head
    commit (`merge(head_sha=...)`). `close`, `reopen` and `set_base` are `update_proposal`; a close posts its comment
    first."""

    def __init__(
        self, source_control: SourceControl, merge_method: str = "merge"
    ) -> None:
        """`merge_method`: how the forge merges (`merge`, `squash` or `rebase`, as the repository allows)."""
        self._source_control = source_control
        self._method = merge_method

    async def detect(self, project: ProjectInfo) -> ForgeFound:
        if project.forge is None:
            return ForgeFound(reason=NO_REPOSITORY)
        return ForgeFound(project.forge)

    async def open_or_update(
        self, forge: ForgeInfo, head: str, base: str, title: str, body: str
    ) -> PullStatus:
        repo = forge.repository

        def call() -> PullStatus:
            if head not in _branches(self._source_control, repo):
                raise PullFailed(f"{head} isn't in {repo}: push it first.")
            proposal = _open_one(self._source_control, repo, head, base)
            if proposal is None:
                proposal = self._source_control.create_proposal(
                    repo_id=repo,
                    title=title,
                    body=body,
                    source_branch=head,
                    target_branch=base,
                )
                return _status(proposal, self._checks(repo, proposal.number))
            # The line that names the person the forge's own account opened it for stays.
            text = with_opener(body, opener_of(proposal.body))
            if (proposal.title, proposal.body) != (title, text):
                proposal = self._source_control.update_proposal(
                    repo_id=repo, number=proposal.number, title=title, body=text
                )
            return _status(proposal, self._checks(repo, proposal.number))

        return await self._pull(call, repo)

    async def pull_request(self, forge: ForgeInfo, number: int) -> PullStatus:
        repo = forge.repository

        def call() -> PullStatus:
            proposal = self._source_control.get_proposal(repo_id=repo, number=number)
            return _status(proposal, self._checks(repo, number))

        return await self._pull(call, repo, number)

    async def merge(
        self, forge: ForgeInfo, number: int, head_commit: str, base: str
    ) -> None:
        repo = forge.repository

        def call() -> None:
            proposal = self._source_control.get_proposal(repo_id=repo, number=number)
            if proposal.state == PROPOSAL_CLOSED:
                raise PullGone(f"Pull request #{number} is closed.")
            if proposal.state == PROPOSAL_MERGED:
                raise PullFailed(f"Pull request #{number} is merged already.")
            failing = [
                check.name
                for check in self._source_control.list_checks(
                    repo_id=repo, number=number
                )
                if check.status == CHECK_FAILURE
            ]
            if failing:
                raise PullChecksFailed(
                    f"Pull request #{number} has failing checks: {', '.join(failing)}."
                )
            try:
                self._source_control.merge(
                    repo_id=repo,
                    number=number,
                    method=self._method,
                    head_sha=head_commit,
                    target_branch=base,
                )
            except ProposalHeadChangedError:
                raise PullHeadChanged(
                    f"Pull request #{number}'s head is not {head_commit[:SHORT]} any more: nothing merged."
                ) from None
            except ProposalTargetChangedError as moved:
                raise PullFailed(str(moved)) from None
            except MergeConflictError as conflict:
                raise PullConflict(
                    f"Pull request #{number} conflicts with {proposal.target_branch}.",
                    str(conflict),
                ) from None
            except MergeBlockedError as blocked:
                raise PullFailed(str(blocked)) from None

        await self._pull(call, repo, number)

    async def close(self, forge: ForgeInfo, number: int, comment: str | None) -> None:
        repo = forge.repository

        def call() -> None:
            proposal = self._source_control.get_proposal(repo_id=repo, number=number)
            if proposal.state != PROPOSAL_OPEN:
                return  # closed or merged already: nothing to do
            if comment:
                try:
                    self._source_control.add_comment(
                        repo_id=repo, number=number, body=comment
                    )
                except (SourceControlError, IAMError) as refused:
                    # The comment says why; the close is what counts.
                    log.info("no comment on PR #%s of %s: %s", number, repo, refused)
            self._source_control.update_proposal(
                repo_id=repo, number=number, state=PROPOSAL_CLOSED
            )

        await self._pull(call, repo, number)

    async def reopen(self, forge: ForgeInfo, number: int) -> None:
        repo = forge.repository

        def call() -> None:
            try:
                self._source_control.update_proposal(
                    repo_id=repo, number=number, state=PROPOSAL_OPEN
                )
            except ProposalMergedError:
                raise PullFailed(
                    f"Pull request #{number} was merged: it can't be reopened."
                ) from None

        await self._pull(call, repo, number)

    async def set_base(self, forge: ForgeInfo, number: int, base: str) -> None:
        repo = forge.repository

        def call() -> None:
            try:
                proposal = self._source_control.get_proposal(
                    repo_id=repo, number=number
                )
                if proposal.state != PROPOSAL_OPEN:
                    state = STATES.get(proposal.state, PullState.CLOSED).value
                    raise PullFailed(
                        f"Pull request #{number} is {state}: its base can't be changed."
                    )
                self._source_control.update_proposal(
                    repo_id=repo, number=number, target_branch=base
                )
            except ProposalMergedError:
                raise PullFailed(
                    f"Pull request #{number} is merged: its base can't be changed."
                ) from None

        await self._pull(call, repo, number)

    def _checks(self, repo: str, number: int) -> list[Check]:
        return self._source_control.list_checks(repo_id=repo, number=number)

    async def _pull(
        self, call: Callable[[], T], repo: str, number: int | None = None
    ) -> T:
        """`call` as the caller, its failures as the domain's `Pull*` errors."""
        try:
            return await _as_caller(call)
        except PullFailed:
            raise
        except (ProposalNotFoundError, RepoNotFoundError) as gone:
            what = f"Pull request #{number}" if number is not None else "It"
            raise PullGone(f"{what} isn't in {repo}.") from gone
        except Exception as exc:
            if _unreachable(exc):
                raise PullUnreachable("The forge did not answer.") from exc
            if isinstance(exc, (SourceControlError, IAMError)):
                raise PullFailed(str(exc) or type(exc).__name__) from exc
            raise


# Lands


class SourceControlLands:
    """`Lands` on `source_control`, forge only.

    - `push`: reads the head of the task's branch (`list_branches`): the agent pushed it, and nothing is pushed here. A
      branch the repository lacks is `unpushed` ("the agent did not push its branch"); one with nothing to bring to
      its target (`get_diff` of the target's head and the branch's) is `nothing`; a value of a secret in what it brings
      is `secrets_found`. A new-branch task's work goes to its new branch, made (or moved, while it is still at the
      commit the work service put it at, `lease`) at the branch's head; with `pin`, only while the branch is at that
      head (else HeadNotReviewed, and nothing is put there).
    - `land`: opens a pull request from the task's branch into its base and merges it at once, pinned to the head it
      read: Done with pull requests off, a subtask onto its family branch, a new-branch task onto its new branch. With
      `pin` (the head that was reviewed), a branch at another head, or gone, lands nothing (HeadNotReviewed), before
      anything else: not even "nothing to land". A base the repository lacks is made first from `create_from` (a family
      branch from its family's base). A conflict merges nothing (`conflict`): the task goes back to its builder. Then
      the task's branch is deleted.
    - `merged`: deletes the task's branch once its pull request merged; one gone already is fine. A branch that holds
      more than what merged stays (`unmerged`), and so does one someone pushed to since the work service last read it
      (`lease`).
    - `discard`: deletes the task's branch, and a new branch the task made that holds nothing its origin lacks. The
      landing service closes the pull request (`Forges.close`)."""

    def __init__(
        self,
        source_control: SourceControl,
        scan: SecretScan | None = None,
        merge_method: str = "merge",
    ) -> None:
        """`scan`: the secret scan; without it, no project has secrets and nothing is scanned."""
        self._source_control = source_control
        self._scan = scan
        self._method = merge_method

    async def push(self, spec: PushSpec) -> PushResult:
        repo = _repository(spec.repository)

        def read() -> tuple[str | None, str | None, Diff | None]:
            branches = _branches(self._source_control, repo)
            head, base = branches.get(spec.branch), branches.get(spec.base)
            if head is None or base is None:
                return head, base, None
            return head, base, self._diff(repo, base, head)

        head, base, diff = await self._landing(read)
        if head is None:
            return PushResult(unpushed=not_pushed(spec.branch, repo))
        if base is None or diff is None:
            return PushResult(
                commit=head,
                unpushed=f"{repo} has no branch {spec.base} to open a pull request into: that branch must exist there.",
                branch_commit=head,
            )
        if not diff.files and not diff.truncated:
            return PushResult(
                base=spec.base, commit=head, nothing=base, branch_commit=head
            )
        if found := await self._found(spec.project_id, repo, spec.branch, diff, head):
            return PushResult(secrets_found=found)
        if spec.pin is not None and head != spec.pin:
            raise HeadNotReviewed(None, spec.pin, head)
        target = spec.head or spec.branch
        commit = head
        if target != spec.branch:
            commit = await self._landing(
                lambda: self._put(repo, target, spec.branch, head, spec.lease)
            )
        return PushResult(
            head=target, base=spec.base, commit=commit, branch_commit=head
        )

    async def head(self, repository: str, branch: str) -> str | None:
        return await self._landing(
            lambda: _branches(self._source_control, repository).get(branch, "")
        )

    async def land(self, spec: LandSpec) -> LandResult:
        repo = _repository(spec.repository)
        if not spec.base:
            raise LandingFailed("The task has no branch to land on.")
        base = spec.base

        def read() -> tuple[str, str, Diff, str | None]:
            branches = _branches(self._source_control, repo)
            head = branches.get(spec.branch)
            if spec.pin is not None and head != spec.pin:
                # Before "nothing to land": a branch put back onto its base after the review isn't what was reviewed.
                raise HeadNotReviewed(None, spec.pin, head)
            if spec.approved is not None and (head or "") != spec.approved:
                raise LandingFailed(pushed_since(spec.branch, spec.approved, head))
            if head is None:
                raise NotPushed(not_pushed(spec.branch, repo))
            if (onto := branches.get(base)) is None:
                onto = self._made(repo, base, spec.create_from, branches)
            origin = branches.get(spec.made_from) if spec.made_from else None
            return head, onto, self._diff(repo, onto, head), origin

        head, onto, diff, origin = await self._landing(read)
        if not diff.files and not diff.truncated:
            note = await _as_caller(lambda: self._let_go(repo, spec.branch))
            if spec.new_branch and spec.lease is not None and onto == spec.lease:
                # QA put the new branch at the task's work: it is landed there already.
                return LandResult(
                    base,
                    commit=onto,
                    onto=origin if origin != onto else None,
                    note=note,
                )
            # Nothing to bring: nothing merges, and the branch goes.
            return LandResult(base, commit=onto, onto=onto, note=note)
        if found := await self._found(spec.project_id, repo, spec.branch, diff, head):
            return LandResult(base, secrets_found=found)

        def merge() -> LandResult:
            proposal = _open_one(self._source_control, repo, spec.branch, base)
            if proposal is None:
                proposal = self._source_control.create_proposal(
                    repo_id=repo,
                    title=spec.title or spec.branch,
                    body=spec.body,
                    source_branch=spec.branch,
                    target_branch=base,
                )
            try:
                self._source_control.merge(
                    repo_id=repo,
                    number=proposal.number,
                    method=self._method,
                    head_sha=head,
                    target_branch=base,
                )
            except MergeConflictError as conflict:
                return LandResult(
                    base,
                    conflict=True,
                    pull_number=proposal.number,
                    conflict_detail=forge_says(str(conflict)),
                )
            except ProposalHeadChangedError:
                moved = f"{spec.branch} moved after it was read at {head[:SHORT]}, so nothing merged"
                if spec.pin is None:
                    raise LandingFailed(
                        f"{moved}: Retry to land its new head."
                    ) from None
                try:
                    now = _branches(self._source_control, repo).get(spec.branch)
                except Exception as exc:
                    if not (
                        _unreachable(exc)
                        or isinstance(exc, (SourceControlError, IAMError))
                    ):
                        raise
                    # The forge said it moved: that stays the reason, and a Retry reads where it is now.
                    raise LandingFailed(
                        f"{moved}, and the forge did not say where it is now: Retry, which lands it only at the "
                        "head that was reviewed."
                    ) from None
                if now != spec.pin:
                    # Pushed to between the read and the merge: what it holds now was not reviewed.
                    raise HeadNotReviewed(None, spec.pin, now) from None
                raise LandingFailed(f"{moved}: Retry.") from None
            except ProposalMergedElsewhereError as elsewhere:
                raise LandingFailed(
                    merged_into_another(spec.branch, proposal.number, base, elsewhere)
                ) from None
            except (MergeBlockedError, ProposalTargetChangedError) as blocked:
                raise LandingFailed(
                    f"The forge refused to merge PR #{proposal.number}: {blocked}"
                ) from None
            landed = _branches(self._source_control, repo).get(base)
            return LandResult(
                base,
                commit=landed,
                onto=onto,
                pull_request=proposal.html_url,
                pull_number=proposal.number,
                # It merged: a branch the forge keeps is a note, never a failure, or each Retry would fail the same way.
                note=self._let_go(repo, spec.branch),
            )

        return await self._landing(merge)

    async def merged(self, spec: MergedSpec) -> MergedResult:
        repo = _repository(spec.repository)
        name = spec.head or spec.branch

        def call() -> MergedResult:
            branches = _branches(self._source_control, repo)
            target = branches.get(spec.base)
            current = branches.get(name)
            if current is None:
                return MergedResult(commit=target)  # gone already
            if spec.lease is not None and current != spec.lease:
                return MergedResult(
                    commit=target,
                    note=f"{name} stays on the forge: it moved past {spec.lease[:SHORT]}, the commit the work service "
                    "read, so it holds someone's work. Delete it there once it isn't needed.",
                )
            if (
                spec.lease is None
                and spec.merged is not None
                and current != spec.merged
                and self._diff(repo, spec.merged, current).files
            ):
                return MergedResult(
                    commit=target,
                    unmerged=f"{name} is at {current[:SHORT]} on the forge, past the {spec.merged[:SHORT]} that "
                    "merged",
                )
            return MergedResult(commit=target, note=self._let_go(repo, name))

        return await self._landing(call)

    async def discard(self, spec: DiscardSpec) -> DiscardResult:
        if spec.repository is None:
            return DiscardResult()  # nothing of it is on a forge
        repo = spec.repository

        def call() -> DiscardResult:
            self._delete(repo, spec.branch)
            if not spec.new_branch or not spec.base:
                return DiscardResult()
            branches = _branches(self._source_control, repo)
            made = branches.get(spec.base)
            origin = branches.get(spec.made_from) if spec.made_from else None
            if made is None:
                return DiscardResult()
            if origin is None or self._diff(repo, origin, made).files:
                return DiscardResult(
                    kept=f"{spec.base} stays: it holds work"
                    + (f" {spec.made_from} lacks." if spec.made_from else ".")
                )
            self._delete(repo, spec.base)
            return DiscardResult()

        return await self._landing(call)

    # The steps

    def _diff(self, repo: str, base: str, head: str) -> Diff:
        return self._source_control.get_diff(repo_id=repo, base=base, head=head)

    def _made(
        self,
        repo: str,
        base: str,
        create_from: str | None,
        branches: dict[str, str],
    ) -> str:
        """`base` made on the forge from `create_from`: its commit."""
        start = branches.get(create_from) if create_from else None
        if start is None:
            where = f" nor {create_from}, to make it from" if create_from else ""
            raise LandingFailed(f"{repo} has no branch {base}{where}.")
        try:
            return self._source_control.create_branch(
                repo_id=repo, name=base, from_ref=start
            ).commit_sha
        except BranchNameConflictError:  # made meanwhile
            return _branches(self._source_control, repo)[base]

    def _put(
        self, repo: str, name: str, branch: str, head: str, lease: str | None
    ) -> str:
        """Branch `name` holds `branch`'s work at `head`: made there when the repository lacks it, else, while it is
        still at `lease` (where the work service last put it), `branch` merges into it through a proposal pinned to
        `head`. It is never deleted: it is the head of the task's pull request, which GitHub and Forgejo close when its
        head branch goes, and don't open again when it comes back. Its commit after."""
        current = _branches(self._source_control, repo).get(name)
        if current is None:
            return self._source_control.create_branch(
                repo_id=repo, name=name, from_ref=head
            ).commit_sha
        if current == head:
            return head
        if current != lease:
            raise GitRefused(
                f"{name} on the forge is at {current[:SHORT]}, which the work service did not put there: it holds "
                "someone's work, so it isn't moved."
            )
        if not self._diff(repo, current, head).files:
            return current  # it holds the work already
        proposal = _open_one(self._source_control, repo, branch, name)
        if proposal is None:
            proposal = self._source_control.create_proposal(
                repo_id=repo,
                title=f"{branch} onto {name}",
                body=f"The work of {branch}, onto {name}.",
                source_branch=branch,
                target_branch=name,
            )
        try:
            self._source_control.merge(
                repo_id=repo,
                number=proposal.number,
                method=self._method,
                head_sha=head,
                target_branch=name,
            )
        except MergeConflictError as conflict:
            self._close(repo, proposal.number)
            said = forge_says(str(conflict))
            raise GitRefused(
                f"{branch} conflicts with {name} on the forge"
                + (f" ({said})" if said else "")
                + f": merge origin/{name} into {branch}, resolve the conflict, commit, and push the branch, then Retry."
            ) from None
        except ProposalHeadChangedError:
            raise LandingFailed(
                f"{branch} moved after it was read at {head[:SHORT]}, so {name} did not take it: Retry."
            ) from None
        except ProposalMergedElsewhereError as elsewhere:
            raise LandingFailed(
                merged_into_another(branch, proposal.number, name, elsewhere)
            ) from None
        except (MergeBlockedError, ProposalTargetChangedError) as blocked:
            raise LandingFailed(
                f"The forge refused to merge {branch} into {name} (PR #{proposal.number}): {blocked}"
            ) from None
        return _branches(self._source_control, repo)[name]

    def _close(self, repo: str, number: int) -> None:
        """The proposal that brought a branch onto a new branch closed, best effort: the next push opens another."""
        try:
            self._source_control.update_proposal(
                repo_id=repo, number=number, state=PROPOSAL_CLOSED
            )
        except Exception as exc:
            if not (
                _unreachable(exc) or isinstance(exc, (SourceControlError, IAMError))
            ):
                raise
            log.info("proposal #%s of %s stays open: %s", number, repo, exc)

    def _delete(self, repo: str, name: str) -> None:
        try:
            self._source_control.delete_branch(repo_id=repo, name=name)
        except BranchNotFoundError:
            pass  # gone already

    def _let_go(self, repo: str, name: str) -> str | None:
        """The task's branch deleted once its work landed: None, or why it stays (a protected branch, a delete the
        caller may not make, a forge that did not answer) as a note."""
        try:
            self._delete(repo, name)
        except Exception as exc:
            if not (
                _unreachable(exc) or isinstance(exc, (SourceControlError, IAMError))
            ):
                raise
            if _unreachable(exc):
                why = "the forge did not answer"
            elif isinstance(exc, PermissionDeniedError):
                # Merged by hand: the refresh finishes the landing as the work service's account, which only reads.
                why = "the account that finished the landing may not delete a branch there"
            else:
                why = str(exc)
            return (
                f"{name} stays on the forge: it could not be deleted ({why or type(exc).__name__}). Delete it there "
                "once it isn't needed."
            )
        return None

    async def _found(
        self, project_id: int, repo: str, branch: str, diff: Diff, head: str
    ) -> tuple[SecretFound, ...]:
        """The secrets whose value is in what the branch brings. A file list the forge cut stops it: a file it left
        out could hold one."""
        if self._scan is None:
            return ()
        if diff.truncated:
            raise LandingFailed(too_many_files(branch))
        files = await self._landing(lambda: self._texts(repo, diff, head))
        try:
            return await secrets_in_files(self._scan, project_id, files, head, branch)
        except SecretsUnopened as unopened:
            raise LandingFailed(unscannable(unopened.reasons)) from None

    def _texts(self, repo: str, diff: Diff, head: str) -> list[tuple[str, str]]:
        """What each file the branch changes brings, each path once: the lines its patch adds, or the whole file at
        `head` when the forge gave no patch, or one with no hunk (a binary file), or more than one entry (Forgejo lists
        a file once for each commit that changes it, with no patch). A file every entry removes brings nothing, and so
        does one that is not at `head` (added, then removed or renamed): it isn't in what lands."""
        entries: dict[str, list[DiffFile]] = {}
        for file in diff.files:
            entries.setdefault(file.path, []).append(file)
        texts: list[tuple[str, str]] = []
        for path, files in entries.items():
            if all(file.status in REMOVED for file in files):
                continue
            only = files[0] if len(files) == 1 else None
            if (
                only is not None
                and only.patch is not None
                and (added := added_lines(only.patch)) is not None
            ):
                texts.append((path, added))
                continue
            if (text := self._at(repo, path, head)) is not None:
                texts.append((path, text))
        return texts

    def _at(self, repo: str, path: str, head: str) -> str | None:
        """`path`'s text at `head`, or None when `head` has no such file. The forges give a missing file as a missing
        repository (`RepoNotFoundError`): the root of `head` answering says the repository and `head` are there, so only
        the file is missing. Else the error stands, and the landing stops. A file with a size but no text and no bytes
        (GitHub's blob API can give no content) can't be scanned: it stops the landing (`LandingFailed`)."""
        try:
            content = self._source_control.get_file(repo_id=repo, path=path, ref=head)
        except RepoNotFoundError:
            self._source_control.list_contents(repo_id=repo, path="", ref=head)
            return None
        text = content.text
        if text is None and content.data is not None:
            text = content.data.decode("utf-8", errors="replace")
        if text is None and content.size != 0:
            raise LandingFailed(unreadable_file(path))
        return text or ""

    async def _landing(self, call: Callable[[], T]) -> T:
        """`call` as the caller, its failures as the landing's: GitRefused and LandingFailed as they are, the forge's
        refusals as LandingFailed with its reason."""
        try:
            return await _as_caller(call)
        except LandingFailed:
            raise
        except Exception as exc:
            if _unreachable(exc):
                raise LandingFailed(UNANSWERED) from exc
            if isinstance(exc, (SourceControlError, IAMError)):
                raise LandingFailed(
                    f"The forge refused it: {exc or type(exc).__name__}"
                ) from exc
            raise


def _repository(repository: str | None) -> str:
    if repository is None:
        raise LandingFailed(NO_REPOSITORY)
    return repository


# Retargeting


class SourceControlRetargeting:
    """`Retargeting` on `source_control`: the branch a started task's work lands on now must be in the repository
    (`list_branches`), or, with `create`, is made there from the old base. The change is then recorded by the board
    and the runs; an open pull request of the task moves onto it (`PullRequestService.rebase`, `set_base`). An undo
    deletes a branch the change made, while it is still where it was made."""

    def __init__(self, source_control: SourceControl) -> None:
        self._source_control = source_control

    async def retarget(self, spec: RetargetSpec) -> RetargetResult:
        if spec.repository is None:
            raise RetargetRefused(NO_REPOSITORY)
        repo = spec.repository
        new = spec.new.removeprefix("origin/")
        old = spec.old.removeprefix("origin/")

        def call() -> RetargetResult:
            branches = _branches(self._source_control, repo)
            if spec.undo:
                if spec.made is not None and branches.get(new) == spec.made:
                    self._source_control.delete_branch(repo_id=repo, name=new)
                return RetargetResult(new)
            if new in branches:
                return RetargetResult(new)
            if not spec.create:
                raise RetargetRefused(
                    f"{repo} has no branch {new}: pick a branch it has, or a new branch."
                )
            start = branches.get(old)
            if start is None:
                raise RetargetRefused(f"{repo} has no branch {old} to make {new} from.")
            made = self._source_control.create_branch(
                repo_id=repo, name=new, from_ref=start
            )
            return RetargetResult(new, made=made.commit_sha)

        try:
            return await _as_caller(call)
        except RetargetRefused:
            raise
        except Exception as exc:
            if _unreachable(exc):
                raise RetargetRefused(
                    "The forge did not answer: try again once it does."
                ) from exc
            if isinstance(exc, (SourceControlError, IAMError)):
                raise RetargetRefused(
                    f"The forge refused it: {exc or type(exc).__name__}"
                ) from exc
            raise

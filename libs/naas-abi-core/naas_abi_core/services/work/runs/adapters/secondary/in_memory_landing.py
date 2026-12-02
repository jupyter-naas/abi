from collections.abc import AsyncIterator, Iterable
from typing import Any

from naas_abi_core.services.work.runs.domain.models import (
    BaseFollow,
    BranchPush,
    Checkout,
    CommitChange,
    GitRefused,
    GitTimedOut,
    LandResult,
    WorkGone,
)


class InMemoryLanding:
    """git as the Lander sees it, for tests: it records each step in `calls` and answers what it was set up with. The
    step named in `fail` raises GitRefused, the one named in `gone` WorkGone (`fail="fetch_timed_out"`: the fetch times
    out). The base tracks no remote branch unless `tracked` names one: then landing goes onto the remote's base."""

    def __init__(
        self,
        branch: str | None = "main",
        uncommitted: Iterable[str] = (),
        conflicts: Iterable[str] = (),
        upstream: str | None = "origin/main",
        fail: str | None = None,
        changes: Iterable[CommitChange] = (),
        gone: str | None = None,
        earlier: LandResult | None = None,
        pushed: BranchPush | None = None,
        kept: str | None = None,
        pushed_before: BranchPush | None = None,
        opened: bool = False,
        in_the_way: Iterable[str] = (),
        target: tuple[str, str] | None = ("origin", "main"),
        remote_has: bool = True,
        range: tuple[str | None, str | None] = ("0dd5", "c0ffee"),
        stayed: str | None = None,
        unmerged: str | None = None,
        ahead: tuple[int, str | None] = (1, None),
        tracked: tuple[str, str] | None = None,
        follow: BaseFollow | None = None,
        heads: dict[str, Any] | None = None,
    ) -> None:
        self.ahead_of = ahead  # the branch's commits that neither target has, and the target that holds it when none
        self.tracked = (
            tracked  # the remote and branch the base tracks; None: it tracks none
        )
        self.followed = follow or BaseFollow(
            "c0ffee"
        )  # how the local base followed a landing on its remote branch
        # What `head` answers, by ref: the checkout's HEAD is the rebased branch; "0dd5" for the others. GitRefused as
        # a value: that ref fails.
        self.heads: dict[str, Any] = {"HEAD": "c0ffee", **(heads or {})}
        self.unmerged = (
            unmerged  # what the branch holds that the merged pull request doesn't
        )
        self.range = range  # where a rebase merge put the branch's commits: the commit before them and the last
        self.stayed = stayed  # why the remote copy of the branch stayed
        self.target = target  # where a pull request into the base goes: the remote and its branch; None: no remote
        self.on_remote = remote_has
        self.opened = (
            opened  # the family branch is checked out in the parent's checkout
        )
        self.blocking = tuple(in_the_way)  # files there a fast-forward would overwrite
        self.branch = branch
        self.pushed = pushed or BranchPush(
            "origin/12-fix-login", "https://github.com/acme/web/pull/new/12-fix-login"
        )
        self.pushed_before = pushed_before  # what a new branch kept of its latest push
        self.kept = kept  # why a new branch stays with discarded work
        self.gone = gone  # the step that finds the checkout gone, or its branch
        self.earlier = earlier  # a landing of the branch the base's history records
        self.changed = tuple(changes)
        self.dirty = tuple(uncommitted)
        self.conflicts = tuple(conflicts)
        self.upstream = upstream
        self.fail = fail
        self.calls: list[tuple[Any, ...]] = []
        self.asked: list[
            tuple[Any, ...]
        ] = []  # where the base's remote branch was asked for
        self.commits = [
            "be4e00"
        ]  # where the base is, each time it is read: the last one stays

    def _step(self, *call: Any) -> None:
        self.calls.append(call)
        if self.fail == call[0]:
            raise GitRefused(f"{call[0]} failed")
        if self.gone == call[0]:
            raise WorkGone(f"{call[0]} found it gone.")

    async def current_branch(self, repo: Checkout) -> str | None:
        self._step("current_branch", repo)
        return self.branch

    async def uncommitted(self, checkout: Checkout) -> tuple[str, ...]:
        self._step("uncommitted", checkout)
        return self.dirty

    async def rebase(self, checkout: Checkout, base: str) -> tuple[str, ...]:
        self._step("rebase", checkout, base)
        return self.conflicts

    async def head(self, repo: Checkout, ref: str) -> str:
        self._step("head", repo, ref)
        if self.heads.get(ref) is GitRefused:
            raise GitRefused("git failed without saying why.")
        return str(self.heads.get(ref, "0dd5"))

    async def tracks(self, project: Checkout, base: str) -> tuple[str, str] | None:
        # Asked before each landing and push: kept out of `calls`.
        self.asked.append(("tracks", project, base))
        return self.tracked

    async def mark_landing(
        self, project: Checkout, branch: str, upstream: str, onto: str, commit: str
    ) -> None:
        self._step("mark_landing", project, branch, upstream, onto, commit)

    async def push_landed(
        self, checkout: Checkout, remote: str, branch: str, source: str = "HEAD"
    ) -> None:
        self._step("push_landed", checkout, remote, branch, source)

    async def follow(self, project: Checkout, base: str, commit: str) -> BaseFollow:
        self._step("follow", project, base, commit)
        return self.followed

    async def fast_forward(self, project: Checkout, base: str, branch: str) -> str:
        self._step("fast_forward", project, base, branch)
        return "c0ffee"

    async def fast_forward_branch(
        self, project: Checkout, base: str, branch: str
    ) -> str:
        self._step("fast_forward_branch", project, base, branch)
        return "c0ffee"

    async def checked_out_in(
        self, project: Checkout, branch: str, checkout: Checkout
    ) -> bool:
        self._step("checked_out_in", project, branch, checkout)
        return self.opened

    async def in_the_way(self, checkout: Checkout, branch: str) -> tuple[str, ...]:
        self._step("in_the_way", checkout, branch)
        return self.blocking

    async def fast_forward_in(self, checkout: Checkout, branch: str) -> str:
        self._step("fast_forward_in", checkout, branch)
        return "d00d"

    async def commit_of(self, repo: Checkout, branch: str) -> str:
        self._step("commit_of", repo, branch)
        return self.commits.pop(0) if len(self.commits) > 1 else self.commits[0]

    async def move_back(
        self, repo: Checkout, branch: str, landed: str, before: str
    ) -> None:
        self._step("move_back", repo, branch, landed, before)

    async def push(self, project: Checkout, base: str) -> str | None:
        self._step("push", project, base)
        return self.upstream

    async def push_target(
        self, project: Checkout, start: str
    ) -> tuple[str, str] | None:
        self._step("push_target", project, start)
        return self.target

    async def remote_has(self, project: Checkout, remote: str, branch: str) -> bool:
        self._step("remote_has", project, remote, branch)
        return self.on_remote

    async def ahead(
        self, repo: Checkout, branch: str, refs: tuple[str, ...]
    ) -> tuple[int, str | None]:
        self._step("ahead", repo, branch, refs)
        return self.ahead_of

    async def push_branch(
        self,
        project: Checkout,
        remote: str,
        branch: str,
        head: str,
        lease: str | None,
    ) -> str:
        self._step("push_branch", project, remote, branch, head, lease)
        return "fe11ed"

    async def push_new(
        self,
        project: Checkout,
        branch: str,
        made_from: str | None,
        lease: str | None = None,
    ) -> BranchPush:
        self._step("push_new", project, branch, made_from)
        return self.pushed

    async def pushed_new(self, project: Checkout, branch: str) -> BranchPush | None:
        self._step("pushed_new", project, branch)
        return self.pushed_before

    async def fetch_target(
        self,
        project: Checkout,
        remote: str,
        branch: str,
        timeout: float | None = None,
    ) -> str:
        self._step("fetch_target", project, remote, branch)
        if self.fail == "fetch_timed_out":
            raise GitTimedOut("git didn't answer in 60 s.")
        return "7a2ge7"

    async def bring_up(self, project: Checkout, base: str, ref: str) -> str:
        self._step("bring_up", project, base, ref)
        return "7a2ge7"

    async def merged_range(
        self, project: Checkout, ref: str, branch: str
    ) -> tuple[str | None, str | None]:
        self._step("merged_range", project, ref, branch)
        return self.range

    async def unmerged_work(
        self,
        project: Checkout,
        checkout: Checkout,
        branch: str,
        merged: str | None,
    ) -> str | None:
        self._step("unmerged_work", project, checkout, branch, merged)
        return self.unmerged

    async def clean_up_merged(
        self, project: Checkout, checkout: Checkout, branch: str
    ) -> None:
        self._step("clean_up_merged", project, checkout, branch)

    async def delete_remote_branch(
        self,
        project: Checkout,
        remote: str,
        head: str,
        lease: str | None = None,
    ) -> str | None:
        self._step(
            "delete_remote_branch",
            project,
            remote,
            head,
            *([lease] if lease is not None else []),
        )
        return self.stayed

    async def drop_new_branch(self, project: Checkout, branch: str) -> str | None:
        self._step("drop_new_branch", project, branch)
        return self.kept

    async def clean_up(
        self, project: Checkout, checkout: Checkout, branch: str, base: str
    ) -> None:
        self._step("clean_up", project, checkout, branch, base)

    async def discard(self, project: Checkout, checkout: Checkout, branch: str) -> None:
        self._step("discard", project, checkout, branch)

    async def changes(
        self, repo: Checkout, base: str, branch: str
    ) -> AsyncIterator[CommitChange]:
        self._step("changes", repo, base, branch)
        for change in self.changed:
            yield change

    async def open_checkout(
        self, project: Checkout, checkout: Checkout, branch: str
    ) -> None:
        self._step("open_checkout", project, checkout, branch)

    async def landed_before(
        self, project: Checkout, branch: str, base: str
    ) -> LandResult | None:
        self._step("landed_before", project, branch, base)
        return self.earlier

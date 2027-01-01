"""Carries out a task's landing in git: rebase, fast-forward, push and clean up, through the `Landing` port. Not bound:
landing is forge only (`Lands` on `source_control`); tests and the git ports keep it."""

import dataclasses
import logging
from collections.abc import AsyncIterable

from naas_abi_core.services.work.runs.domain.models import (
    BaseFollow,
    BranchPush,
    Checkout,
    CommitChange,
    DiscardResult,
    DiscardSpec,
    GitRefused,
    GitTimedOut,
    LandingFailed,
    LandResult,
    LandSpec,
    MergedResult,
    MergedSpec,
    NotLanded,
    PushResult,
    PushSpec,
    SecretFound,
    WorkGone,
)
from naas_abi_core.services.work.runs.ports import BaseUpdates, Landing, SecretScan

log = logging.getLogger(__name__)

NAMED = 5  # files named in a refusal; the rest are counted
# Seconds a fetch before a landing or a pull request's push may take.
FETCH_TIMEOUT = 60.0
SHORT_COMMIT = 7  # a commit as a note names it


def _files(paths: tuple[str, ...]) -> str:
    named = ", ".join(paths[:NAMED])
    return f"{named} and {len(paths) - NAMED} more" if len(paths) > NAMED else named


def _uncommitted(paths: tuple[str, ...]) -> GitRefused:
    return GitRefused(
        f"The task's checkout has changes that aren't committed: {_files(paths)}. Commit or remove them, then Retry."
    )


PIN_REFUSED = (
    "This git lander can't hold a landing to the head that was reviewed, so nothing landed: land through source "
    "control."
)


class Lander:
    """Lands a task's branch onto the branch it was cut from, or throws its work away.

    It rebases the branch onto its base in the task's checkout, fast-forwards the base, pushes the base if it tracks a
    remote, then removes the task's checkout and its branch. A parent's family branch gets its checkout first when no
    agent opened one. The base is fast-forwarded in the project's checkout when that checkout has it checked out, and on
    its own otherwise, leaving the checkout as it is; then a push the remote rejects puts it back where it was. A
    checkout with changes that aren't committed is refused, so removing it loses nothing. A rebase conflict is aborted
    and reported: nothing lands. Just before that, the base is brought up to date with the remote branch it tracks, so
    the rebase puts the branch on what the remote has now and a push the remote moved on meanwhile isn't rejected. That
    is the `BaseUpdates` step; whatever comes of it, even a failure, landing goes on as it would without it, and a push
    the remote rejects anyway still sends the landing agent. Before the rebase, every commit that would land is scanned
    for the values of the project's secrets (`SecretScan`): one found is reported, naming the secret, the commit and the
    file, and nothing lands. Every step is safe to run again, so a landing that failed can be retried once its cause is fixed, and
    one that went through unheard is found landed.

    A task whose checkout went before it landed has one opened again on its branch first, when the branch is there.

    A new branch the task made is pushed with an upstream instead, for a pull request: the link the remote printed
    comes back with the landing, and with no remote to push it to, the reason. Discarding the task's work deletes that
    branch too, unless it holds work.

    A base that tracks a remote branch lands there first, whatever state the project's base is in: its remote branch is
    fetched (a fetch that fails goes on from the last one fetched), the commits the remote branch lacks are scanned, the
    branch is rebased onto it in the task's checkout and pushed from there (so the project's pre-push hook runs on what
    lands), then the project's base follows when git can. When it can't (files of the project's checkout in the way,
    commits the remote lacks, checked out in another checkout), the landing still went through, and its `note` says
    where the project's base stays, why, and how to update it. A push the remote rejects moves nothing local. Everything
    above stays as it was for a base that tracks no remote branch (a family branch, a local-only branch) and for a new
    branch.
    """

    def __init__(
        self,
        git: Landing,
        updates: BaseUpdates | None = None,
        fetch_timeout: float = FETCH_TIMEOUT,
        scan: SecretScan | None = None,
    ) -> None:
        """`updates`: brings a base that tracks no remote branch up to date before the rebase; without it the base is
        landed on as it is. `scan`: finds the values of the project's secrets in what would land; without it nothing is
        scanned."""
        self._git = git
        self._updates = updates
        self._fetch_timeout = fetch_timeout
        self._scan = scan

    async def head(self, repository: str, branch: str) -> str | None:
        """None: git lands the branch of the task's own checkout, which no one pushes to."""
        return None

    async def land(self, spec: LandSpec) -> LandResult:
        """It can't pin a landing to the head that was reviewed (`spec.pin`): a pinned spec lands nothing
        (LandingFailed). This git lander is not bound (landing goes through `SourceControlLands`)."""
        if spec.pin is not None:
            raise LandingFailed(PIN_REFUSED)
        checked_out = await self._git.current_branch(spec.project)
        base = spec.base or checked_out
        if base is None:
            raise GitRefused(
                "The project's checkout isn't on a branch: check out the branch to land onto, then Retry."
            )
        if (
            not spec.new_branch
            and (tracked := await self._git.tracks(spec.project, base)) is not None
        ):
            return await self._land_on_remote(
                spec, base, *tracked, here=checked_out == base
            )
        try:
            if spec.opens:
                # A parent's family branch, where its subtasks landed: no agent may have opened its checkout.
                await self._git.open_checkout(spec.project, spec.checkout, spec.branch)
            uncommitted = await self._git.uncommitted(spec.checkout)
        except WorkGone as gone:
            # Its checkout or family branch is gone: a landing that went through after the work service stopped waiting
            # for it leaves them so, and is in the base's history.
            if (
                landed := await self._git.landed_before(spec.project, spec.branch, base)
            ) is None:
                if spec.opens:
                    raise
                # Never landed, or built again since: the work is on its branch, when that is still there, and gets a
                # checkout again.
                try:
                    await self._git.open_checkout(
                        spec.project, spec.checkout, spec.branch
                    )
                except WorkGone:
                    raise gone from None  # no branch either: it is the checkout that is gone, as ever
                uncommitted = await self._git.uncommitted(spec.checkout)
            else:
                if landed.pushed_to is None:
                    # It may never have reached the remote. Only then: a push runs the project's pre-push hook again,
                    # even with nothing to push.
                    pushed = await self._push(spec, base)
                    landed = dataclasses.replace(
                        landed,
                        pushed_to=pushed.pushed_to,
                        pull_request=pushed.pull_request,
                        unpushed=pushed.unpushed,
                    )
                elif spec.new_branch:
                    # Pushed before the work service stopped waiting: the pull request link that push printed, as the
                    # branch kept it.
                    if (
                        kept := await self._git.pushed_new(spec.project, base)
                    ) is not None:
                        landed = dataclasses.replace(
                            landed, pull_request=kept.pull_request
                        )
                    else:
                        landed = dataclasses.replace(
                            landed,
                            unpushed=(
                                f"{base} was pushed to {landed.pushed_to} before the work service heard back, and its "
                                "pull request link wasn't kept: open the pull request from the forge."
                            ),
                        )
                await self._git.clean_up(spec.project, spec.checkout, spec.branch, base)
                return landed
        if uncommitted:
            raise _uncommitted(uncommitted)
        on_its_own = checked_out != base
        if on_its_own:
            # A base that is gone is refused here, with the reason, before the rebase fails on it.
            await self._git.commit_of(spec.project, base)
        await self._bring_up(spec.project, base)
        if self._scan is not None and (
            found := await secrets_in(
                self._git.changes(spec.checkout, base, spec.branch),
                self._scan,
                spec.project_id,
            )
        ):
            return LandResult(base, secrets_found=found)
        if conflicts := await self._git.rebase(spec.checkout, base):
            return LandResult(base, conflicts=conflicts)
        # What the fast-forward starts from (`onto`): the task's work is onto..commit, whatever landed before it.
        if on_its_own:
            onto, commit, pushed = await self._land_on_its_own(spec, base)
        else:
            onto = await self._git.head(spec.project, base)
            commit = await self._git.fast_forward(spec.project, base, spec.branch)
            pushed = await self._push(spec, base)
        if commit == onto:
            onto = await self._start_of_work(spec, base, onto)
        await self._git.clean_up(spec.project, spec.checkout, spec.branch, base)
        return LandResult(
            base,
            commit,
            pushed.pushed_to,
            onto=onto,
            pull_request=pushed.pull_request,
            unpushed=pushed.unpushed,
        )

    async def _start_of_work(self, spec: LandSpec, base: str, onto: str) -> str:
        """Where the task's work starts when this try didn't move the base. `onto == commit` is how a landing says its
        branch had nothing to land, so it stays so only then: a try before this one may have fast-forwarded the base and
        then failed (its push rejected, say), and the base's history says where that try moved it from."""
        earlier = await self._git.landed_before(spec.project, spec.branch, base)
        return (
            earlier.onto if earlier is not None and earlier.onto is not None else onto
        )

    async def _land_on_remote(
        self, spec: LandSpec, base: str, remote: str, name: str, here: bool
    ) -> LandResult:
        """Lands on the remote branch `base` tracks, then brings the project's base along when it can. `here`: the
        project's checkout has `base` checked out."""
        upstream, ref = f"{remote}/{name}", f"refs/remotes/{remote}/{name}"
        unfetched = await self._fetch(spec.project, remote, name)
        try:
            if spec.opens:
                await self._git.open_checkout(spec.project, spec.checkout, spec.branch)
            uncommitted = await self._git.uncommitted(spec.checkout)
        except WorkGone as gone:
            # A landing that went through after the work service stopped waiting for it is on the remote branch.
            if (
                landed := await self._git.landed_before(spec.project, spec.branch, base)
            ) is not None:
                return await self._finish(
                    spec,
                    base,
                    await self._pushed(spec, remote, name, landed),
                    ref,
                    here,
                )
            if spec.opens:
                raise
            try:  # never landed: opened again on its branch, when that is still there
                await self._git.open_checkout(spec.project, spec.checkout, spec.branch)
            except WorkGone:
                raise gone from None
            uncommitted = await self._git.uncommitted(spec.checkout)
        if uncommitted:
            raise _uncommitted(uncommitted)
        if (
            earlier := await self._git.landed_before(spec.project, spec.branch, base)
        ) is not None and earlier.pushed_to:
            # Pushed before, and nothing new since: no second push, which would run the pre-push hook again.
            return await self._finish(spec, base, earlier, ref, here)
        try:
            # Where the task's work starts: a try whose push the remote rejected moved nothing, here or on the remote,
            # so the remote branch is still where the work starts.
            onto = await self._git.head(spec.project, ref)
        except GitRefused:
            raise GitRefused(
                f"{upstream} was never fetched here, and fetching it failed: {unfetched} Fetch it, then Retry."
            ) from None
        if self._scan is not None and (
            found := await secrets_in(
                self._git.changes(spec.checkout, ref, spec.branch),
                self._scan,
                spec.project_id,
            )
        ):
            return LandResult(base, secrets_found=found, against=upstream)
        if conflicts := await self._git.rebase(spec.checkout, onto):
            return LandResult(base, conflicts=conflicts, against=upstream)
        commit = await self._git.head(spec.checkout, "HEAD")
        # An empty branch has nothing to push: its landing is onto itself.
        if commit != onto:
            await self._git.mark_landing(
                spec.project, spec.branch, upstream, onto, commit
            )
            await self._git.push_landed(spec.checkout, remote, name)
        return await self._finish(
            spec,
            base,
            LandResult(base, commit, upstream, onto=onto),
            ref,
            here,
            earlier,
        )

    async def _pushed(
        self, spec: LandSpec, remote: str, name: str, landed: LandResult
    ) -> LandResult:
        """A landing found whose push may never have gone through (one that moved the project's base first): its
        commit is pushed from the project's checkout."""
        if landed.pushed_to is not None or landed.commit is None:
            return landed
        await self._git.push_landed(spec.project, remote, name, landed.commit)
        return dataclasses.replace(landed, pushed_to=f"{remote}/{name}")

    async def _finish(
        self,
        spec: LandSpec,
        base: str,
        landed: LandResult,
        ref: str,
        here: bool,
        earlier: LandResult | None = None,
    ) -> LandResult:
        """The project's base follows the landing when it can, else the note says why; then the task's checkout and
        branch go, once the remote branch holds it. The remote branch holds the work (pushed now, before, or nothing to
        land): git failing to move the project's base or to remove the checkout and branch is a note, never a failed
        landing. A branch holding commits the remote branch lacks (made after the push) is NotLanded: the landing fails,
        and nothing is removed, so a Retry lands them. An empty branch (`commit == onto`) landed nothing, so the
        project's base has nothing to follow. `earlier`: a landing of a try that moved the project's base, and whose
        push never went through."""
        notes = []
        if landed.commit is not None and landed.commit != landed.onto:
            try:
                follow = await self._git.follow(spec.project, base, landed.commit)
            except LandingFailed as refused:
                log.warning(
                    "could not bring %s along in the checkout of project %s after landing %s: %s",
                    base,
                    spec.project_id,
                    spec.branch,
                    refused,
                )
                follow = BaseFollow(None, refused=str(refused))
            notes.append(self._stayed(base, landed, follow, ref, here, earlier))
        try:
            await self._git.clean_up(spec.project, spec.checkout, spec.branch, ref)
        except NotLanded:
            raise  # work the remote branch lacks: never a note telling to delete it
        except LandingFailed as refused:
            log.warning(
                "could not clean up after landing %s of project %s: %s",
                spec.branch,
                spec.project_id,
                refused,
            )
            notes.append(self._left(spec, landed, str(refused)))
        return dataclasses.replace(landed, note=" ".join(filter(None, notes)) or None)

    def _left(self, spec: LandSpec, landed: LandResult, why: str) -> str:
        """The checkout and the branch a landing couldn't remove, why, and how to remove them. The work is on the
        remote branch, so nothing is lost."""
        why = why.strip() or "git didn't say why."
        if not why.endswith((".", "!", "?")):
            why += "."
        where = landed.pushed_to or "its base"
        held = (
            f"It had nothing to land ({where} held all of it already)"
            if landed.commit == landed.onto
            else f"Its work is on {where}"
        )
        return (
            f"The work service couldn't remove the task's checkout and branch: {why} {held}, so remove its checkout, "
            f"and the branch with `git branch -D {spec.branch}` in the project's checkout."
        )

    def _stayed(
        self,
        base: str,
        landed: LandResult,
        follow: BaseFollow,
        ref: str,
        here: bool,
        earlier: LandResult | None,
    ) -> str | None:
        """Where the project's base stays, why and how to update it; None when it followed. The command to update it
        moves `base` itself: `pull` where the project's checkout has it checked out, a fetch into it where it
        doesn't."""
        if follow.followed:
            return None
        assert landed.commit is not None
        upstream = landed.pushed_to
        stays = (
            f"{base} in the project's checkout stays at {follow.commit[:SHORT_COMMIT]}"
            if follow.commit
            else f"{base} in the project's checkout wasn't updated"
        )
        remote, _, name = ref.removeprefix("refs/remotes/").partition("/")
        command = "git pull --ff-only" if here else f"git fetch {remote} {name}:{base}"
        update = f"Update it there with `{command}`"
        in_the_way = f"uncommitted files in the project's checkout are in the way: {_files(follow.in_the_way)}"
        if (
            follow.own_count
            and earlier is not None
            and earlier.commit is not None
            and follow.commit == earlier.commit
        ):
            # A try before this one moved the project's base to the task's own commits, then the remote rejected its
            # push: they landed now, rebased, so they are no work of the base's own.
            one = follow.own_count == 1
            lacking = (
                f"The commit {upstream} lacks there is"
                if one
                else f"The {follow.own_count} commits {upstream} lacks there are"
            )
            why = (
                f"a try before this one moved it there, then the remote rejected that try's push. {lacking} this task's "
                f"own, landed now as {landed.commit[:SHORT_COMMIT]}"
            ) + (f", and {in_the_way}." if follow.in_the_way else ".")
            once = " once the files are out of the way" if follow.in_the_way else ""
            how = (
                f"Don't push {'it' if one else 'them'}. Update {base} with `git pull --rebase`{once} (with {base} checked "
                "out there): git leaves out the commits that landed."
            )
        elif follow.own_count:
            listed = ", ".join(follow.own) + (
                ", ..." if follow.own_count > len(follow.own) else ""
            )
            many = (
                "1 commit" if follow.own_count == 1 else f"{follow.own_count} commits"
            )
            why = f"it has {many} {upstream} lacks ({listed})" + (
                f", and {in_the_way}." if follow.in_the_way else "."
            )
            once = " once the files are out of the way" if follow.in_the_way else ""
            how = (
                f"Put them on top with `git pull --rebase`{once} (with {base} checked out there), or push them. "
                "Nothing local is lost."
            )
        elif follow.in_the_way:
            why = f"{in_the_way}."
            how = f"{update} once they're out of the way."
        elif follow.elsewhere:
            why = f"it is checked out in another checkout, {follow.elsewhere}."
            how = "Update it there with `git pull --ff-only`."
        elif follow.missing:
            return f"Landed on {upstream} ({landed.commit[:SHORT_COMMIT]}). {stays}: the project's checkout has no branch {base}."
        else:
            why = follow.refused or "git didn't say why."
            how = f"{update}."
        return f"Landed on {upstream} ({landed.commit[:SHORT_COMMIT]}). {stays}: {why} {how}"

    async def _fetch(self, project: Checkout, remote: str, name: str) -> str | None:
        """The base's remote branch fetched before it is landed on; why not, when it couldn't be. The landing then goes
        on from the last one fetched, and a push the remote rejects sends the landing agent."""
        try:
            await self._git.fetch_target(project, remote, name, self._fetch_timeout)
        except GitTimedOut:
            why = f"it didn't finish in {self._fetch_timeout:g} s."
        except GitRefused as refused:
            why = str(refused)
        else:
            return None
        log.warning(
            "could not fetch %s/%s for project %s before landing: %s",
            remote,
            name,
            project.project_id,
            why,
        )
        return why

    async def _bring_up(self, project: Checkout, base: str) -> None:
        """The base brought up to date with its remote before it is landed on. Silent when it can't be: the landing goes
        on from the base as it is, and a push the remote rejects sends the landing agent as before."""
        if self._updates is None:
            return
        try:
            update = await self._updates.bring_up_to_date(project, base)
        # The step reports what git did; anything else must not stop a landing either.
        except Exception:
            log.exception(
                "could not bring %s up to date for project %s before landing",
                base,
                project.project_id,
            )
            return
        log.info(
            "%s of project %s before landing: %s%s",
            base,
            project.project_id,
            update.state.value,
            f" ({update.reason})" if update.reason else "",
        )

    async def push(self, spec: PushSpec) -> PushResult:
        """Pushes a task's branch for its pull request, where `base` is pushed to: no commit the target lacks may hold a
        value of the project's secrets, or nothing is pushed. The work in the task's checkout isn't touched: only what
        is committed goes. A project with no remote, or a remote without `base`, pushes nothing and says why; so does a
        branch with no commits ahead of `base`, naming the commit it was compared against.

        The remote's target is fetched first (or read as last fetched, when the remote doesn't answer), so the secret
        scan and the count read it as it is now. Both compare with the same branch: the remote's target, else the local
        base when it was never fetched here.

        Unlike `PushResult`'s contract, it gives no `commit` with `nothing` or `unpushed` and no `branch_commit`, so the
        head that was reviewed is not read there, and a pinned spec (`pin`) pushes nothing (LandingFailed): this git
        lander is not bound (landing pushes through `SourceControlLands`)."""
        if spec.pin is not None:
            raise LandingFailed(PIN_REFUSED)
        if spec.clean and (uncommitted := await self._uncommitted_in(spec.checkout)):
            raise _uncommitted(uncommitted)
        target = await self._git.push_target(spec.project, spec.base)
        compared: tuple[str, ...] = (f"refs/heads/{spec.base}",)
        if target is not None:
            remote, remote_base = target
            try:
                await self._git.fetch_target(
                    spec.project, remote, remote_base, timeout=self._fetch_timeout
                )
            except (GitRefused, GitTimedOut):
                log.info(
                    "could not fetch %s/%s before pushing %s: reading the last fetch",
                    remote,
                    remote_base,
                    spec.branch,
                )
            compared = (f"refs/remotes/{remote}/{remote_base}", *compared)
        if self._scan is not None:
            scanned = await self._scan_base(spec.project, spec.base, compared[0])
            if found := await secrets_in(
                self._git.changes(spec.project, scanned, spec.branch),
                self._scan,
                spec.project_id,
            ):
                return PushResult(secrets_found=found)
        if target is None:
            return PushResult(
                unpushed=f"The project has no remote to push {spec.branch} to: it has no `origin`, and {spec.base} tracks none."
            )
        if not await self._git.remote_has(spec.project, remote, remote_base):
            return PushResult(
                unpushed=f"`{remote_base}` isn't on `{remote}`: push it there first, or choose a target the remote has."
            )
        # A pull request of a branch with no commit its target lacks holds nothing, and forges refuse to open one. It is
        # counted as the forge counts it: against the remote's target, and against the local base only when the remote
        # has no such branch here.
        ahead, held_by = await self._git.ahead(spec.project, spec.branch, compared)
        if ahead == 0:
            why = f"No commits ahead of {remote_base}: nothing to land, so no pull request."
            return PushResult(remote, base=remote_base, unpushed=why, nothing=held_by)
        head = spec.head or spec.branch
        commit = await self._git.push_branch(
            spec.project, remote, spec.branch, head, spec.lease
        )
        return PushResult(remote, head, remote_base, commit)

    async def _scan_base(self, project: Checkout, base: str, ref: str) -> str:
        """What a branch's commits are scanned against: the remote's target `ref`, when it was fetched here; else
        `base`."""
        if ref.startswith("refs/heads/"):
            return base
        try:
            await self._git.head(project, ref)
        except GitRefused:
            return base  # never fetched
        return ref

    async def merged(self, spec: MergedSpec) -> MergedResult:
        """A task's pull request merged on its forge: fetch the target, fast-forward the project's (what it can't be
        told as a note, nothing is undone), then remove the task's checkout and the local and remote copies of the
        branch. A merged pull request is the proof the branch landed. Every step is safe to run again."""
        if unmerged := await self._git.unmerged_work(
            spec.project, spec.checkout, spec.branch, spec.merged
        ):
            return MergedResult(
                unmerged=unmerged
            )  # nothing is touched: removing the branch would lose it
        target = await self._git.push_target(spec.project, spec.base)
        notes: list[str] = []
        commit = onto = pushed_to = None
        if target is None:
            notes.append(
                f"The project has no remote to update {spec.base} from: it stays as it is."
            )
        else:
            remote, remote_base = target
            pushed_to, ref = (
                f"{remote}/{remote_base}",
                f"refs/remotes/{remote}/{remote_base}",
            )
            commit = await self._git.fetch_target(spec.project, remote, remote_base)
            try:
                onto, merged_commit = await self._git.merged_range(
                    spec.project, ref, spec.branch
                )
            except GitRefused:
                # Where they went can't be read: the landing records the target's head.
                onto = merged_commit = None
            commit = merged_commit or commit
            try:
                await self._git.bring_up(spec.project, spec.base, ref)
            except GitRefused as refused:
                notes.append(
                    f"{spec.base} in the project's checkout is behind {pushed_to}: {refused} Update it there yourself "
                    f"(`git pull --ff-only`, or `git fetch {remote} {remote_base}:{spec.base}` if {spec.base} isn't "
                    "checked out)."
                )
        await self._git.clean_up_merged(spec.project, spec.checkout, spec.branch)
        if target is not None and spec.head:
            # A courtesy: the pull request is merged and the project's checkout is up to date, whatever the remote says
            # now.
            try:
                stayed = await self._git.delete_remote_branch(
                    spec.project, target[0], spec.head, spec.lease
                )
            except GitRefused as refused:
                stayed = f"Couldn't delete {target[0]}/{spec.head}: {refused}"
            if stayed:
                notes.append(stayed)
        return MergedResult(commit, onto, pushed_to, " ".join(notes) or None)

    async def _uncommitted_in(self, checkout: Checkout) -> tuple[str, ...]:
        try:
            return await self._git.uncommitted(checkout)
        except WorkGone:
            return ()  # a family branch nobody opened a checkout for: nothing to lose there

    async def _push(self, spec: LandSpec, base: str) -> BranchPush:
        """The base pushed if it tracks a remote; a new branch the task made, with an upstream, for a pull request."""
        if spec.new_branch:
            return await self._git.push_new(
                spec.project, base, spec.made_from, spec.lease
            )
        return BranchPush(await self._git.push(spec.project, base))

    async def _land_on_its_own(
        self, spec: LandSpec, base: str
    ) -> tuple[str, str, BranchPush]:
        """Fast-forwards a base the project's checkout doesn't have checked out, then pushes it: where the base was
        just before, the commit it landed and where it was pushed. A push the remote rejects puts the base back where
        it was, so it can come up to date with its remote, which only fast-forwards it."""
        before = await self._git.commit_of(spec.project, base)
        family = spec.family_checkout
        if family is not None and await self._git.checked_out_in(
            spec.project, base, family
        ):
            # A subtask landing while its parent's agents work: the family branch moves inside the parent's checkout,
            # where its next agents find the work in place. Nothing is pushed: a family branch tracks no remote.
            return (
                before,
                await self._fast_forward_in(spec, base, family),
                BranchPush(None),
            )
        commit = await self._git.fast_forward_branch(spec.project, base, spec.branch)
        try:
            return before, commit, await self._push(spec, base)
        except GitRefused:
            try:
                await self._git.move_back(spec.project, base, commit, before)
            except GitRefused:
                log.warning(
                    "left %s where someone moved it after landing %s", base, spec.branch
                )
            raise

    async def _fast_forward_in(
        self, spec: LandSpec, base: str, family: Checkout
    ) -> str:
        """Fast-forwards the family branch inside its parent's checkout. A plain failure, not a git refusal, when local
        changes there would be overwritten: no landing agent can clear another task's checkout, so it names the files
        and what to do."""
        if in_the_way := await self._git.in_the_way(family, spec.branch):
            parent = (
                f"#{spec.family_task}'s"
                if spec.family_task is not None
                else "its parent's"
            )
            raise LandingFailed(
                f"{base} is checked out in {parent} checkout, where changes that aren't committed would be "
                f"overwritten by the subtask's work: {_files(in_the_way)}. Commit or discard them in {parent} "
                "checkout, then Retry."
            )
        return await self._git.fast_forward_in(family, spec.branch)

    async def discard(self, spec: DiscardSpec) -> DiscardResult:
        """Removes the task's checkout, uncommitted files included, and its branch, for good; then a new branch the
        task made, when it holds no work, or why it stays."""
        await self._git.discard(spec.project, spec.checkout, spec.branch)
        if spec.new_branch and spec.base:
            return DiscardResult(
                await self._git.drop_new_branch(spec.project, spec.base)
            )
        return DiscardResult()


SHORT = 12  # the commit ids a found secret names


async def secrets_in(
    changes: AsyncIterable[CommitChange], scan: SecretScan, project_id: int
) -> tuple[SecretFound, ...]:
    """Every secret of the project whose value a commit brings: in its message, or in a file it leaves holding the value
    when none of its parents' versions did. A value added in one commit and removed in the next is found in the first.
    Each once per commit and file, oldest commit first. The scan answers by name: no value is read here."""
    found: dict[SecretFound, None] = {}
    async for change in changes:
        now = await scan.held(project_id, [_text(change.content)])
        if not now:
            continue
        before = (
            set(await scan.held(project_id, [_text(b) for b in change.before]))
            if change.before
            else set()
        )
        for name in now:
            if name not in before:
                found[SecretFound(name, change.commit[:SHORT], change.path)] = None
    return tuple(found)


def _text(content: bytes) -> str:
    return content.decode("utf-8", errors="replace")

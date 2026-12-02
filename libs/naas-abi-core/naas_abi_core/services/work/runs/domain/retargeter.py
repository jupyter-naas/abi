"""Checks, in the project's checkout, that a started task's work can land on another branch, and remembers it."""

import logging

from naas_abi_core.services.work.branches import (
    choosable_branch,
    plain_branch,
    task_branch,
)
from naas_abi_core.services.work.runs.domain.models import (
    Checkout,
    RetargetRefused,
    RetargetResult,
    RetargetSpec,
)
from naas_abi_core.services.work.runs.ports import RetargetGit

log = logging.getLogger(__name__)

SHORT = 12  # the commit ids a refusal names
PICK = "Pick a branch that has it, or a new branch."


class Retargeter:
    """Moves a started task's landing onto another branch, without rewriting anything in a task's checkout.

    The branch is accepted when it holds where each of the task's work branches started from its old base (`git
    merge-base <branch> <old base>`, the old base's remote branch when the work was cut from that), so that the next
    landing's `git rebase <new branch>` replays only the task's own commits, and every commit its subtasks already
    landed on the old base, so the subtasks after them keep that work. Then each work branch remembers the new branch
    as its base (`branch.<branch>.work-base`), so a checkout reused for it reports that one. A branch only a remote has
    gets a local branch tracking it, as a build does; with `create`, a branch that doesn't exist yet is made at the
    commit the work was cut from, tracking nothing: the old base's remote branch when it was cut from that and that one
    holds the subtasks' landed work, else the old base when it holds that remote branch, else it is refused until the
    landed work is pushed. Where each work branch started is read against that remote branch whatever landed
    (`_started_from`). A branch made for a change that is refused is deleted again. An undo writes back the remote
    branch each work branch remembered, which the change removed."""

    def __init__(self, git: RetargetGit) -> None:
        self._git = git

    async def retarget(self, spec: RetargetSpec) -> RetargetResult:
        if spec.undo:
            await self._undo(spec)
            return RetargetResult(spec.new)
        repo = spec.project
        remotes = await self._git.remotes(repo)
        if not choosable_branch(spec.new, remotes):
            if not plain_branch(spec.new):
                raise RetargetRefused(
                    f"{spec.new!r} isn't a branch the work service can land on: use letters, digits, '.', '_', '/' and "
                    "'-'."
                )
            raise RetargetRefused(
                f"{spec.new} belongs to a task, and goes when that task lands: choose another branch to land on."
            )
        base, made = await self._branch(spec, remotes)
        try:
            # Read once: the branches checked are the branches told.
            branches = await self._present(repo, spec.branches)
            await self._check(spec, base, branches)
        except (
            Exception
        ):  # refused, or git failing in the check: the branch made for it goes
            await self._put_back(spec, [], {}, base, made)
            raise
        # What an undo writes back: the remote branch of the old base each one remembers, which this removes.
        remembered: list[tuple[str, str]] = []
        told: list[str] = []
        try:
            for branch in branches:
                if remote := await self._git.cut_remote(repo, branch):
                    remembered.append((branch, remote))
            for branch in branches:
                told.append(
                    branch
                )  # before the write: one that fails partway may have written the base
                await self._git.remember_base(repo, branch, base)
        except Exception:
            # git failed partway: what was written goes back, so the board, which hears a failure, has nothing to undo.
            await self._put_back(spec, told, dict(remembered), base, made)
            raise
        return RetargetResult(base, made, tuple(remembered))

    async def _put_back(
        self,
        spec: RetargetSpec,
        told: list[str],
        remotes: dict[str, str],
        base: str,
        made: str | None,
    ) -> None:
        """Each work branch told the new base remembers the old one and its remote branch again, and the branch this
        change made goes, whatever came of the writes before. Best effort: the failure that called it is the one
        reported."""
        repo = spec.project
        try:
            for branch in told:
                await self._git.remember_base(
                    repo, branch, spec.old, remotes.get(branch)
                )
        except Exception:
            log.exception(
                "could not put back the work branches of a change of base to %s in project %s",
                base,
                spec.project_id,
            )
        if made is not None:
            try:
                await self._git.delete_branch(repo, base, made)
            except Exception:
                log.exception(
                    "could not delete %s, made in project %s for a change of base that failed",
                    base,
                    spec.project_id,
                )

    async def _branch(
        self, spec: RetargetSpec, remotes: tuple[str, ...]
    ) -> tuple[str, str | None]:
        """The local branch to land on, and the commit of the one made for it, if it was."""
        repo, new = spec.project, spec.new
        if await self._git.has_branch(repo, new):
            return new, None
        remote = next(
            (
                r
                for r in sorted(remotes, key=len, reverse=True)
                if new.startswith(f"{r}/")
            ),
            None,
        )
        if remote is not None and await self._git.has_remote_branch(repo, new):
            name = new.removeprefix(f"{remote}/")
            if task_branch(name, remotes) or not plain_branch(name):
                raise RetargetRefused(
                    f"{new} belongs to a task, and goes when that task lands: choose another branch to land on."
                )
            if await self._git.has_branch(repo, name):
                return name, None
            return name, await self._git.track(repo, name, new)
        if not spec.create:
            raise RetargetRefused(
                f"The project has no branch {new}: fetch it there, or make a new branch."
            )
        if remote is not None:
            raise RetargetRefused(
                f"{new} reads as a branch of the remote {remote}: name the new branch without {remote}/."
            )
        for other in remotes:
            if await self._git.has_remote_branch(repo, f"{other}/{new}"):
                raise RetargetRefused(
                    f"{other} has a branch {new} already: pick {other}/{new} instead, so the two stay one branch."
                )
        await self._old_base(spec)
        return new, await self._git.create_branch(
            repo, new, await self._create_at(spec)
        )

    async def _check(self, spec: RetargetSpec, base: str, branches: list[str]) -> None:
        repo = spec.project
        if branches:
            await self._old_base(spec)
        old, ref = await self._started_from(spec)
        for branch in branches:
            start = await self._git.merge_base(repo, branch, ref)
            if start is None:
                raise RetargetRefused(
                    f"{branch} shares no commit with {old}, so the work service can't tell where its work started."
                )
            if not await self._git.holds(repo, base, start):
                raise RetargetRefused(
                    f"{base} doesn't hold {start[:SHORT]}, where {branch} started from {old}: landing there would bring "
                    f"{old}'s commits along. {PICK}"
                )
        for work in spec.landed:
            if not await self._git.holds(repo, base, work.commit):
                raise RetargetRefused(
                    f"{base} doesn't hold {work.commit[:SHORT]}, which #{work.task_id} landed on {spec.old}: the "
                    f"subtasks after it build on that work. {PICK}"
                )

    async def _started_from(self, spec: RetargetSpec) -> tuple[str, str]:
        """What the work branches were cut from, by name and as `merge_base` takes it: the old base's remote branch
        when they were and the project's checkout still has it, else the old base, which may be behind it."""
        if spec.old_remote and await self._git.has_remote_branch(
            spec.project, spec.old_remote
        ):
            return spec.old_remote, f"refs/remotes/{spec.old_remote}"
        return spec.old, spec.old

    async def _create_at(self, spec: RetargetSpec) -> str:
        """Where `create` makes the new branch: at the commit the work was cut from, holding the subtasks' landed work.
        The old base's remote branch when the work was cut from it and it holds that work; else the old base when it
        holds the remote branch; else neither holds the other's: refused, the landed work must be pushed first."""
        repo = spec.project
        name, ref = await self._started_from(spec)
        if ref == spec.old or all(
            [await self._git.holds(repo, ref, work.commit) for work in spec.landed]
        ):
            return ref
        if await self._git.holds(repo, spec.old, ref):
            return spec.old
        raise RetargetRefused(
            f"{name} lacks the work the subtasks landed on {spec.old}, and {spec.old} lacks {name}'s newer commits: "
            f"push {spec.old} first (rebased onto {name}), then make the new branch."
        )

    async def _old_base(self, spec: RetargetSpec) -> None:
        if not await self._git.has_branch(spec.project, spec.old):
            raise RetargetRefused(
                f"The project has no branch {spec.old} any more, so the work service can't tell where the work "
                "started from it."
            )

    async def _present(self, repo: Checkout, branches: tuple[str, ...]) -> list[str]:
        """The work branches the project's checkout still has: one gone has nothing left to land."""
        return [
            branch for branch in branches if await self._git.has_branch(repo, branch)
        ]

    async def _undo(self, spec: RetargetSpec) -> None:
        """Each work branch that remembers `new` remembers `old` again, and the branch the change made goes, unless it
        moved since."""
        repo = spec.project
        for branch in await self._present(repo, spec.branches):
            if await self._git.cut_from(repo, branch) == spec.new:
                await self._git.remember_base(
                    repo, branch, spec.old, dict(spec.remotes).get(branch)
                )
        if spec.made is not None:
            await self._git.delete_branch(repo, spec.new, spec.made)

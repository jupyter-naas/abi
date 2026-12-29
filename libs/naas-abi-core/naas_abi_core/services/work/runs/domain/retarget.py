"""Asks the project's checkout whether a started task's work can land on another branch, and has it remember so."""

import logging
from dataclasses import dataclass

from naas_abi_core.services.work.runs.domain.builds import build_to_land
from naas_abi_core.services.work.runs.domain.landing import discarded
from naas_abi_core.services.work.runs.domain.models import (
    LandedWork,
    LandingFailed,
    LandingStatus,
    RetargetRefused,
    RetargetResult,
    RetargetSpec,
    SandboxUnreachable,
)
from naas_abi_core.services.work.runs.ports import (
    LandingRepository,
    ProjectSource,
    Retargeting,
    RunRepository,
)

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RetargetChange:
    """A started task's work moving onto another branch to land on: a top-level task, with its subtasks when it is
    split."""

    task_id: int
    project_id: int
    old: str  # its base: the branch its work was cut from, or its family branch was
    new: str  # the branch you chose: a local one, one only a remote has (`origin/release-2.3`), or one to make
    create: bool = False
    family_branch: str | None = None  # its family branch: its subtasks' work is on it
    subtask_ids: tuple[int, ...] = ()
    old_remote: str | None = None  # the remote branch of `old` its work was cut from


class RetargetService:
    """Asks the project's checkout whether a task's work can land on another branch, and has it remember so.

    The work that must keep landing cleanly is each of its work branches that hasn't landed: the task's own, or its
    family branch; on a family without a family branch, each subtask's build branch. Every commit a subtask of such a
    family landed must be on the new branch too, so the subtasks after it keep its work."""

    def __init__(
        self,
        retargeter: Retargeting,
        runs: RunRepository,
        landings: LandingRepository,
        projects: ProjectSource | None = None,
    ) -> None:
        """`projects` names each project's repository, where `Retargeting` on `source_control` checks the branch;
        without it, the spec names none."""
        self._retargeter = retargeter
        self._runs = runs
        self._landings = landings
        self._projects = projects

    async def retarget(self, change: RetargetChange) -> RetargetResult:
        """Raises RetargetRefused with the reason: the check's, git's (git refusing or failing in the project's
        checkout), or that the project's checkout did not answer."""
        branches, landed = await self._work(change)
        spec = RetargetSpec(
            change.project_id,
            change.old,
            change.new,
            branches,
            landed,
            create=change.create,
            old_remote=change.old_remote,
            repository=await self._repository(change.project_id),
        )
        try:
            return await self._retargeter.retarget(spec)
        except SandboxUnreachable as error:
            raise RetargetRefused(
                "The project's checkout did not answer: try again once it does."
            ) from error
        except LandingFailed as error:  # GitRefused included
            raise RetargetRefused(
                f"git failed in the project's checkout: {error}"
            ) from error

    async def undo(self, change: RetargetChange, done: RetargetResult) -> None:
        """Puts back what an accepted change wrote, for one the board refused after: its work branches remember the old
        base again, and a branch made for it goes. Logged, never raised: the next build that reuses a checkout sends the
        base the task recorded."""
        try:
            branches, _ = await self._work(change)
            spec = RetargetSpec(
                change.project_id,
                change.old,
                done.base,
                branches,
                undo=True,
                made=done.made,
                remotes=done.remotes,
                repository=await self._repository(change.project_id),
            )
            await self._retargeter.retarget(spec)
        except Exception:
            log.exception(
                "could not undo moving #%s onto %s", change.task_id, done.base
            )

    async def _repository(self, project_id: int) -> str | None:
        if self._projects is None:
            return None
        forge = (await self._projects.project(project_id)).forge
        return forge.repository if forge is not None else None

    async def _work(
        self, change: RetargetChange
    ) -> tuple[tuple[str, ...], tuple[LandedWork, ...]]:
        """The work branches that haven't landed, and the commits the subtasks landed."""
        if change.family_branch is not None:
            # Its subtasks build on its family branch, and landed there: that branch is the whole job's work.
            return (change.family_branch,), ()
        branches: list[str] = []
        landed: list[LandedWork] = []
        for task_id in (change.task_id, *change.subtask_ids):
            landing = await self._landings.get(task_id)
            # One that finished with nothing on a branch (`TaskLanding.nothing`) has its work still.
            if (
                landing is not None
                and landing.status is LandingStatus.LANDED
                and landing.nothing is None
            ):
                if landing.commit and task_id != change.task_id:
                    landed.append(LandedWork(task_id, landing.commit))
                continue
            build = build_to_land(await self._runs.of_task(task_id))
            if (
                build is not None
                and build.branch
                and not discarded(landing, build)
                and build.branch not in branches
            ):
                branches.append(build.branch)
        return tuple(branches), tuple(landed)

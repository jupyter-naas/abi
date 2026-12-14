"""How the board moves a started task's work onto another branch, through the runs domain: `Retargeting` checks and
remembers the branch, then its sessions, its landing and its open pull request follow."""

from collections.abc import Callable

from naas_abi_core.services.work.board.domain.models import (
    InvalidTask,
    Retarget,
    Retargeted,
)
from naas_abi_core.services.work.runs.domain.landing import LandingService
from naas_abi_core.services.work.runs.domain.models import (
    RetargetRefused,
    RetargetResult,
)
from naas_abi_core.services.work.runs.domain.pull_requests import PullRequestService
from naas_abi_core.services.work.runs.domain.retarget import (
    RetargetChange,
    RetargetService,
)
from naas_abi_core.services.work.runs.domain.service import RunService


def _change(change: Retarget) -> RetargetChange:
    return RetargetChange(
        change.task_id,
        change.project_id,
        change.old,
        change.new,
        change.create,
        change.family_branch,
        change.subtask_ids,
        change.old_remote,
    )


class RunsRetargets:
    def __init__(
        self,
        retargets: Callable[[], RetargetService],
        sessions: Callable[[], RunService],
        landings: Callable[[], LandingService],
        pulls: Callable[[], PullRequestService] | None = None,
    ) -> None:
        """Each comes when first needed: the runs domain reads the board, so it is built after it. `pulls`: an open
        pull request of the task moves onto the new branch; without it, none is moved."""
        self._retargets = retargets
        self._sessions = sessions
        self._landings = landings
        self._pulls = pulls

    async def check(self, change: Retarget) -> Retargeted:
        try:
            result = await self._retargets().retarget(_change(change))
        except RetargetRefused as refused:
            raise InvalidTask(str(refused)) from refused
        except LookupError as missing:
            raise InvalidTask(f"Its project is gone: {missing}") from missing
        return Retargeted(result.base, result.made, result.remotes)

    async def undo(self, change: Retarget, done: Retargeted) -> None:
        await self._retargets().undo(
            _change(change), RetargetResult(done.base, done.made, done.remotes)
        )

    async def record(self, change: Retarget, done: Retargeted) -> None:
        # Each session's own lock only: nothing holds one while it waits for the board.
        await self._sessions().rebase(
            (change.task_id, *change.subtask_ids), change.old, done.base
        )

    async def follow(self, change: Retarget, done: Retargeted) -> None:
        # The landing service holds a task's lock while it reads the board: never under the board's lock.
        await self._landings().rebase(
            (change.task_id, *change.subtask_ids), change.old, done.base
        )
        if self._pulls is not None:
            # Only a top-level task has a pull request, into its target.
            await self._pulls().rebase((change.task_id,), done.base)

"""How the board reads builds and landings, from the runs domain, to decide whether a task's branch may still change."""

import asyncio
from collections.abc import Callable, Iterable

from naas_abi_core.services.work.board.adapters.secondary.target_refusals import (
    BUILD_CUTTING,
    DISCARDING,
    LANDING,
)
from naas_abi_core.services.work.board.domain.models import Built
from naas_abi_core.services.work.board.ports import TaskRepository
from naas_abi_core.services.work.runs.domain.models import (
    LandingStatus,
    Origin,
    Phase,
    Role,
    Run,
    RunStatus,
    is_real_run,
)
from naas_abi_core.services.work.runs.ports import LandingRepository, RunRepository


def _cutting(run: Run) -> bool:
    return (
        run.phase is Phase.BUILD
        and run.status is RunStatus.STARTING
        and bool(run.branch)
        and not run.session_id
    )


class RunsTargetRules:
    def __init__(
        self,
        runs: RunRepository,
        landings: LandingRepository | None = None,
        starting: Callable[[int], bool] = lambda task_id: False,
        tasks: TaskRepository | None = None,
    ) -> None:
        """`starting` says whether a landing of the task may be on its way but not recorded yet (the landing service's
        `landing_starting`). Without `landings`, no task is ever landing. Runs are read by the rule for readers: a run
        of a stage change counts once it is marked real, or once its task's card (from `tasks`) names it; without
        `tasks`, only once marked real."""
        self._runs = runs
        self._landings = landings
        self._starting = starting
        self._tasks = tasks

    async def _real(self, runs: Iterable[Run]) -> list[Run]:
        """The runs a reader takes as real, each task's card read once, and only for a run not marked real."""
        cards: dict[int, tuple[str, ...]] = {}
        real = []
        for run in runs:
            if not run.real:
                if self._tasks is None:
                    continue
                if run.task_id not in cards:
                    task = await self._tasks.get(run.task_id)
                    cards[run.task_id] = tuple(task.stage_ops) if task else ()
                if not is_real_run(run, cards[run.task_id]):
                    continue
            real.append(run)
        return real

    async def refusal(self, task_id: int) -> str | None:
        """A fresh build, still starting, is cutting the task's branch from its base: it records that base on the task
        once it has. A resume works on the branch it has, and a restart fails a start it cut short, so neither holds
        the branch."""
        runs = await self._real(await self._runs.of_task(task_id))
        cutting = any(_cutting(run) for run in runs)
        return BUILD_CUTTING if cutting else None

    async def refusals(
        self, task_ids: Iterable[int], project_ids: Iterable[int]
    ) -> dict[int, str]:
        """The live runs of the projects, which are few: a start in progress is one. A read by the ids of a whole
        board's tasks costs the store far more, for the same runs."""
        wanted = set(task_ids)
        live = await asyncio.gather(
            *(self._runs.live_of_project(project_id) for project_id in set(project_ids))
        )
        cutting = [
            run
            for runs in live
            for run in runs
            if run.task_id in wanted and _cutting(run)
        ]
        return {run.task_id: BUILD_CUTTING for run in await self._real(cutting)}

    async def landed(self, task_id: int) -> bool:
        latest = (
            await self._landings.get(task_id) if self._landings is not None else None
        )
        # One that finished with nothing on a branch (`TaskLanding.nothing`) has its work still.
        return (
            latest is not None
            and latest.status is LandingStatus.LANDED
            and latest.nothing is None
        )

    async def landing(self, task_id: int) -> str | None:
        """Its latest landing is landing or discarding, or one is on its way: it read the branch already."""
        latest = (
            await self._landings.get(task_id) if self._landings is not None else None
        )
        if latest is not None and latest.status is LandingStatus.DISCARDING:
            return DISCARDING
        if (
            latest is not None
            and latest.status is LandingStatus.LANDING
            or self._starting(task_id)
        ):
            return LANDING
        return None

    async def built(self, task_id: int) -> Built | None:
        """Its latest build the work service started that worked: on a branch of its own, it has that branch (a build
        whose sandbox never cut it, never started and recorded no base, built nothing); in the project's shared
        checkout, it has none. A start that failed before it ran built nothing either."""
        for run in await self._real(await self._runs.of_task(task_id)):
            if run.role is not Role.BUILDS or run.origin is not Origin.STARTED:
                continue
            if run.not_begun:
                continue  # it waits for a free place: it built nothing yet
            if run.branch is not None:
                if run.session_id or run.base:
                    return Built(run.branch)
                continue
            if run.status is not RunStatus.FAILED or run.session_id:
                return Built()
        return None

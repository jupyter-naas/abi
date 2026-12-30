"""Where tasks' work stands, from the runs domain's sessions, landings and pull requests."""

from collections.abc import Mapping, Sequence

from naas_abi_core.services.work.board.domain.models import (
    AgentAtWork,
    PullWork,
    Task,
    TaskWork,
)
from naas_abi_core.services.work.runs.domain.builds import build_to_land, has_landed
from naas_abi_core.services.work.runs.domain.models import (
    PullRequestRecord,
    Run,
    RunStatus,
    TaskLanding,
    is_real_run,
)
from naas_abi_core.services.work.runs.ports import (
    LandingRepository,
    PullRequestRepository,
    RunRepository,
)


class RunsLandingStatus:
    def __init__(
        self,
        runs: RunRepository,
        landings: LandingRepository,
        pulls: PullRequestRepository | None = None,
    ) -> None:
        self._runs = runs
        self._landings = landings
        self._pulls = pulls

    async def of(
        self, tasks: Sequence[Task], lands: Mapping[int, str | None]
    ) -> dict[int, TaskWork]:
        """Reads the runs, the landings and the pull requests of the tasks' projects, once each per project, however
        many tasks: the board asks on every snapshot. A run that isn't a session of its task yet (its card wasn't saved)
        is left out."""
        by_task = {task.id: task for task in tasks}
        sessions: dict[int, list[Run]] = {}
        landings: dict[int, TaskLanding] = {}
        pulls: dict[int, PullRequestRecord] = {}
        for project_id in sorted({task.project_id for task in tasks}):
            for run in await self._runs.of_project(project_id):  # newest first
                task = by_task.get(run.task_id)
                if task is not None and is_real_run(run, task.stage_ops):
                    sessions.setdefault(run.task_id, []).append(run)
            for found in await self._landings.of_project(project_id):
                landings[found.task_id] = found
            if self._pulls is not None:
                for record in await self._pulls.of_project(project_id):
                    pulls[record.task_id] = record
        work = {}
        for task in tasks:
            runs, landing = sessions.get(task.id, []), landings.get(task.id)
            build = build_to_land(runs)
            # A parent's family branch: the whole job, which it lands, with or without a build of its own.
            family = _parent_family_branch(task)
            landed = has_landed(
                task.stage, landing, runs, lands.get(task.id), family=family is not None
            )
            work[task.id] = TaskWork(
                branch=build.branch if build else family,
                base=(landing and landing.base)
                or (build and build.base)
                or (task.base if family else None),
                landing=landing.status.value if landing else None,
                onto=landing.onto if landing else None,
                commit=landing.commit if landing else None,
                landed=landed,
                landed_at=(landing.ended_at if landing else task.stage_since)
                if landed
                else None,
                sessions=sum(
                    r.status is not RunStatus.FAILED and not r.not_begun for r in runs
                ),
                agents=tuple(
                    AgentAtWork(r.agent, r.column, r.shown.value, r.ahead)
                    for r in runs
                    if r.live
                ),
                pushed_to=landing.pushed_to if landing else None,
                pull_request=landing.pull_request if landing else None,
                branch_note=landing.branch_note if landing else None,
                pull=_pull(pulls[task.id]) if task.id in pulls else None,
                pull_number=landing.pull_number if landing else None,
                waiting=landing.waiting if landing else None,
                landing_error=landing.error if landing else None,
                nothing=landing.nothing if landing and landed else None,
            )
        return work


def _parent_family_branch(task: Task) -> str | None:
    """As `parent_family_branch` reads a run's task: a parent's family branch, None for a subtask."""
    if task.parent_id is not None:
        return None
    return task.family_branch or None


def _pull(record: PullRequestRecord) -> PullWork:
    return PullWork(
        record.number,
        record.url,
        record.state.value if record.state else None,
        tuple((check.name, check.state.value) for check in record.checks),
        record.reason,
        record.failed,
    )

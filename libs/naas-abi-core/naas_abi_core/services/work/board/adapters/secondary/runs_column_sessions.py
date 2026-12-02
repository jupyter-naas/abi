"""How the board reads which agents of a task's column the work service started during its stay, from the runs
domain's sessions: what the votes of several agents per column wait for."""

from collections.abc import Iterable, Sequence

from naas_abi_core.services.work.board.domain.models import Task
from naas_abi_core.services.work.runs.domain.models import Origin, Run, is_real_run
from naas_abi_core.services.work.runs.ports import RunRepository


class RunsColumnSessions:
    def __init__(self, runs: RunRepository) -> None:
        self._runs = runs

    async def started(self, task: Task) -> dict[str, bool]:
        """A session counts for the stay once started or resumed since the task entered its column (`asked_at`, or when
        it was created for a start that failed first). A live one counts whenever it began: it is on its way out, or
        resuming for this stay. A run of a stage change counts once real (the rule for readers)."""
        return _started(task, await self._runs.of_task(task.id))

    async def started_of(self, tasks: Sequence[Task]) -> dict[int, dict[str, bool]]:
        """The sessions of these tasks, read once: the board asks on each build."""
        if not tasks:
            return {}
        sessions: dict[int, list[Run]] = {}
        for run in await self._runs.of_tasks(task.id for task in tasks):
            sessions.setdefault(run.task_id, []).append(run)
        return {task.id: _started(task, sessions.get(task.id, [])) for task in tasks}


def _started(task: Task, sessions: Iterable[Run]) -> dict[str, bool]:
    started: dict[str, bool] = {}
    for run in sessions:
        if (
            run.column != task.stage
            or run.origin is not Origin.STARTED
            or not run.agent
            or not is_real_run(run, task.stage_ops)
        ):
            continue
        at = max(run.started_at, run.asked_at or run.started_at)
        if run.live or task.stage_since is None or at >= task.stage_since:
            started[run.agent] = started.get(run.agent, False) or run.live
    return started

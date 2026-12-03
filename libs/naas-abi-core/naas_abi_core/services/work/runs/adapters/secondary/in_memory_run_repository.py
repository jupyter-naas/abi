import dataclasses
from collections.abc import Iterable

from naas_abi_core.services.work.runs.domain.models import Run, RunChanged


class InMemoryRunRepository:
    def __init__(self) -> None:
        self._runs: dict[str, Run] = {}

    async def save(self, run: Run) -> Run:
        there = self._runs.get(run.id)
        if (there.version if there is not None else 0) != run.version:
            raise RunChanged(f"The session {run.id} was saved since it was read.")
        saved = dataclasses.replace(run, version=run.version + 1)
        self._runs[run.id] = saved
        return saved

    async def get(self, run_id: str) -> Run | None:
        return self._runs.get(run_id)

    async def delete(self, run_id: str) -> None:
        self._runs.pop(run_id, None)

    async def of_task(self, task_id: int) -> list[Run]:
        return _newest_first(r for r in self._runs.values() if r.task_id == task_id)

    async def of_tasks(self, task_ids: Iterable[int]) -> list[Run]:
        wanted = set(task_ids)
        return _newest_first(r for r in self._runs.values() if r.task_id in wanted)

    async def of_project(self, project_id: int) -> list[Run]:
        return _newest_first(
            r for r in self._runs.values() if r.project_id == project_id
        )

    async def live_of_project(self, project_id: int) -> list[Run]:
        return [r for r in await self.of_project(project_id) if r.live]


def _newest_first(runs: Iterable[Run]) -> list[Run]:
    return sorted(runs, key=lambda r: (r.started_at, r.id), reverse=True)

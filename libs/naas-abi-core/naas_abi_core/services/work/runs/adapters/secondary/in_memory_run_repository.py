from naas_abi_core.services.work.runs.domain.models import Run


class InMemoryRunRepository:
    def __init__(self) -> None:
        self._runs: dict[str, Run] = {}

    async def save(self, run: Run) -> None:
        self._runs[run.id] = run

    async def get(self, run_id: str) -> Run | None:
        return self._runs.get(run_id)

    async def delete(self, run_id: str) -> None:
        self._runs.pop(run_id, None)

    async def all(self) -> list[Run]:
        return list(self._runs.values())

    async def listed(self) -> list[Run]:
        return list(self._runs.values())

    async def of_task(self, task_id: int) -> list[Run]:
        return sorted(
            (r for r in self._runs.values() if r.task_id == task_id),
            key=lambda r: r.started_at,
            reverse=True,
        )

    async def live(self) -> list[Run]:
        return [r for r in self._runs.values() if r.live]

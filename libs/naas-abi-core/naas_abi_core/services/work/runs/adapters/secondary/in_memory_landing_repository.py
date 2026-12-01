from naas_abi_core.services.work.runs.domain.models import TaskLanding


class InMemoryLandingRepository:
    def __init__(self) -> None:
        self._landings: dict[int, TaskLanding] = {}

    async def save(self, landing: TaskLanding) -> None:
        self._landings[landing.task_id] = landing

    async def get(self, task_id: int) -> TaskLanding | None:
        return self._landings.get(task_id)

    async def all(self) -> list[TaskLanding]:
        return list(self._landings.values())

    async def delete(self, task_id: int) -> None:
        self._landings.pop(task_id, None)

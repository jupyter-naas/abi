import dataclasses

from naas_abi_core.services.work.runs.domain.models import LandingChanged, TaskLanding


class InMemoryLandingRepository:
    def __init__(self) -> None:
        self._landings: dict[int, TaskLanding] = {}

    async def save(self, landing: TaskLanding) -> TaskLanding:
        there = self._landings.get(landing.task_id)
        if (there.version if there is not None else 0) != landing.version:
            raise LandingChanged(
                f"The landing of task {landing.task_id} was saved since it was read."
            )
        saved = dataclasses.replace(landing, version=landing.version + 1)
        self._landings[landing.task_id] = saved
        return saved

    async def get(self, task_id: int) -> TaskLanding | None:
        return self._landings.get(task_id)

    async def of_project(self, project_id: int) -> list[TaskLanding]:
        return sorted(
            (
                landing
                for landing in self._landings.values()
                if landing.project_id == project_id
            ),
            key=lambda landing: landing.task_id,
        )

    async def delete(self, task_id: int) -> None:
        self._landings.pop(task_id, None)

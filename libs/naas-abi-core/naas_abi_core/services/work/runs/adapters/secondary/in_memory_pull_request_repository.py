import dataclasses

from naas_abi_core.services.work.runs.domain.models import (
    PullRequestChanged,
    PullRequestRecord,
    PullState,
)


class InMemoryPullRequestRepository:
    def __init__(self) -> None:
        self._records: dict[int, PullRequestRecord] = {}

    async def save(self, record: PullRequestRecord) -> PullRequestRecord:
        there = self._records.get(record.task_id)
        if (there.version if there is not None else 0) != record.version:
            raise PullRequestChanged(
                f"The pull request record of task {record.task_id} was saved since it was read."
            )
        saved = dataclasses.replace(record, version=record.version + 1)
        self._records[record.task_id] = saved
        return saved

    async def get(self, task_id: int) -> PullRequestRecord | None:
        return self._records.get(task_id)

    async def of_project(self, project_id: int) -> list[PullRequestRecord]:
        return sorted(
            (
                record
                for record in self._records.values()
                if record.project_id == project_id
            ),
            key=lambda record: record.task_id,
        )

    async def open_of_project(self, project_id: int) -> list[PullRequestRecord]:
        return [
            record
            for record in await self.of_project(project_id)
            if record.state is PullState.OPEN and record.number is not None
        ]

    async def delete(self, task_id: int) -> None:
        self._records.pop(task_id, None)

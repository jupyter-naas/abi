from naas_abi_core.services.work.runs.domain.models import PullRequestRecord, PullState


class InMemoryPullRequestRepository:
    def __init__(self) -> None:
        self._records: dict[int, PullRequestRecord] = {}

    async def save(self, record: PullRequestRecord) -> None:
        self._records[record.task_id] = record

    async def get(self, task_id: int) -> PullRequestRecord | None:
        return self._records.get(task_id)

    async def all(self) -> list[PullRequestRecord]:
        return sorted(self._records.values(), key=lambda record: record.task_id)

    async def open_pulls(self) -> list[PullRequestRecord]:
        return [
            record
            for record in await self.all()
            if record.state is PullState.OPEN and record.number is not None
        ]

    async def delete(self, task_id: int) -> None:
        self._records.pop(task_id, None)

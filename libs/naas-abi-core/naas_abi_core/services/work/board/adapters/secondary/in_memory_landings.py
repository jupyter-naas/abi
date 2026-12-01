from naas_abi_core.services.work.board.domain.models import (
    AgentLink,
    InvalidTask,
    TaskNotFound,
)


class InMemoryLandings:
    """Landing for tests and previews: lands the known tasks it is asked to, unless told why it can't."""

    def __init__(self, tasks: set[int], refusals: dict[int, str] | None = None) -> None:
        self._tasks = tasks
        self._refusals = refusals or {}
        self.asked: list[tuple[int, AgentLink]] = []

    async def land(self, task_id: int, agent: AgentLink) -> None:
        if task_id not in self._tasks:
            raise TaskNotFound(task_id)
        if reason := self._refusals.get(task_id):
            raise InvalidTask(reason)
        self.asked.append((task_id, agent))

    async def landed(self) -> list[int]:
        return [task_id for task_id, _ in self.asked]

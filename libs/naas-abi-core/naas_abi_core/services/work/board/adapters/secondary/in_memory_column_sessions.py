from collections.abc import Sequence
from datetime import datetime

from naas_abi_core.services.work.board.domain.models import Task


class InMemoryColumnSessions:
    """Sessions as tests and previews record them, by task: each agent's sessions in a column, with when each started
    and whether it is live. Agents you linked by hand are never recorded."""

    def __init__(self) -> None:
        self._sessions: dict[int, list[tuple[str, str, datetime, bool]]] = {}

    def record(
        self, task_id: int, agent: str, column: str, at: datetime, live: bool
    ) -> None:
        self._sessions.setdefault(task_id, []).append((agent, column, at, live))

    def clear(self, task_id: int) -> None:
        self._sessions.pop(task_id, None)

    async def started(self, task: Task) -> dict[str, bool]:
        started: dict[str, bool] = {}
        for agent, column, at, live in self._sessions.get(task.id, []):
            if column == task.stage and (
                live or task.stage_since is None or at >= task.stage_since
            ):
                started[agent] = started.get(agent, False) or live
        return started

    async def started_of(self, tasks: Sequence[Task]) -> dict[int, dict[str, bool]]:
        return {task.id: await self.started(task) for task in tasks}

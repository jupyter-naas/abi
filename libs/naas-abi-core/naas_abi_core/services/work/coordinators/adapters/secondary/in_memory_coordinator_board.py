from typing import Any

from naas_abi_core.services.work.coordinators.domain.models import BoardView


class InMemoryCoordinatorBoard:
    """`tasks` on the board, `archived` off it, `sessions` by task id, `waits` open (None: a board without them)."""

    def __init__(
        self,
        tasks: list[dict[str, Any]] | None = None,
        sessions: dict[int, list[dict[str, Any]]] | None = None,
        waits: list[dict[str, Any]] | None = None,
        archived: list[dict[str, Any]] | None = None,
    ) -> None:
        self.tasks = list(tasks or [])
        self.sessions = dict(sessions or {})
        self.waits = list(waits or [])
        self.archived = list(archived or [])

    async def board(self) -> BoardView:
        return BoardView(list(self.tasks), dict(self.sessions), list(self.waits))

    async def task(self, task_id: int) -> dict[str, Any] | None:
        task = next(
            (t for t in [*self.tasks, *self.archived] if t["id"] == task_id), None
        )
        if task is None:
            return None
        return {"task": task, "notes": [], "sessions": self.sessions.get(task_id, [])}

"""Where the board's tasks sit, archived ones included: the workflow each one follows, and its column there.

`still` holds the board's changes in this process only. Across processes, a task can enter a column while a workflow
save checks it: the board then shows it in the column its workflow no longer has, and a move takes it out."""

from contextlib import AbstractAsyncContextManager

from naas_abi_core.services.work.board.domain.board import TaskBoard
from naas_abi_core.services.work.workflows.domain.models import PlacedTask


class BoardTaskPlaces:
    def __init__(self, board: TaskBoard) -> None:
        self._board = board

    async def tasks(self) -> list[PlacedTask]:
        tasks = [*await self._board.tasks(), *await self._board.archived()]
        pinned = await self._board.workflow_ids(tasks)
        return [
            PlacedTask(
                task.id,
                task.title,
                pinned[task.id],
                task.stage,
                task.project_id,
                task.parent_id,
                task.archived,
            )
            for task in tasks
        ]

    def still(self) -> AbstractAsyncContextManager[None]:
        return self._board.still()

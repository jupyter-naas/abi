"""Tasks' progress as the board has it: each task's column in the workflow it follows, read in-process with the
workflows read once."""

from collections.abc import Iterable

from naas_abi_core.services.work.board.domain.board import TaskBoard
from naas_abi_core.services.work.coordinators.domain.progress import columns_left


class BoardTaskProgress:
    def __init__(self, board: TaskBoard) -> None:
        self._board = board

    async def columns_left(self, task_ids: Iterable[int]) -> dict[int, int]:
        wanted = set(task_ids)
        if not wanted:
            return {}
        tasks = [
            task
            for task in (await self._board.find(wanted)).values()
            if not task.archived
        ]
        workflows = await self._board.workflows_of(tasks)
        left = {}
        for task in tasks:
            columns = [
                (column.id, column.final) for column in workflows[task.id].columns
            ]
            if (n := columns_left(columns, task.stage)) is not None:
                left[task.id] = n
        return left

"""A quiet project's tasks as the board has them: read in-process, with which wait on a starts-after link read in one
go. Which of them are candidates is the domain's rule (`candidates`), not this adapter's."""

from collections.abc import Awaitable, Callable, Iterable

from naas_abi_core.services.work.board.domain.board import TaskBoard
from naas_abi_core.services.work.board.domain.workflow import hold_reason
from naas_abi_core.services.work.coordinators.domain.quiet_models import (
    QuietColumn,
    QuietTask,
)

StartsWaiting = Callable[[Iterable[int]], Awaitable[set[int]]]


class BoardQuietTasks:
    def __init__(
        self, board: TaskBoard, starts_waiting: StartsWaiting | None = None
    ) -> None:
        """`starts_waiting`: the tasks with a starts-after link not landed, wherever they sit
        (`TaskOrder.starts_waiting`); none without it."""
        self._board = board
        self._starts_waiting = starts_waiting

    async def tasks(self, project_ids: Iterable[int]) -> dict[int, list[QuietTask]]:
        wanted = set(project_ids)
        if not wanted:
            return {}
        # In the board's order. `tasks()` keeps the workflows it resolves to itself: `workflows_of` reads them once more.
        tasks = [
            task for task in await self._board.tasks() if task.project_id in wanted
        ]
        if not tasks:
            return {}
        workflows = await self._board.workflows_of(tasks)
        top_level = [task.id for task in tasks if task.parent_id is None]
        waiting = (
            await self._starts_waiting(top_level)
            if self._starts_waiting is not None and top_level
            else set()
        )
        found: dict[int, list[QuietTask]] = {}
        for task in tasks:
            workflow = workflows[task.id]
            columns = tuple(
                QuietColumn(
                    c.id, c.label, bool(c.agents), c.builds, c.incoming, c.split
                )
                for c in workflow.columns
            )
            found.setdefault(task.project_id, []).append(
                QuietTask(
                    task.id,
                    task.project_id,
                    task.title,
                    task.stage,
                    columns,
                    task.parent_id,
                    hold_reason(task, workflow),
                    task.id in waiting,
                    bool(task.agents),
                    task.owner_id,
                )
            )
        return found

"""A quiet project's tasks held in memory, in the order they were put, on Standard's columns unless given
others."""

from collections.abc import Iterable

from naas_abi_core.services.work.coordinators.domain.quiet_models import (
    QuietColumn,
    QuietTask,
)

STANDARD = (
    QuietColumn("incoming", "Incoming", incoming=True),
    QuietColumn("scoping", "Scoping", agents=True, split=True),
    QuietColumn("ready", "Ready"),
    QuietColumn("in_progress", "In progress", agents=True, builds=True),
    QuietColumn("review", "Review", agents=True),
    QuietColumn("security", "Security", agents=True),
    QuietColumn("qa", "QA", agents=True),
    QuietColumn("done", "Done", agents=True),
)
SUBTASKS = tuple(
    column for column in STANDARD if column.id not in ("incoming", "scoping", "qa")
)


class InMemoryQuietTasks:
    def __init__(self, *tasks: QuietTask) -> None:
        self._tasks: dict[int, QuietTask] = {task.id: task for task in tasks}
        self.fails: Exception | None = None  # what every read raises, when set
        self.reads: list[list[int]] = []  # the projects each read asked for

    def put(self, task: QuietTask) -> None:
        """Added at the end of the board's order, or changed where it is."""
        self._tasks[task.id] = task

    def remove(self, task_id: int) -> None:
        """Gone, or archived."""
        self._tasks.pop(task_id, None)

    async def tasks(self, project_ids: Iterable[int]) -> dict[int, list[QuietTask]]:
        wanted = sorted(set(project_ids))
        self.reads.append(wanted)
        if self.fails is not None:
            raise self.fails
        found: dict[int, list[QuietTask]] = {}
        for task in self._tasks.values():
            if task.project_id in wanted:
                found.setdefault(task.project_id, []).append(task)
        return found

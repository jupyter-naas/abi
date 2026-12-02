"""Tasks' progress held in memory: each task's column, on Standard or Standard subtasks unless given other
columns."""

from collections.abc import Iterable, Sequence

from naas_abi_core.services.work.coordinators.domain.progress import columns_left

STANDARD = (
    ("incoming", False),
    ("scoping", False),
    ("ready", False),
    ("in_progress", False),
    ("review", False),
    ("security", False),
    ("qa", False),
    ("done", True),
)
SUBTASKS = (
    ("ready", False),
    ("in_progress", False),
    ("review", False),
    ("security", False),
    ("done", True),
)


class InMemoryTaskProgress:
    def __init__(self, tasks: dict[int, str] | None = None) -> None:
        """`tasks`: each task's column on Standard, by id."""
        self._tasks: dict[int, tuple[str, Sequence[tuple[str, bool]]]] = {
            task_id: (stage, STANDARD) for task_id, stage in (tasks or {}).items()
        }
        self.fails: Exception | None = None  # what every read raises, when set

    def put(
        self, task_id: int, stage: str, columns: Sequence[tuple[str, bool]] = STANDARD
    ) -> None:
        """The task sits in `stage` of a workflow with these columns (ids, and whether final): added, or moved."""
        self._tasks[task_id] = (stage, columns)

    def remove(self, task_id: int) -> None:
        """Gone, or archived."""
        self._tasks.pop(task_id, None)

    async def columns_left(self, task_ids: Iterable[int]) -> dict[int, int]:
        if self.fails is not None:
            raise self.fails
        left = {}
        for task_id in task_ids:
            if (placed := self._tasks.get(task_id)) is not None and (
                n := columns_left(placed[1], placed[0])
            ) is not None:
                left[task_id] = n
        return left

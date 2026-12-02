import dataclasses
from datetime import UTC

from naas_abi_core.services.work.coordinators.domain.models import TaskMark


class InMemoryTaskMarks:
    def __init__(self, *marks: TaskMark) -> None:
        self.marks: dict[tuple[int, int], TaskMark] = {
            (m.thread_id, m.task_id): m for m in marks
        }

    async def all(self) -> list[TaskMark]:
        return [self.marks[key] for key in sorted(self.marks)]

    async def save(self, mark: TaskMark) -> None:
        at = mark.landing_at.astimezone(UTC) if mark.landing_at is not None else None
        self.marks[(mark.thread_id, mark.task_id)] = dataclasses.replace(
            mark, landing_at=at
        )

    async def remove(self, keys: list[tuple[int, int]]) -> None:
        for key in keys:
            self.marks.pop(key, None)

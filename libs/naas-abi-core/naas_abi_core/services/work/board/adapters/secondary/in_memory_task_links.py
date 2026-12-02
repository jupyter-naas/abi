import dataclasses
from datetime import datetime

from naas_abi_core.services.work.board.domain.models import (
    MAX_TASK_LINKS,
    InvalidTask,
    TaskLink,
)


class InMemoryTaskLinks:
    """TaskLinks kept in memory, each with its task's project and the other task's."""

    def __init__(self) -> None:
        self._links: dict[tuple[int, int], tuple[tuple[int, int], TaskLink]] = {}

    def _all(self) -> list[TaskLink]:
        return [self._links[key][1] for key in sorted(self._links)]

    async def of_project(self, project_id: int) -> list[TaskLink]:
        return [
            self._links[key][1]
            for key in sorted(self._links)
            if self._links[key][0][0] == project_id
        ]

    async def to_project(self, project_id: int) -> list[TaskLink]:
        return [
            self._links[key][1]
            for key in sorted(self._links)
            if self._links[key][0][1] == project_id
        ]

    async def of_task(self, task_id: int) -> list[TaskLink]:
        return [link for link in self._all() if link.task_id == task_id]

    async def to_task(self, other_id: int) -> list[TaskLink]:
        return [link for link in self._all() if link.other_id == other_id]

    async def touching(self, task_id: int) -> list[TaskLink]:
        return [
            link for link in self._all() if task_id in (link.task_id, link.other_id)
        ]

    async def put(
        self, link: TaskLink, project_id: int, other_project_id: int
    ) -> TaskLink:
        key = (link.task_id, link.other_id)
        own = [k for k in self._links if k[0] == link.task_id]
        if key not in self._links and len(own) >= MAX_TASK_LINKS:
            raise InvalidTask(
                f"#{link.task_id} comes after {MAX_TASK_LINKS} tasks already, the most a task does."
            )
        self._links[key] = (
            self._links[key][0]
            if key in self._links
            else (project_id, other_project_id),
            link,
        )
        return link

    async def remove(self, task_id: int, other_id: int) -> TaskLink | None:
        found = self._links.pop((task_id, other_id), None)
        return found[1] if found else None

    async def mark_landed(self, other_id: int, at: datetime) -> list[TaskLink]:
        marked = []
        for link in await self.to_task(other_id):
            if link.landed_at is None:
                key = (link.task_id, link.other_id)
                marked.append(dataclasses.replace(link, landed_at=at))
                self._links[key] = (self._links[key][0], marked[-1])
        return marked

    async def cut(self, other_id: int) -> list[TaskLink]:
        return [
            self._links.pop((link.task_id, link.other_id))[1]
            for link in await self.to_task(other_id)
        ]

    async def delete_task(self, task_id: int) -> None:
        for link in await self.of_task(task_id):
            self._links.pop((link.task_id, link.other_id))

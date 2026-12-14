from collections.abc import Sequence
from typing import Any

from naas_abi_core.services.work.master.domain.models import InvalidRequest, Place
from naas_abi_core.services.work.master.domain.places import (
    ProjectRef,
    find_project,
    project_place,
    task_place,
)

SUMMARY = (
    "id",
    "project_id",
    "title",
    "stage",
    "parent_id",
    "target",
    "base",
    "family_branch",
    "landed",
    "owner_id",
)


class InMemoryMasterBoard:
    def __init__(
        self,
        projects: Sequence[dict[str, Any]],
        tasks: Sequence[dict[str, Any]],
        archived: Sequence[dict[str, Any]] = (),
    ) -> None:
        """Projects (`id`, `name`), and tasks with their `notes` and `sessions`: on the board, and archived."""
        self._projects = [ProjectRef(p["id"], p["name"]) for p in projects]
        self._tasks = list(tasks)
        self._archived = list(archived)

    async def tasks(self, project: str | None = None) -> list[dict[str, Any]]:
        wanted = (
            find_project(self._projects, project).id if project is not None else None
        )
        names = {p.id: p.name for p in self._projects}
        return [
            {**{k: t.get(k) for k in SUMMARY}, "project": names.get(t["project_id"])}
            for t in self._tasks
            if wanted is None or t["project_id"] == wanted
        ]

    async def show(self, task_id: int) -> dict[str, Any]:
        task = self._task(task_id)
        project = next((p for p in self._projects if p.id == task["project_id"]), None)
        return {
            "task": {k: v for k, v in task.items() if k not in ("notes", "sessions")},
            "notes": task["notes"],
            "sessions": task["sessions"],
            "project": {"id": project.id, "name": project.name} if project else None,
        }

    async def task_place(self, task_id: int) -> Place:
        task = self._task(task_id)
        project = next((p for p in self._projects if p.id == task["project_id"]), None)
        if project is None:
            raise InvalidRequest(f"Task {task_id}'s project is gone.")
        return task_place(task_id, project)

    async def project_place(self, project: str) -> Place:
        return project_place(self._projects, project)

    def _task(self, task_id: int) -> dict[str, Any]:
        task = next(
            (t for t in [*self._tasks, *self._archived] if t["id"] == task_id), None
        )
        if task is None:
            raise InvalidRequest(f"No task {task_id}.")
        return task

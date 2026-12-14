"""Every task of every project, read through the work API's own routes: what the web app reads (`/api/work/board`,
`/api/work/tasks/{id}`, `/api/work/projects`)."""

from typing import Any

from naas_abi_core.services.work.master.domain.models import (
    ApiReply,
    InvalidRequest,
    MasterError,
    Place,
)
from naas_abi_core.services.work.master.domain.places import (
    ProjectRef,
    find_project,
    project_place,
    task_place,
)
from naas_abi_core.services.work.master.ports import ApiDispatcher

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


class RouteMasterBoard:
    def __init__(self, api: ApiDispatcher) -> None:
        self._api = api

    async def tasks(self, project: str | None = None) -> list[dict[str, Any]]:
        board = _body(await self._api.call("GET", "/api/work/board"), "the board")
        projects = [_project(p) for p in board["projects"]]
        wanted = find_project(projects, project).id if project is not None else None
        names = {p.id: p.name for p in projects}
        return [
            {**{k: t.get(k) for k in SUMMARY}, "project": names.get(t["project_id"])}
            for t in board["tasks"]
            if wanted is None or t["project_id"] == wanted
        ]

    async def show(self, task_id: int) -> dict[str, Any]:
        reply = await self._api.call("GET", f"/api/work/tasks/{task_id}")
        if reply.status == 404:
            raise InvalidRequest(f"No task {task_id}.")
        whole = _body(reply, f"task {task_id}")
        project = next(
            (p for p in await self._projects() if p.id == whole["task"]["project_id"]),
            None,
        )
        return {
            **whole,
            "project": {"id": project.id, "name": project.name} if project else None,
        }

    async def task_place(self, task_id: int) -> Place:
        shown = await self.show(task_id)
        if shown["project"] is None:
            raise InvalidRequest(f"Task {task_id}'s project is gone.")
        return task_place(
            task_id, ProjectRef(shown["project"]["id"], shown["project"]["name"])
        )

    async def project_place(self, project: str) -> Place:
        return project_place(await self._projects(), project)

    async def _projects(self) -> list[ProjectRef]:
        return [
            _project(p)
            for p in _body(
                await self._api.call("GET", "/api/work/projects"), "the projects"
            )["projects"]
        ]


def _project(project: dict[str, Any]) -> ProjectRef:
    return ProjectRef(project["id"], project["name"])


def _body(reply: ApiReply, what: str) -> Any:
    if reply.status != 200 or not isinstance(reply.body, dict):
        raise MasterError(f"The work API didn't give {what} (HTTP {reply.status}).")
    return reply.body

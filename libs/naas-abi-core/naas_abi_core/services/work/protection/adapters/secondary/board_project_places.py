"""`ProjectPlaces` on the workspace's projects catalog and board."""

from __future__ import annotations

from naas_abi_core.services.work.board.domain.board import TaskBoard
from naas_abi_core.services.work.board.domain.models import Task
from naas_abi_core.services.work.projects.domain.catalog import ProjectCatalog

ORIGIN = "origin/"


def branch_chosen(task: Task) -> str | None:
    """The branch that exists where the task lands, when it says it: the one its build recorded (`base`), whatever its
    project's default branch became since, else the one it chose. None: none. A subtask lands where its parent does; a
    new branch is the task's own, made by its build."""
    branch = task.base or task.target
    if (
        branch is None
        or task.new_branch
        or task.parent_id is not None
        or not task.lands
        or task.landed
        or task.archived
    ):
        return None
    return branch.removeprefix(ORIGIN)


class BoardProjectPlaces:
    def __init__(self, projects: ProjectCatalog, board: TaskBoard) -> None:
        self._projects = projects
        self._board = board

    async def projects(self) -> dict[int, tuple[str | None, str | None]]:
        return {
            project.id: (
                project.repository,
                project.default_branch.removeprefix(ORIGIN)
                if project.default_branch
                else None,
            )
            for project in await self._projects.projects()
        }

    async def chosen_branches(self) -> dict[int, list[str]]:
        found: dict[int, set[str]] = {}
        for task in await self._board.tasks():
            if (branch := branch_chosen(task)) is not None:
                found.setdefault(task.project_id, set()).add(branch)
        return {project: sorted(branches) for project, branches in found.items()}

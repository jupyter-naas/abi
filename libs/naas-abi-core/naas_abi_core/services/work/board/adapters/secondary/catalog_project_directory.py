from collections.abc import Awaitable, Callable

from naas_abi_core.services.work.projects.domain.catalog import ProjectCatalog


class CatalogProjectDirectory:
    """ProjectDirectory from the projects domain's catalog of the board's workspace. `is_git` asks what holds a
    project's repository whether it is a git repository, raising ConnectionError when it doesn't answer; without it,
    every project is one: a task's sandbox holds a clone of its project's repository."""

    def __init__(
        self,
        catalog: ProjectCatalog,
        is_git: Callable[[int], Awaitable[bool]] | None = None,
    ) -> None:
        self._catalog = catalog
        self._is_git = is_git

    async def ids(self) -> list[int]:
        return [project.id for project in await self._catalog.projects()]

    async def exists(self, project_id: int) -> bool:
        try:
            await self._catalog.project(project_id)
        except LookupError:
            return False
        return True

    async def is_git(self, project_id: int) -> bool:
        if not await self.exists(project_id):
            return False
        return True if self._is_git is None else await self._is_git(project_id)

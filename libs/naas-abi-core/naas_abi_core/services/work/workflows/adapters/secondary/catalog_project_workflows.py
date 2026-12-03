"""The workflow each project follows, as the projects domain stores it."""

from naas_abi_core.services.work.projects.domain.catalog import ProjectCatalog


class CatalogProjectWorkflows:
    def __init__(self, catalog: ProjectCatalog) -> None:
        self._catalog = catalog

    async def workflow_ids(self) -> dict[int, int | None]:
        return {
            project.id: project.workflow_id
            for project in await self._catalog.projects()
        }

    async def assign(self, project_id: int, workflow_id: int) -> None:
        await self._catalog.update_project(project_id, workflow_id=workflow_id)

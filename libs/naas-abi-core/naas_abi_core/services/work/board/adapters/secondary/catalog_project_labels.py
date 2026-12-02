from collections.abc import Mapping

from naas_abi_core.services.work.projects.domain.catalog import ProjectCatalog


class CatalogProjectLabels:
    """ProjectLabels from the projects domain's catalogs: one per workspace the board's links reach, by the
    workspace's name."""

    def __init__(self, catalogs: Mapping[str, ProjectCatalog]) -> None:
        self._catalogs = dict(catalogs)

    async def labels(self) -> dict[int, str]:
        return {
            project.id: f"{workspace} / {project.name}"
            for workspace, catalog in self._catalogs.items()
            for project in await catalog.projects()
        }

"""The projects the Masters may run in, as the stage engine reads them (`ProjectSource`)."""

from naas_abi_core.services.work.master.domain.models import MasterProject
from naas_abi_core.services.work.runs.ports import ProjectSource


class RunsMasterProjects:
    def __init__(self, projects: ProjectSource) -> None:
        self._projects = projects

    async def project(self, project_id: int) -> MasterProject:
        project = await self._projects.project(project_id)
        return MasterProject(
            project.id, project.name, project.workspace, project.workspace_id
        )

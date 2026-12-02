from naas_abi_core.services.work.master.domain.models import MasterProject


class InMemoryMasterProjects:
    def __init__(self, *projects: MasterProject) -> None:
        self.projects = {project.id: project for project in projects}

    async def project(self, project_id: int) -> MasterProject:
        if project_id not in self.projects:
            raise LookupError(f"No project {project_id}")
        return self.projects[project_id]

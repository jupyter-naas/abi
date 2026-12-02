import pytest

from naas_abi_core.services.work.master.adapters.contracts.master_projects_contract import (
    MasterProjectsContract,
)
from naas_abi_core.services.work.master.adapters.secondary.runs_master_projects import (
    RunsMasterProjects,
)
from naas_abi_core.services.work.runs.domain.models import ProjectInfo

pytestmark = pytest.mark.anyio


class Projects:
    """A `ProjectSource` held in memory."""

    def __init__(self, *projects: ProjectInfo) -> None:
        self._projects = {project.id: project for project in projects}

    async def project(self, project_id: int) -> ProjectInfo:
        if project_id not in self._projects:
            raise LookupError(f"No project {project_id}")
        return self._projects[project_id]


class TestRunsMasterProjects(MasterProjectsContract):
    @pytest.fixture
    def web_id(self):
        return 4

    @pytest.fixture
    def projects(self, web_id):
        return RunsMasterProjects(
            Projects(ProjectInfo(web_id, "web", "acme", (), workspace_id="w1"))
        )

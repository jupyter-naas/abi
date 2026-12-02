import pytest

from naas_abi_core.services.work.master.adapters.contracts.master_projects_contract import (
    MasterProjectsContract,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_master_projects import (
    InMemoryMasterProjects,
)
from naas_abi_core.services.work.master.domain.models import MasterProject

pytestmark = pytest.mark.anyio


class TestInMemoryMasterProjects(MasterProjectsContract):
    @pytest.fixture
    def web_id(self):
        return 4

    @pytest.fixture
    def projects(self, web_id):
        return InMemoryMasterProjects(MasterProject(web_id, "web", "acme", "w1"))

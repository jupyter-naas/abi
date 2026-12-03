import pytest

from naas_abi_core.services.work.projects.adapters.secondary.in_memory_project_repository import (
    InMemoryProjectRepository,
)
from naas_abi_core.services.work.projects.domain.catalog import ProjectCatalog
from naas_abi_core.services.work.workflows.adapters.contracts.project_workflows_contract import (
    ProjectWorkflowsContract,
)
from naas_abi_core.services.work.workflows.adapters.secondary.catalog_project_workflows import (
    CatalogProjectWorkflows,
)

pytestmark = pytest.mark.anyio


class TestCatalogProjectWorkflows(ProjectWorkflowsContract):
    @pytest.fixture
    def projects(self):
        async def make():
            catalog = ProjectCatalog(InMemoryProjectRepository())
            web = await catalog.add_project("web")
            api = await catalog.add_project("api")
            return CatalogProjectWorkflows(catalog), (web.id, api.id)

        return make


async def test_assigning_tells_the_catalog_s_listeners():
    catalog = ProjectCatalog(InMemoryProjectRepository())
    web = await catalog.add_project("web")
    changes = []
    catalog.on_change(lambda: changes.append(1))

    await CatalogProjectWorkflows(catalog).assign(web.id, 2)

    assert (await catalog.project(web.id)).workflow_id == 2
    assert changes == [1]

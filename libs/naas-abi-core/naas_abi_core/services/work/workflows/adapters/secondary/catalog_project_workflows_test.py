import pytest

from naas_abi_core.services.work.projects.adapters.secondary.in_memory_path_link import InMemoryPathLink
from naas_abi_core.services.work.projects.adapters.secondary.in_memory_project_repository import InMemoryProjectRepository
from naas_abi_core.services.work.projects.domain.catalog import ProjectCatalog
from naas_abi_core.services.work.workflows.adapters.contracts.project_workflows_contract import ProjectWorkflowsContract
from naas_abi_core.services.work.workflows.adapters.secondary.catalog_project_workflows import CatalogProjectWorkflows

pytestmark = pytest.mark.anyio


async def new_catalog() -> ProjectCatalog:
    return ProjectCatalog(InMemoryProjectRepository(), InMemoryPathLink())


class TestCatalogProjectWorkflows(ProjectWorkflowsContract):
    @pytest.fixture
    def projects(self):
        async def make():
            catalog = await new_catalog()
            naas = await catalog.add_customer("Naas")
            zen = await catalog.add_project(naas.id, "zen", "mac", "/a")
            abi = await catalog.add_project(naas.id, "abi", "mac", "/b")
            return CatalogProjectWorkflows(catalog), (zen.id, abi.id)

        return make


async def test_assigning_tells_the_catalog_s_listeners():
    catalog = await new_catalog()
    naas = await catalog.add_customer("Naas")
    zen = await catalog.add_project(naas.id, "zen", "mac", "/a")
    changes = []
    catalog.on_change(lambda: changes.append(1))

    await CatalogProjectWorkflows(catalog).assign(zen.id, 2)

    assert (await catalog.project(zen.id)).workflow_id == 2
    assert changes == [1]

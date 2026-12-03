import pytest

from naas_abi_core.services.work.projects.adapters.secondary.in_memory_project_repository import (
    InMemoryProjectRepository,
)
from naas_abi_core.services.work.projects.domain.catalog import ProjectCatalog
from naas_abi_core.services.work.runs.adapters.contracts.workflow_source_contract import (
    WorkflowSourceContract,
)
from naas_abi_core.services.work.runs.adapters.secondary.catalog_run_workflows import (
    CatalogRunWorkflows,
)
from naas_abi_core.services.work.workflows.adapters.secondary.catalog_project_workflows import (
    CatalogProjectWorkflows,
)
from naas_abi_core.services.work.workflows.adapters.secondary.in_memory_recipe_check import (
    InMemoryRecipeCheck,
)
from naas_abi_core.services.work.workflows.adapters.secondary.in_memory_seed_source import (
    InMemorySeedSource,
)
from naas_abi_core.services.work.workflows.adapters.secondary.in_memory_workflow_repository import (
    InMemoryWorkflowRepository,
)
from naas_abi_core.services.work.workflows.domain.catalog import WorkflowCatalog

pytestmark = pytest.mark.anyio


async def arranged() -> tuple[CatalogRunWorkflows, WorkflowCatalog]:
    projects = ProjectCatalog(InMemoryProjectRepository())
    catalog = WorkflowCatalog(
        InMemoryWorkflowRepository(),
        CatalogProjectWorkflows(projects),
        InMemoryRecipeCheck(),
    )
    await catalog.seed(InMemorySeedSource())
    return CatalogRunWorkflows(lambda: catalog), catalog


class TestCatalogRunWorkflows(WorkflowSourceContract):
    @pytest.fixture
    def source(self):
        async def make():
            source, catalog = await arranged()
            standard = await catalog.default()
            assert standard is not None
            return source, standard.id, standard.subtasks

        return make

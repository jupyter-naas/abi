from dataclasses import replace

import pytest

from naas_abi_core.services.work.projects.adapters.contracts.workflow_defaults_contract import (
    WorkflowDefaultsContract,
)
from naas_abi_core.services.work.projects.adapters.secondary.catalog_workflow_defaults import (
    CatalogWorkflowDefaults,
)
from naas_abi_core.services.work.workflows.adapters.secondary.in_memory_project_workflows import (
    InMemoryProjectWorkflows,
)
from naas_abi_core.services.work.workflows.adapters.secondary.in_memory_recipe_check import (
    InMemoryRecipeCheck,
)
from naas_abi_core.services.work.workflows.adapters.secondary.in_memory_workflow_repository import (
    InMemoryWorkflowRepository,
)
from naas_abi_core.services.work.workflows.domain.catalog import WorkflowCatalog
from naas_abi_core.services.work.workflows.domain.models import Column, Workflow

pytestmark = pytest.mark.anyio

LEAN = Workflow(0, "Lean", (Column("done", "Done", final=True),))


class TestCatalogWorkflowDefaults(WorkflowDefaultsContract):
    @pytest.fixture
    def defaults(self):
        async def make(workflow_id):
            repository = InMemoryWorkflowRepository()
            if workflow_id is not None:
                await repository.seed(
                    [
                        replace(LEAN, id=1),
                        replace(LEAN, id=workflow_id, name="Ours", default=True),
                    ]
                )
            catalog = WorkflowCatalog(
                repository, InMemoryProjectWorkflows(), InMemoryRecipeCheck()
            )
            return CatalogWorkflowDefaults(lambda: catalog)

        return make

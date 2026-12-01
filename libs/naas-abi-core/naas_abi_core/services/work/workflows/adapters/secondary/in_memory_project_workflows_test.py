import pytest

from naas_abi_core.services.work.workflows.adapters.contracts.project_workflows_contract import (
    ProjectWorkflowsContract,
)
from naas_abi_core.services.work.workflows.adapters.secondary.in_memory_project_workflows import (
    InMemoryProjectWorkflows,
)

pytestmark = pytest.mark.anyio


class TestInMemoryProjectWorkflows(ProjectWorkflowsContract):
    @pytest.fixture
    def projects(self):
        async def make():
            return InMemoryProjectWorkflows((10, 11)), (10, 11)

        return make

import pytest

from naas_abi_core.services.work.projects.adapters.contracts.workflow_defaults_contract import (
    WorkflowDefaultsContract,
)
from naas_abi_core.services.work.projects.adapters.secondary.in_memory_workflow_defaults import (
    InMemoryWorkflowDefaults,
)

pytestmark = pytest.mark.anyio


class TestInMemoryWorkflowDefaults(WorkflowDefaultsContract):
    @pytest.fixture
    def defaults(self):
        async def make(workflow_id):
            return InMemoryWorkflowDefaults(workflow_id)

        return make

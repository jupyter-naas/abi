import pytest

from naas_abi_core.services.work.runs.adapters.contracts.workflow_source_contract import (
    WorkflowSourceContract,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_run_workflows import (
    InMemoryRunWorkflows,
)

pytestmark = pytest.mark.anyio


class TestInMemoryRunWorkflows(WorkflowSourceContract):
    @pytest.fixture
    def source(self):
        async def make():
            return InMemoryRunWorkflows(), 1, 2

        return make

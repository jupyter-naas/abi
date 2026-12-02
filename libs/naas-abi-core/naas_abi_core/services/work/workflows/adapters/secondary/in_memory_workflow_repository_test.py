import pytest

from naas_abi_core.services.work.workflows.adapters.contracts.workflow_repository_contract import (
    WorkflowRepositoryContract,
)
from naas_abi_core.services.work.workflows.adapters.secondary.in_memory_workflow_repository import (
    InMemoryWorkflowRepository,
)

pytestmark = pytest.mark.anyio


class TestInMemoryWorkflowRepository(WorkflowRepositoryContract):
    @pytest.fixture
    def repository(self):
        return InMemoryWorkflowRepository()

    @pytest.fixture
    def repository_of(self):
        return lambda workspace: InMemoryWorkflowRepository()

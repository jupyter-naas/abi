import pytest

from naas_abi_core.services.work.projects.adapters.contracts.project_repository_contract import (
    ProjectRepositoryContract,
)
from naas_abi_core.services.work.projects.adapters.secondary.in_memory_project_repository import (
    InMemoryProjectRepository,
    InMemoryProjectStorage,
)

pytestmark = pytest.mark.anyio


class TestInMemoryProjectRepository(ProjectRepositoryContract):
    @pytest.fixture
    def repository_of(self):
        storage = InMemoryProjectStorage()
        return lambda workspace, organisation="o1": InMemoryProjectRepository(
            workspace, organisation, storage
        )

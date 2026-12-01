import pytest

from naas_abi_core.services.work.runs.adapters.contracts.pull_request_repository_contract import (
    PullRequestRepositoryContract,
)
from naas_abi_core.services.work.runs.adapters.secondary.in_memory_pull_request_repository import (
    InMemoryPullRequestRepository,
)

pytestmark = pytest.mark.anyio


class TestInMemoryPullRequestRepository(PullRequestRepositoryContract):
    @pytest.fixture
    def repository(self):
        return InMemoryPullRequestRepository()

import pytest

from naas_abi_core.services.work.board.adapters.contracts.project_labels_contract import (
    ProjectLabelsContract,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_project_labels import (
    InMemoryProjectLabels,
)

pytestmark = pytest.mark.anyio


class TestInMemoryProjectLabels(ProjectLabelsContract):
    @pytest.fixture
    def labels(self):
        adapter = InMemoryProjectLabels(
            [(10, "acme", "web"), (11, "acme", "api"), (20, "demo", "docs")]
        )
        return adapter, {"web": 10, "api": 11, "docs": 20}

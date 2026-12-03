import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.task_marks_contract import (
    TaskMarksContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_task_marks import (
    InMemoryTaskMarks,
)

pytestmark = pytest.mark.anyio


class TestInMemoryTaskMarks(TaskMarksContract):
    @pytest.fixture
    def marks(self):
        return InMemoryTaskMarks()

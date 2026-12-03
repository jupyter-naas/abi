import dataclasses

import pytest

from naas_abi_core.services.work.board.adapters.contracts.workflow_source_contract import (
    WorkflowSourceContract,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_workflow_source import (
    InMemoryWorkflowSource,
)
from naas_abi_core.services.work.board.adapters.secondary.workflow_view import seeded

pytestmark = pytest.mark.anyio


class TestInMemoryWorkflowSource(WorkflowSourceContract):
    @pytest.fixture
    def source(self):
        async def make():
            standard, subtasks = seeded()
            perf = dataclasses.replace(standard, id=3, name="Perf", default=False)
            return InMemoryWorkflowSource(
                [standard, subtasks, perf], {3: standard.id, 4: perf.id}
            ), (3, 4)

        return make


async def test_it_holds_standard_and_its_subtask_workflow_unless_given_others():
    source = InMemoryWorkflowSource()

    assert [w.name for w in await source.workflows()] == [
        "Standard",
        "Standard subtasks",
    ]
    assert await source.project_workflow(1) is None

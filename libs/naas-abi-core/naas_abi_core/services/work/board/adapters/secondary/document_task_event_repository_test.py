import pytest

from naas_abi_core.services.work.board.adapters.contracts.task_event_repository_contract import (
    TaskEventRepositoryContract,
)
from naas_abi_core.services.work.board.adapters.secondary.document_task_event_repository import (
    EVENTS,
    DocumentTaskEventRepository,
)
from naas_abi_core.services.work.board.domain.models import EventKind
from naas_abi_core.services.work.store.ops import new_op_id

pytestmark = pytest.mark.anyio


class TestDocumentTaskEventRepository(TaskEventRepositoryContract):
    @pytest.fixture
    def repository(self, work_store):
        return DocumentTaskEventRepository(work_store)


async def test_an_event_lives_in_its_task_s_project_with_an_id_from_its_change(
    work_store,
):
    from naas_abi_core.services.work.board.adapters.contracts.task_event_repository_contract import (
        T0,
        change,
    )

    repository = DocumentTaskEventRepository(work_store)
    op = new_op_id()
    alone = await repository.add(3, 12, EventKind.LANDING, "you", T0)
    [moved] = await repository.add_many(
        [change(12, EventKind.MOVED, op, 5, target="review")]
    )

    stored = work_store.documents.get(EVENTS.name, moved.id)
    assert (moved.id, stored.data["_partition"]) == (f"12:5:{op}:e0", "project:1")
    assert (
        work_store.documents.get(EVENTS.name, alone.id).data["_partition"]
        == "project:3"
    )

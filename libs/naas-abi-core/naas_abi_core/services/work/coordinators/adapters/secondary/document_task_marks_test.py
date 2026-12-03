import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.task_marks_contract import (
    TaskMarksContract,
    mark,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.document_task_marks import (
    MARKS,
    DocumentTaskMarks,
)

pytestmark = pytest.mark.anyio


class TestDocumentTaskMarks(TaskMarksContract):
    @pytest.fixture
    def marks(self, work_store):
        return DocumentTaskMarks(work_store, "o1")


async def test_a_mark_lives_in_its_task_s_project_else_the_platform(work_store):
    marks = DocumentTaskMarks(work_store, "o1")
    await marks.save(mark(7, 44, project_id=3))
    await marks.save(mark(7, 45))

    kept = work_store.documents.get(MARKS.name, "o1:7:44").data
    bare = work_store.documents.get(MARKS.name, "o1:7:45").data
    assert (kept["_partition"], kept["_schema"], kept["organisation"]) == (
        "project:3",
        1,
        "o1",
    )
    assert bare["_partition"] == "platform"


async def test_another_adapter_reads_them_and_another_organisation_does_not(
    work_store,
):
    await DocumentTaskMarks(work_store, "o1").save(mark())
    other = DocumentTaskMarks(work_store, "o2")
    await other.save(mark(stage="done"))
    await other.remove([(7, 44)])

    assert await DocumentTaskMarks(work_store, "o1").all() == [mark()]
    assert await other.all() == []

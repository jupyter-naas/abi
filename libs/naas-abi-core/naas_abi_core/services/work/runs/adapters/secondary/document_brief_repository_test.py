import pytest

from naas_abi_core.services.work.runs.adapters.contracts.brief_repository_contract import (
    BriefRepositoryContract,
    brief,
)
from naas_abi_core.services.work.runs.adapters.secondary.document_brief_repository import (
    BRIEFS,
    DocumentBriefRepository,
)

pytestmark = pytest.mark.anyio


class TestDocumentBriefRepository(BriefRepositoryContract):
    @pytest.fixture
    def repository(self, work_store):
        return DocumentBriefRepository(work_store)


async def test_a_brief_lives_in_its_task_s_project(work_store):
    await DocumentBriefRepository(work_store).save(brief(12))

    [stored] = await work_store.all(BRIEFS)
    raw = work_store.documents.get(BRIEFS.name, stored.id).data
    assert (stored.id, raw["_partition"], raw["_schema"]) == (
        "12:session-1",
        "project:10",
        1,
    )


async def test_waiting_briefs_outlive_a_new_adapter(work_store):
    await DocumentBriefRepository(work_store).save(brief(12))

    [waiting] = await DocumentBriefRepository(work_store).waiting(10)

    assert waiting == brief(12)

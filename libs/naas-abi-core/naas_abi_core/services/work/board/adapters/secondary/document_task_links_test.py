import pytest

from naas_abi_core.services.work.board.adapters.contracts.task_links_contract import (
    TaskLinksContract,
    link,
    put,
)
from naas_abi_core.services.work.board.adapters.secondary.document_task_links import (
    LINKS,
    DocumentTaskLinks,
)

pytestmark = pytest.mark.anyio


class TestDocumentTaskLinks(TaskLinksContract):
    @pytest.fixture
    def links(self, work_store):
        return DocumentTaskLinks(work_store)


async def test_a_task_s_links_are_one_document_in_its_project(work_store):
    links = DocumentTaskLinks(work_store)
    await put(links, link(55, 41))
    await put(links, link(55, 43))  # 43 is in project 2

    [found] = await work_store.all(LINKS)
    stored = work_store.documents.get(LINKS.name, found.id)

    assert (
        stored.id,
        stored.data["_partition"],
        stored.data["comes_after_ids"],
        stored.data["after_projects"],
    ) == (
        "55",
        "project:1",
        [41, 43],
        [1, 2],
    )
    await links.remove(55, 41)
    await links.remove(55, 43)
    assert await work_store.all(LINKS) == []  # no link left: no document

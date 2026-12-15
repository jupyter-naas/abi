import pytest

from naas_abi_core.services.work.needs_you.adapters.contracts.needs_you_store_contract import (
    NeedsYouStoreContract,
    item,
)
from naas_abi_core.services.work.needs_you.adapters.secondary.document_needs_you_store import (
    ITEMS,
    DocumentNeedsYouStore,
)

pytestmark = pytest.mark.anyio


class TestDocumentNeedsYouStore(NeedsYouStoreContract):
    @pytest.fixture
    def store(self, work_store):
        return DocumentNeedsYouStore(work_store, "o1")


async def test_items_live_in_their_organisation_and_count_apart(work_store):
    ours, theirs = (
        DocumentNeedsYouStore(work_store, "o1"),
        DocumentNeedsYouStore(work_store, "o2"),
    )
    await ours.save(item())

    raw = work_store.documents.get(ITEMS.name, "o1:request:7").data
    assert (raw["_partition"], raw["organisation"]) == ("organisation:o1", "o1")
    assert await theirs.all() == []
    await theirs.remove("request:7")
    assert [i.ref for i in await ours.all()] == ["request:7"]
    assert (await ours.next_number(), await theirs.next_number()) == (1, 1)


async def test_the_numbers_go_on_after_a_restart(work_store):
    """A key is never used again: a store opened again counts on from the last number given."""
    before = DocumentNeedsYouStore(work_store, "o1")
    assert [await before.next_number() for _ in range(2)] == [1, 2]

    assert await DocumentNeedsYouStore(work_store, "o1").next_number() == 3

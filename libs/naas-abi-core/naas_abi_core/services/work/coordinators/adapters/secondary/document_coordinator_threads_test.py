import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.coordinator_threads_contract import (
    ACME,
    WEB,
    CoordinatorThreadsContract,
    new,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.document_coordinator_threads import (
    THREADS,
    DocumentCoordinatorThreads,
)

pytestmark = pytest.mark.anyio


class TestDocumentCoordinatorThreads(CoordinatorThreadsContract):
    @pytest.fixture
    def threads(self, work_store):
        return DocumentCoordinatorThreads(work_store, "o1")


async def test_a_thread_lives_in_its_coordinator_s_partition(work_store):
    added = await DocumentCoordinatorThreads(work_store, "o1").add(new(key=ACME))

    raw = work_store.documents.get(THREADS.name, f"o1:{added.id}").data
    assert (raw["_partition"], raw["_schema"], raw["organisation"]) == (
        "workspace:3",
        1,
        "o1",
    )


async def test_another_adapter_reads_it_and_another_organisation_does_not(
    work_store,
):
    added = await DocumentCoordinatorThreads(work_store, "o1").add(new())

    assert await DocumentCoordinatorThreads(work_store, "o1").get(added.id) == added
    other = DocumentCoordinatorThreads(work_store, "o2")
    assert await other.get(added.id) is None
    assert (await other.of(WEB), await other.listed(5)) == ([], [])

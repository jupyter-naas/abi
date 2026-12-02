import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.coordinator_reasons_contract import (
    ACME,
    WEB,
    CoordinatorReasonsContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.document_coordinator_reasons import (
    REASONS,
    DocumentCoordinatorReasons,
)

pytestmark = pytest.mark.anyio


class TestDocumentCoordinatorReasons(CoordinatorReasonsContract):
    @pytest.fixture
    def reasons(self, work_store):
        return DocumentCoordinatorReasons(work_store, "o1")


async def test_a_reason_is_numbered_by_its_organisation_in_its_coordinator_s_partition(
    work_store,
):
    first = await DocumentCoordinatorReasons(work_store, "o1").add(ACME, "one")
    other = await DocumentCoordinatorReasons(work_store, "o2").add(WEB, "two")

    raw = work_store.documents.get(REASONS.name, "o1:1").data
    assert (first.id, other.id) == (1, 1)
    assert (raw["_partition"], raw["_schema"], raw["organisation"]) == (
        "workspace:3",
        1,
        "o1",
    )


async def test_another_adapter_reads_them_and_another_organisation_does_not(
    work_store,
):
    kept = await DocumentCoordinatorReasons(work_store, "o1").add(WEB, "one")

    assert await DocumentCoordinatorReasons(work_store, "o1").pending(WEB) == [kept]
    other = DocumentCoordinatorReasons(work_store, "o2")
    await other.remove(kept.id)
    await other.clear(WEB)
    assert (await other.pending(WEB), await other.counts()) == ([], {})
    assert await DocumentCoordinatorReasons(work_store, "o1").counts() == {WEB: 1}

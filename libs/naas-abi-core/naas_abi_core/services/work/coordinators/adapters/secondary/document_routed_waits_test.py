import dataclasses

import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.routed_waits_contract import (
    RoutedWaitsContract,
    held,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.document_routed_waits import (
    ROUTED,
    DocumentRoutedWaits,
)

pytestmark = pytest.mark.anyio


class TestDocumentRoutedWaits(RoutedWaitsContract):
    @pytest.fixture
    def routed(self, work_store):
        return DocumentRoutedWaits(work_store, "o1")


async def test_a_wait_lives_in_its_project_and_any_wait_id_names_it(work_store):
    routed = DocumentRoutedWaits(work_store, "o1")
    odd = dataclasses.replace(held("agent:sessions/a b", 45), project_id=3)
    await routed.save(odd)
    await routed.save(held())

    [stored] = [s for s in await work_store.all(ROUTED) if s.data["task"] == 45]
    raw = work_store.documents.get(ROUTED.name, stored.id).data
    assert stored.id.startswith("h:") and "/" not in stored.id
    assert (raw["_partition"], raw["_schema"], raw["organisation"]) == (
        "project:3",
        1,
        "o1",
    )
    assert work_store.documents.get(ROUTED.name, "o1:agent:s7").data["_partition"] == (
        "platform"
    )
    assert [r.wait_id for r in await routed.all()] == ["agent:s7", "agent:sessions/a b"]
    await routed.remove(["agent:sessions/a b"])
    assert await routed.all() == [held()]


async def test_another_adapter_reads_them_and_another_organisation_does_not(
    work_store,
):
    await DocumentRoutedWaits(work_store, "o1").save(held())
    other = DocumentRoutedWaits(work_store, "o2")
    await other.remove(["agent:s7"])

    assert await DocumentRoutedWaits(work_store, "o1").all() == [held()]
    assert await other.all() == []

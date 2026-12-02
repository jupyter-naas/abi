import pytest

from naas_abi_core.services.document.DocumentPort import VersionConflict
from naas_abi_core.services.work.coordinators.adapters.contracts.coordinator_requests_contract import (
    GLOBEX,
    T0,
    CoordinatorRequestsContract,
    draft,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.document_coordinator_requests import (
    REQUESTS,
    DocumentCoordinatorRequests,
)
from naas_abi_core.services.work.coordinators.domain.request_models import (
    FollowUp,
    RequestState,
)
from naas_abi_core.services.work.store.documents import COUNTER as COUNTER_DOCUMENT
from naas_abi_core.services.work.store.documents import Partition

pytestmark = pytest.mark.anyio


class TestDocumentCoordinatorRequests(CoordinatorRequestsContract):
    @pytest.fixture
    def store(self, work_store):
        return DocumentCoordinatorRequests(work_store, "o1")


async def test_a_request_lives_in_its_coordinator_s_partition(work_store):
    kept = await DocumentCoordinatorRequests(work_store, "o1").add(
        draft(key=GLOBEX), T0
    )

    raw = work_store.documents.get(REQUESTS.name, f"o1:{kept.id}").data
    assert (raw["_partition"], raw["_schema"], raw["organisation"]) == (
        "workspace:3",
        1,
        "o1",
    )


async def test_another_adapter_settles_it_and_another_organisation_does_not(
    work_store,
):
    kept = await DocumentCoordinatorRequests(work_store, "o1").add(draft(), T0)
    other = DocumentCoordinatorRequests(work_store, "o2")

    assert await other.settle(kept.id, RequestState.DECLINED, T0, "No.", 0) is None
    assert (await other.get(kept.id), await other.open()) == (None, [])
    again = DocumentCoordinatorRequests(work_store, "o1")
    settled = await again.settle(kept.id, RequestState.DECLINED, T0, "No.", 0)
    assert settled is not None and await again.get(kept.id) == settled


async def test_owed_at_is_set_only_while_a_settled_request_owes_something(work_store):
    store = DocumentCoordinatorRequests(work_store, "o1")
    kept = await store.add(draft(), T0)

    def owed_at():
        return work_store.documents.get(REQUESTS.name, f"o1:{kept.id}").data["owed_at"]

    assert owed_at() is None
    await store.settle(kept.id, RequestState.DECLINED, T0, "No.", 0, (FollowUp.ENTRY,))
    assert owed_at() == T0
    await store.followed(kept.id, FollowUp.ENTRY)
    assert owed_at() is None and await store.owed() == []


async def test_a_new_request_is_created_only_never_written_over_one(work_store):
    store = DocumentCoordinatorRequests(work_store, "o1")
    taken = await store.add(draft(), T0)
    await work_store.put(  # the counter moved back: its next number is taken already
        COUNTER_DOCUMENT,
        "organisation:o1:coordinator_requests",
        Partition.organisation("o1"),
        {"value": 0},
    )

    with pytest.raises(VersionConflict):
        await store.add(draft(), T0)
    assert await store.get(taken.id) == taken

import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.proposal_store_contract import (
    T0,
    WEB,
    ProposalStoreContract,
    draft,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.document_proposal_store import (
    PROPOSALS,
    DocumentProposalStore,
)
from naas_abi_core.services.work.coordinators.domain.proposal_models import Settled

pytestmark = pytest.mark.anyio


class TestDocumentProposalStore(ProposalStoreContract):
    @pytest.fixture
    def store(self, work_store):
        return DocumentProposalStore(work_store, "o1")


async def test_a_proposal_lives_in_its_project_s_partition(work_store):
    kept = await DocumentProposalStore(work_store, "o1").add(draft(), T0)

    raw = work_store.documents.get(PROPOSALS.name, f"o1:{kept.id}").data
    assert (raw["_partition"], raw["_schema"], raw["organisation"]) == (
        "project:3",
        1,
        "o1",
    )


async def test_another_adapter_settles_it_and_another_organisation_does_not(
    work_store,
):
    kept = await DocumentProposalStore(work_store, "o1").add(draft(), T0)
    other = DocumentProposalStore(work_store, "o2")

    assert await other.settle(kept.id, Settled.DROPPED, T0, None, "No", False) is None
    assert (await other.open(), await other.made_from(42)) == ([], 0)
    assert await other.open_counts([WEB]) == {WEB: 0}
    again = DocumentProposalStore(work_store, "o1")
    assert (await again.open_counts([WEB]), await again.made_from(42)) == ({WEB: 1}, 1)

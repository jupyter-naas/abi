import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.coordinator_sessions_contract import (
    LIVE,
    WEB,
    CoordinatorSessionsContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.document_coordinator_sessions import (
    SESSIONS,
    DocumentCoordinatorSessions,
)

pytestmark = pytest.mark.anyio


class TestDocumentCoordinatorSessions(CoordinatorSessionsContract):
    @pytest.fixture
    def sessions(self, work_store):
        return DocumentCoordinatorSessions(work_store, "o1")


async def test_a_session_lives_in_its_coordinator_s_partition(work_store):
    await DocumentCoordinatorSessions(work_store, "o1").save(LIVE)

    raw = work_store.documents.get(SESSIONS.name, "project:3:ann").data
    assert (raw["_partition"], raw["_schema"], raw["organisation"]) == (
        "project:3",
        1,
        "o1",
    )


async def test_another_adapter_reads_it_and_another_organisation_does_not(
    work_store,
):
    await DocumentCoordinatorSessions(work_store, "o1").save(LIVE)

    assert await DocumentCoordinatorSessions(work_store, "o1").get(WEB) == LIVE
    other = DocumentCoordinatorSessions(work_store, "o2")
    assert (await other.get(WEB), await other.all()) == (None, [])

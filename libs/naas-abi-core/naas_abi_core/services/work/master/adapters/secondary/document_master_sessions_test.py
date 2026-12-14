import pytest

from naas_abi_core.services.work.master.adapters.contracts.master_sessions_contract import (
    FOR_ACME,
    MASTER,
    WEB,
    MasterSessionsContract,
)
from naas_abi_core.services.work.master.adapters.secondary.document_master_sessions import (
    SESSIONS,
    DocumentMasterSessions,
)
from naas_abi_core.services.work.master.domain.models import (
    MasterKey,
    MasterKind,
    MasterSession,
    person_key,
)

pytestmark = pytest.mark.anyio

OWNER_KEY = person_key("o1", "ann")


class TestDocumentMasterSessions(MasterSessionsContract):
    @pytest.fixture
    def sessions(self, work_store):
        return DocumentMasterSessions(work_store, "o1")


async def test_each_master_lives_in_its_key_s_partition(work_store):
    sessions = DocumentMasterSessions(work_store, "o1")
    web = MasterSession(WEB, 3, "claude", label="Coordinator · acme/web")
    for session in (MASTER, FOR_ACME, web):
        await sessions.save(session)

    stored = {
        s.id: work_store.documents.get(SESSIONS.name, s.id).data["_partition"]
        for s in await work_store.all(SESSIONS)
    }

    assert stored == {
        "person:o1:ann": "organisation:o1",
        "workspace:w1:ann": "workspace:w1",
        "project:3:ann": "project:3",
    }


async def test_an_organisation_reads_and_writes_only_its_own_masters(work_store):
    o1, o2 = (
        DocumentMasterSessions(work_store, "o1"),
        DocumentMasterSessions(work_store, "o2"),
    )
    await o1.save(MASTER)
    await o1.save(FOR_ACME)
    await o2.save(MasterSession(person_key("o2", "ann"), 8, "codex"))

    assert [s.key for s in await o2.all()] == [person_key("o2", "ann")]
    assert await o2.get(FOR_ACME.key) is None
    with pytest.raises(ValueError, match="another organisation"):
        await o2.save(MASTER)
    with pytest.raises(ValueError, match="another organisation"):
        await o2.save(FOR_ACME)
    with pytest.raises(ValueError, match="another organisation"):
        await o2.save(
            MasterSession(MasterKey(MasterKind.ORGANISATION, "o1", "ann"), 3, "claude")
        )


async def test_a_master_saved_before_shape_2_runs_for_no_one_named(work_store):
    """Shape 1 had no `by`: it reads as None."""
    sessions = DocumentMasterSessions(work_store, "o1")
    await sessions.save(MASTER)
    stored = work_store.documents.get(SESSIONS.name, "person:o1:ann")
    old = {k: v for k, v in stored.data.items() if k != "by"}
    work_store.documents.put(SESSIONS.name, "person:o1:ann", {**old, "_schema": 1})

    assert (await sessions.get(OWNER_KEY)).by is None

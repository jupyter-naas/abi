import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.conversation_log_contract import (
    ACME,
    WEB,
    ConversationLogContract,
    entry,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.document_conversation_log import (
    ENTRIES,
    READS,
    DocumentConversationLog,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    EntryKind,
    LogTally,
)

pytestmark = pytest.mark.anyio


class TestDocumentConversationLog(ConversationLogContract):
    @pytest.fixture
    def log(self, work_store):
        return DocumentConversationLog(work_store, "o1")


async def test_an_entry_and_a_read_mark_live_in_their_coordinator_s_partition(
    work_store,
):
    log = DocumentConversationLog(work_store, "o1")
    added = await log.add(entry(EntryKind.YOU, author="Ada", key=ACME, thread_id=7))
    await log.mark_read(ACME, added.id, thread=7)

    raw = work_store.documents.get(ENTRIES.name, f"o1:{added.id}").data
    read = work_store.documents.get(READS.name, "workspace:3:ann:thread:7").data
    assert (raw["_partition"], raw["_schema"], raw["organisation"]) == (
        "workspace:3",
        1,
        "o1",
    )
    assert (raw["by_you"], raw["addressed"], raw["thread"]) == (False, True, 7)
    assert (read["_partition"], read["_schema"], read["entry"]) == (
        "workspace:3",
        1,
        added.id,
    )


async def test_another_adapter_reads_it_and_another_organisation_does_not(
    work_store,
):
    added = await DocumentConversationLog(work_store, "o1").add(entry(EntryKind.REPLY))
    await DocumentConversationLog(work_store, "o1").mark_read(WEB, added.id)

    again = DocumentConversationLog(work_store, "o1")
    assert await again.page(WEB, None, 50) == [added]
    assert await again.read_up_to(WEB) == added.id
    other = DocumentConversationLog(work_store, "o2")
    assert await other.page(WEB, None, 50) == []
    assert await other.read_up_to(WEB) == 0
    assert await other.tallies([WEB]) == {WEB: LogTally()}

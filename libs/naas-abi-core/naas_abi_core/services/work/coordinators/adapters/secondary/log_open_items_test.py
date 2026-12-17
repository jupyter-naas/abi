from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.open_items_contract import (
    OpenItemsContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_conversation_log import (
    InMemoryConversationLog,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_proposal_store import (
    InMemoryProposalStore,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.log_open_items import (
    LogOpenItems,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    EntryKind,
    LogTally,
    NewEntry,
    project_key,
    workspace_key,
)
from naas_abi_core.services.work.coordinators.domain.proposal_models import (
    ProposalDraft,
    Settled,
)

pytestmark = pytest.mark.anyio

WEB = project_key(3, "ann")
AT = datetime(2026, 11, 11, tzinfo=UTC)


class TestLogOpenItems(OpenItemsContract):
    @pytest.fixture
    def items(self):
        return LogOpenItems(InMemoryConversationLog())


async def test_each_message_said_to_it_is_open_until_it_replies():
    log = InMemoryConversationLog()
    items = LogOpenItems(log)
    await log.add(NewEntry(WEB, EntryKind.YOU, "Look at task 44.", AT, author="Ada"))
    await log.add(
        NewEntry(WEB, EntryKind.MESSAGE, "And task 45.", AT, author="the Master")
    )
    await log.add(NewEntry(WEB, EntryKind.WOKE, "Task 46 is blocked", AT))
    assert await items.count(WEB) == 2

    await log.add(NewEntry(WEB, EntryKind.REPLY, "Both done.", AT))
    assert await items.count(WEB) == 0

    await log.add(
        NewEntry(
            WEB, EntryKind.MESSAGE, "Sent down.", AT, recipient="Coordinator · x/y"
        )
    )
    await log.add(NewEntry(WEB, EntryKind.YOU, "One more.", AT, author="Ada"))
    assert await items.count(WEB) == 1
    assert await items.count_all([WEB]) == {WEB: 1}


class TestLogOpenItemsWithProposals(OpenItemsContract):
    @pytest.fixture
    def items(self):
        return LogOpenItems(InMemoryConversationLog(), InMemoryProposalStore())


async def test_open_proposals_are_open_items_alongside_unanswered_messages():
    log, store = InMemoryConversationLog(), InMemoryProposalStore()
    items = LogOpenItems(log, store)
    api = project_key(4, "ann")
    await log.add(NewEntry(WEB, EntryKind.YOU, "Look at task 44.", AT, author="Ada"))
    first = await store.add(
        ProposalDraft(3, 42, "the Builder agent of task 42", "One", person="ann"), AT
    )
    await store.add(
        ProposalDraft(3, 42, "the Builder agent of task 42", "Two", person="ann"), AT
    )
    await store.add(
        ProposalDraft(4, 50, "the Builder agent of task 50", "Three", person="ann"), AT
    )
    await store.add(  # bob's: his coordinator of web has it open, not ann's
        ProposalDraft(3, 51, "the Builder agent of task 51", "Four", person="bob"), AT
    )
    assert await items.count(WEB) == 3

    await store.settle(first.id, Settled.DROPPED, AT, None, "No.", False)

    assert await items.count(WEB) == 2
    assert await items.count_all([WEB, api]) == {WEB: 2, api: 1}


async def test_proposal_counts_given_are_not_read_again():
    """A board build reads the open proposals once, and the open items take them."""
    log = InMemoryConversationLog()

    class Unread(InMemoryProposalStore):
        async def open_counts(self, keys):
            raise AssertionError("read twice")

    items = LogOpenItems(log, Unread())
    await log.add(NewEntry(WEB, EntryKind.YOU, "Look at task 44.", AT, author="Ada"))

    assert await items.count_all([WEB], {WEB: 2}) == {WEB: 3}


async def test_the_waits_it_holds_are_open_items_too():
    log = InMemoryConversationLog()
    items = LogOpenItems(log, held=lambda: {WEB: 2})
    await log.add(NewEntry(WEB, EntryKind.YOU, "Look at task 44.", AT, author="Ada"))

    assert await items.count(WEB) == 3
    assert await items.count(workspace_key("w1", "ann")) == 0
    assert await items.count_all([WEB]) == {WEB: 3}


async def test_tallies_read_already_are_not_read_again():
    log = InMemoryConversationLog()
    items = LogOpenItems(log)
    await log.add(NewEntry(WEB, EntryKind.YOU, "Look at task 44.", AT, author="Ada"))

    assert await items.count_all([WEB], tallies={WEB: LogTally(unanswered=5)}) == {
        WEB: 5
    }


async def test_a_thread_s_messages_are_its_own_open_items_until_its_agent_replies_there():
    log = InMemoryConversationLog()
    items = LogOpenItems(log)
    await log.add(
        NewEntry(WEB, EntryKind.YOU, "Fix the CI.", AT, author="Ada", thread_id=7)
    )
    await log.add(NewEntry(WEB, EntryKind.REPLY, "Main chat reply.", AT))
    assert (await items.count_thread(WEB, 7), await items.count(WEB)) == (1, 0)

    await log.add(NewEntry(WEB, EntryKind.REPLY, "On it.", AT, thread_id=7))
    assert await items.count_thread(WEB, 7) == 0


async def test_the_waits_a_thread_holds_are_its_open_items_not_its_coordinator_s():
    """A thread holding a wait doesn't stop for being idle, and its coordinator's count leaves it out."""
    log = InMemoryConversationLog()
    items = LogOpenItems(log, held=lambda: {WEB: 1}, held_threads=lambda: {7: 2})
    await log.add(
        NewEntry(WEB, EntryKind.YOU, "Fix the CI.", AT, author="Ada", thread_id=7)
    )

    assert (await items.count_thread(WEB, 7), await items.count_thread(WEB, 8)) == (
        3,
        0,
    )
    assert await items.count(WEB) == 1

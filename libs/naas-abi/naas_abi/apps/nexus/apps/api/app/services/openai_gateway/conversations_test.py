"""A gateway chat kept as the person's Nexus conversation (#2047): written as the Nexus chat
writes one, in a real database (``nexus_db``), and read back as the chat lists it."""

from __future__ import annotations

import pytest
from naas_abi.apps.nexus.apps.api.app.services.chat.adapters.secondary.postgres import (
    ChatSecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.openai_gateway import conversations


class _User:
    def __init__(self, user_id: str) -> None:
        self.id = user_id
        self.name = user_id.title()


@pytest.fixture
def recorded_in(nexus_db):
    before = conversations.configure(nexus_db)
    yield nexus_db
    conversations.configure(before)


async def _read(sessions, user_id: str, workspace_id: str):
    async with sessions() as session:
        store = ChatSecondaryAdapterPostgres(db=session)
        listed = await store.list_conversations_by_workspace(workspace_id, user_id, 50, 0)
        messages = {
            c.id: [(m.role, m.content) for m in await store.list_messages_by_conversation(c.id)]
            for c in listed
        }
        return listed, messages


@pytest.mark.asyncio
async def test_a_gateway_chat_is_the_callers_conversation(team: NexusIam, recorded_in) -> None:
    turn = {"workspace_id": "ws-1", "chat_id": "abc123def4", "agent": "aia"}
    assert await conversations.record_turn(
        user=_User("member"), prompt="hi", answer="Hello", **turn
    )
    assert await conversations.record_turn(
        user=_User("member"), prompt="again", answer="Hello again", **turn
    )
    [conversation], messages = await _read(recorded_in, "member", "ws-1")
    assert conversation.id == "openai-abc123def4"
    assert (conversation.title, conversation.agent) == ("hi", "aia")
    assert messages[conversation.id] == [
        ("user", "hi"),
        ("assistant", "Hello"),
        ("user", "again"),
        ("assistant", "Hello again"),
    ]
    # Someone else naming the same chat writes nothing into it.
    assert not await conversations.record_turn(
        user=_User("admin"), prompt="mine?", answer="no", **turn
    )
    assert len((await _read(recorded_in, "member", "ws-1"))[1][conversation.id]) == 4


@pytest.mark.asyncio
async def test_two_turns_that_both_start_the_conversation_keep_both(
    team: NexusIam, recorded_in, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A first record still writing (past ``RECORD_SECONDS``) when the next turn comes:
    both find no conversation and both create it. The second appends to the first's,
    it is not lost."""
    import asyncio

    both_looked = asyncio.Barrier(2)
    looks = 0
    real = ChatSecondaryAdapterPostgres.get_conversation_by_id

    async def racing(self, conversation_id: str):
        nonlocal looks
        found = await real(self, conversation_id)
        looks += 1
        if looks <= 2:
            await both_looked.wait()  # neither has created it yet
        return found

    monkeypatch.setattr(ChatSecondaryAdapterPostgres, "get_conversation_by_id", racing)
    turn = {"workspace_id": "ws-1", "chat_id": "race000001", "agent": "aia"}
    first, second = await asyncio.gather(
        conversations.record_turn(user=_User("member"), prompt="hi", answer="Hello", **turn),
        conversations.record_turn(user=_User("member"), prompt="again", answer="Again", **turn),
    )
    assert first and second
    [conversation], messages = await _read(recorded_in, "member", "ws-1")
    assert sorted(messages[conversation.id]) == sorted(
        [("user", "hi"), ("assistant", "Hello"), ("user", "again"), ("assistant", "Again")]
    )


@pytest.mark.asyncio
async def test_no_conversation_where_the_caller_writes_none(team: NexusIam, recorded_in) -> None:
    """A stranger to the workspace keeps no conversation there."""
    assert not await conversations.record_turn(
        user=_User("stranger"),
        workspace_id="ws-1",
        chat_id="feedbeef01",
        agent="aia",
        prompt="hi",
        answer="Hello",
    )
    assert (await _read(recorded_in, "stranger", "ws-1"))[0] == []

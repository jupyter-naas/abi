from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from naas_abi.apps.nexus.apps.api.app.services.auth.port import AuthUserRecord
from naas_abi.apps.nexus.apps.api.app.services.chat.chat__schema import (
    ChatInputMessage,
    CompleteChatInput,
)
from naas_abi.apps.nexus.apps.api.app.services.chat.port import (
    ChatConversationRecord,
    ChatMessageRecord,
)
from naas_abi.apps.nexus.apps.api.app.services.chat.service import (
    _SKILLS_HANDOFF_NOTE,
    AGENT_MEMORY_UNAVAILABLE,
    AGENT_SYSTEM_PROMPTS,
    REGENERATION_DIRECTIVE,
    AgentMemoryUnavailable,
    ChatService,
    ResolvedProvider,
    _render_documents_context_block,
    _render_slides_context_block,
)
from naas_abi.apps.nexus.apps.api.app.services.provider_runtime import Message as ProviderMessage
from naas_abi_core.services.agent.context import (
    slides_active_slug,
    slides_brief,
    slides_creation_intent,
    slides_research_queries,
    slides_research_required,
)


def _conversation(now: datetime) -> ChatConversationRecord:
    return ChatConversationRecord(
        id="conv-1",
        workspace_id="ws-1",
        user_id="user-1",
        title="Title",
        agent="aia",
        created_at=now,
        updated_at=now,
    )


def _message(
    message_id: str,
    role: str,
    content: str = "",
    agent: str | None = None,
    metadata_: str | None = None,
) -> ChatMessageRecord:
    return ChatMessageRecord(
        id=message_id,
        conversation_id="conv-1",
        role=role,
        content=content,
        agent=agent,
        metadata_=metadata_,
        created_at=datetime.now(),
    )


@pytest.mark.asyncio
async def test_list_conversations_delegates_to_adapter() -> None:
    adapter = SimpleNamespace(
        list_conversations_by_workspace=AsyncMock(return_value=[]),
    )
    service = ChatService(adapter=adapter)

    result = await service.list_conversations(
        user_id="user-1",
        workspace_id="ws-1",
        limit=10,
        offset=5,
    )

    assert result == []
    adapter.list_conversations_by_workspace.assert_awaited_once_with(
        workspace_id="ws-1",
        user_id="user-1",
        limit=10,
        offset=5,
    )


@pytest.mark.asyncio
async def test_get_or_create_conversation_updates_agent_for_existing_thread() -> None:
    now = datetime.now()
    adapter = SimpleNamespace(
        get_conversation_by_id_for_user=AsyncMock(
            return_value=ChatConversationRecord(
                id="conv-1",
                workspace_id="ws-1",
                user_id="user-1",
                title="Title",
                agent="aia",
                created_at=now,
                updated_at=now,
            )
        ),
        get_conversation_by_id=AsyncMock(),
        update_conversation_agent=AsyncMock(),
    )
    service = ChatService(adapter=adapter)

    conversation_id = await service.get_or_create_conversation(
        conversation_id="conv-1",
        workspace_id="ws-1",
        user_id="user-1",
        request_message="hello",
        agent="bob",
        now=now,
    )

    assert conversation_id == "conv-1"
    adapter.update_conversation_agent.assert_awaited_once_with(
        conversation_id="conv-1",
        agent="bob",
        now=now,
    )


@pytest.mark.asyncio
async def test_get_or_create_conversation_requires_workspace_when_creating() -> None:
    adapter = SimpleNamespace(
        get_conversation_by_id_for_user=AsyncMock(return_value=None),
        get_conversation_by_id=AsyncMock(return_value=None),
    )
    service = ChatService(adapter=adapter)

    with pytest.raises(ValueError, match="workspace_id is required"):
        await service.get_or_create_conversation(
            conversation_id=None,
            workspace_id=None,
            user_id="user-1",
            request_message="hello",
            agent="aia",
            now=datetime.now(),
        )


@pytest.mark.asyncio
async def test_create_message_generates_message_id_and_delegates() -> None:
    now = datetime.now()
    adapter = SimpleNamespace(
        get_conversation_by_id_for_user=AsyncMock(return_value=_conversation(now)),
        create_message=AsyncMock(),
    )
    service = ChatService(adapter=adapter)

    message_id = await service.create_message(
        user_id="user-1",
        conversation_id="conv-1",
        role="user",
        content="Hi",
        created_at=now,
    )

    assert message_id.startswith("msg-")
    adapter.create_message.assert_awaited_once_with(
        message_id=message_id,
        conversation_id="conv-1",
        role="user",
        content="Hi",
        agent=None,
        created_at=now,
        metadata_=None,
    )


@pytest.mark.asyncio
async def test_delete_conversation_with_messages_deletes_messages_first() -> None:
    now = datetime.now()
    adapter = SimpleNamespace(
        get_conversation_by_id_for_user=AsyncMock(return_value=_conversation(now)),
        delete_messages_by_conversation=AsyncMock(),
        delete_conversation=AsyncMock(return_value=True),
    )
    service = ChatService(adapter=adapter)

    deleted = await service.delete_conversation_with_messages(
        user_id="user-1",
        conversation_id="conv-1",
    )

    assert deleted is True
    assert adapter.delete_messages_by_conversation.await_count == 1
    assert adapter.delete_conversation.await_count == 1


@pytest.mark.asyncio
async def test_create_streaming_message_pair_creates_user_then_assistant() -> None:
    now = datetime.now()
    adapter = SimpleNamespace(
        get_conversation_by_id_for_user=AsyncMock(return_value=_conversation(now)),
        create_message=AsyncMock(),
    )
    service = ChatService(adapter=adapter)

    user_msg_id, assistant_msg_id = await service.create_streaming_message_pair(
        user_id="user-1",
        conversation_id="conv-1",
        user_content="hello",
        assistant_agent="aia",
        created_at=now,
    )

    assert user_msg_id.startswith("msg-")
    assert assistant_msg_id.startswith("msg-")
    assert adapter.create_message.await_count == 2


@pytest.mark.asyncio
async def test_create_streaming_message_pair_tags_regenerated_turn() -> None:
    now = datetime.now()
    adapter = SimpleNamespace(
        get_conversation_by_id_for_user=AsyncMock(return_value=_conversation(now)),
        create_message=AsyncMock(),
    )
    service = ChatService(adapter=adapter)

    await service.create_streaming_message_pair(
        user_id="user-1",
        conversation_id="conv-1",
        user_content="hello",
        assistant_agent="aia",
        created_at=now,
        regenerate_of="msg-old",
    )

    user_call, assistant_call = adapter.create_message.await_args_list
    assert json.loads(user_call.kwargs["metadata_"]) == {
        "regenerate_replay": True,
        "regenerate_of": "msg-old",
    }
    assert json.loads(assistant_call.kwargs["metadata_"]) == {"regenerate_of": "msg-old"}


@pytest.mark.asyncio
async def test_update_message_metadata_merges_into_existing_payload() -> None:
    now = datetime.now()
    adapter = SimpleNamespace(
        get_conversation_by_id_for_user=AsyncMock(return_value=_conversation(now)),
        list_messages_by_conversation=AsyncMock(
            return_value=[_message("msg-1", "assistant", metadata_='{"superseded_by": "msg-2"}')]
        ),
        update_message_metadata=AsyncMock(return_value=True),
    )
    service = ChatService(adapter=adapter)

    await service.update_message_metadata(
        user_id="user-1",
        conversation_id="conv-1",
        message_id="msg-1",
        metadata={"execution_time": 1.5, "steps": []},
    )

    written = json.loads(adapter.update_message_metadata.await_args.kwargs["metadata"])
    assert written == {
        "superseded_by": "msg-2",
        "execution_time": 1.5,
        "steps": [],
    }


def _feedback_service(metadata_: str | None) -> tuple[ChatService, SimpleNamespace]:
    now = datetime.now()
    adapter = SimpleNamespace(
        get_conversation_by_id_for_user=AsyncMock(return_value=_conversation(now)),
        list_messages_by_conversation=AsyncMock(
            return_value=[_message("msg-1", "assistant", metadata_=metadata_)]
        ),
        update_message_metadata=AsyncMock(return_value=True),
    )
    return ChatService(adapter=adapter), adapter


def _written(adapter: SimpleNamespace) -> dict:
    return json.loads(adapter.update_message_metadata.await_args.kwargs["metadata"])


@pytest.mark.asyncio
async def test_a_dislike_keeps_its_details_and_the_rest_of_the_metadata() -> None:
    service, adapter = _feedback_service('{"steps": [], "feedback": "like"}')

    stored = await service.set_message_feedback(
        user_id="user-1",
        conversation_id="conv-1",
        message_id="msg-1",
        feedback="dislike",
        details={"feedback_type": "wrong", "feedback_detail": "", "feedback_severity": 0},
    )

    assert _written(adapter) == {
        "steps": [],
        "feedback": "dislike",
        "feedback_type": "wrong",
        "feedback_severity": 0,
    }
    assert stored == {
        "feedback": "dislike",
        "feedback_type": "wrong",
        "feedback_detail": None,
        "feedback_severity": 0,
    }


@pytest.mark.asyncio
async def test_a_like_or_a_cleared_feedback_drops_the_dislike_s_details() -> None:
    disliked = '{"steps": [], "feedback": "dislike", "feedback_type": "wrong"}'
    service, adapter = _feedback_service(disliked)
    await service.set_message_feedback(
        user_id="user-1",
        conversation_id="conv-1",
        message_id="msg-1",
        feedback="like",
        details={"feedback_type": "ignored"},
    )
    assert _written(adapter) == {"steps": [], "feedback": "like"}

    service, adapter = _feedback_service(disliked)
    await service.set_message_feedback(
        user_id="user-1", conversation_id="conv-1", message_id="msg-1", feedback=None
    )
    assert _written(adapter) == {"steps": []}


@pytest.mark.asyncio
async def test_feedback_on_a_message_the_conversation_lacks_is_not_found() -> None:
    service, adapter = _feedback_service(None)
    assert (
        await service.set_message_feedback(
            user_id="user-1", conversation_id="conv-1", message_id="nope", feedback="like"
        )
        is None
    )
    adapter.update_message_metadata.assert_not_awaited()


@pytest.mark.asyncio
async def test_feedback_on_another_user_s_conversation_is_refused() -> None:
    service, adapter = _feedback_service(None)
    adapter.get_conversation_by_id_for_user = AsyncMock(return_value=None)
    with pytest.raises(PermissionError):
        await service.set_message_feedback(
            user_id="user-2", conversation_id="conv-1", message_id="msg-1", feedback="like"
        )
    adapter.update_message_metadata.assert_not_awaited()


@pytest.mark.asyncio
async def test_build_provider_messages_skips_regenerated_turns() -> None:
    now = datetime.now()
    adapter = SimpleNamespace(
        get_conversation_by_id_for_user=AsyncMock(return_value=_conversation(now)),
        list_messages_by_conversation=AsyncMock(
            return_value=[
                _message("msg-1", "user", content="what is X?"),
                _message(
                    "msg-2",
                    "assistant",
                    content="stale answer",
                    metadata_='{"superseded_by": "msg-4"}',
                ),
                _message(
                    "msg-3",
                    "user",
                    content="what is X?",
                    metadata_='{"regenerate_replay": true}',
                ),
                _message("msg-4", "assistant", content="fresh answer"),
                _message("msg-5", "user", content="and Y?"),
                _message("msg-6", "assistant", content="answer being refreshed now"),
            ]
        ),
        list_agent_names_by_ids=AsyncMock(return_value={"aia": "AIA"}),
    )
    service = ChatService(adapter=adapter)

    messages = await service.build_provider_messages_with_agents(
        user_id="user-1",
        request=CompleteChatInput(
            message="and Y?",
            agent="aia",
            conversation_id="conv-1",
            regenerate_of="msg-6",
        ),
        current_agent_id="aia",
        conversation_id="conv-1",
    )

    contents = [m.content for m in messages]
    assert "stale answer" not in contents
    assert "answer being refreshed now" not in contents
    assert contents.count("what is X?") == 1
    assert "fresh answer" in contents

    # The replayed prompt is the last user turn and carries the re-run directive:
    # agents keep their own thread memory, so a bare repeat gets answered from it.
    replayed = [c for c in contents if c.endswith("and Y?")]
    assert len(replayed) == 1
    assert replayed[0].startswith(REGENERATION_DIRECTIVE)


@pytest.mark.asyncio
async def test_build_provider_messages_leaves_normal_turn_untouched() -> None:
    now = datetime.now()
    adapter = SimpleNamespace(
        get_conversation_by_id_for_user=AsyncMock(return_value=_conversation(now)),
        list_messages_by_conversation=AsyncMock(
            return_value=[_message("msg-1", "user", content="what is X?")]
        ),
        list_agent_names_by_ids=AsyncMock(return_value={"aia": "AIA"}),
    )
    service = ChatService(adapter=adapter)

    messages = await service.build_provider_messages_with_agents(
        user_id="user-1",
        request=CompleteChatInput(
            message="what is X?",
            agent="aia",
            conversation_id="conv-1",
        ),
        current_agent_id="aia",
        conversation_id="conv-1",
    )

    assert [m.content for m in messages] == ["what is X?"]


@pytest.mark.asyncio
async def test_finalize_streaming_response_updates_message_and_touches_conversation() -> None:
    now = datetime.now()
    adapter = SimpleNamespace(
        get_conversation_by_id_for_user=AsyncMock(return_value=_conversation(now)),
        update_message_content=AsyncMock(return_value=True),
        touch_conversation=AsyncMock(),
    )
    service = ChatService(adapter=adapter)

    await service.finalize_streaming_response(
        user_id="user-1",
        conversation_id="conv-1",
        assistant_message_id="msg-1",
        content="final answer",
        now=now,
    )

    adapter.update_message_content.assert_awaited_once_with("msg-1", "final answer")
    adapter.touch_conversation.assert_awaited_once_with("conv-1", now)


@pytest.mark.asyncio
async def test_get_or_create_conversation_creates_new_for_other_user_conversation() -> None:
    now = datetime.now()
    adapter = SimpleNamespace(
        get_conversation_by_id_for_user=AsyncMock(return_value=None),
        get_conversation_by_id=AsyncMock(
            return_value=ChatConversationRecord(
                id="conv-1",
                workspace_id="ws-1",
                user_id="user-2",
                title="Title",
                agent="aia",
                created_at=now,
                updated_at=now,
            )
        ),
        create_conversation=AsyncMock(
            return_value=ChatConversationRecord(
                id="conv-new",
                workspace_id="ws-1",
                user_id="user-1",
                title="hello",
                agent="aia",
                created_at=now,
                updated_at=now,
            )
        ),
    )
    service = ChatService(adapter=adapter)

    conversation_id = await service.get_or_create_conversation(
        conversation_id="conv-1",
        workspace_id="ws-1",
        user_id="user-1",
        request_message="hello",
        agent="aia",
        now=now,
    )

    assert conversation_id == "conv-new"
    assert adapter.create_conversation.await_count == 1


@pytest.mark.asyncio
async def test_complete_chat_request_without_provider_returns_fallback() -> None:
    now = datetime.now()
    adapter = SimpleNamespace(
        get_conversation_by_id_for_user=AsyncMock(return_value=_conversation(now)),
        create_message=AsyncMock(),
        touch_conversation=AsyncMock(),
    )
    service = ChatService(adapter=adapter)
    service.get_or_create_conversation = AsyncMock(return_value="conv-1")
    service.resolve_provider = AsyncMock(return_value=None)

    result = await service.complete_chat_request(
        request=CompleteChatInput(
            message="hello",
            agent="aia",
            workspace_id="ws-1",
        ),
        user_id="user-1",
        now=now,
    )

    assert result.conversation_id == "conv-1"
    assert result.provider_used is None
    assert "No AI provider available" in result.assistant_content
    assert adapter.create_message.await_count == 2
    adapter.touch_conversation.assert_awaited_once_with("conv-1", now)


@pytest.mark.asyncio
async def test_complete_chat_request_with_provider_uses_completion(monkeypatch) -> None:
    now = datetime.now()
    adapter = SimpleNamespace(
        get_conversation_by_id_for_user=AsyncMock(return_value=_conversation(now)),
        create_message=AsyncMock(),
        touch_conversation=AsyncMock(),
    )
    service = ChatService(adapter=adapter)
    service.get_or_create_conversation = AsyncMock(return_value="conv-1")
    service.resolve_provider = AsyncMock(
        return_value=ResolvedProvider(
            id="p1",
            name="OpenAI",
            type="openai",
            enabled=True,
            endpoint="https://api.openai.com/v1",
            api_key="k",
            account_id=None,
            model="gpt-4o-mini",
        )
    )
    service.build_provider_messages_with_agents = AsyncMock(
        return_value=[ChatInputMessage(role="user", content="hello")]
    )

    captured: dict = {}

    async def _fake_complete_chat(
        messages, config, system_prompt, thread_id=None, injection_preamble=None, workspace_id=None
    ):
        captured["injection_preamble"] = injection_preamble
        return '{"content":"assistant answer"}'

    monkeypatch.setattr(
        "naas_abi.apps.nexus.apps.api.app.services.chat.service.complete_with_provider",
        _fake_complete_chat,
    )

    result = await service.complete_chat_request(
        request=CompleteChatInput(
            message="hello",
            agent="aia",
            workspace_id="ws-1",
            messages=[ChatInputMessage(role="user", content="hello")],
        ),
        user_id="user-1",
        now=now,
    )

    assert result.provider_used == "OpenAI (gpt-4o-mini)"
    assert result.assistant_content == "assistant answer"
    # Cloud providers get their context through ``system_prompt``; the preamble
    # is the ABI-only channel and must stay empty here.
    assert captured["injection_preamble"] is None


@pytest.mark.asyncio
async def test_complete_chat_request_forwards_injection_preamble_for_abi(monkeypatch) -> None:
    """The ABI provider must receive the injection preamble at the real call site.

    ABI agents ignore ``system_prompt`` and build their own, so the preamble is
    the only channel carrying the skills catalog and the user profile. Asserting
    on ``build_abi_injection_preamble`` alone would keep passing if
    ``complete_chat_request`` stopped forwarding it.
    """
    now = datetime.now()
    adapter = SimpleNamespace(
        get_conversation_by_id_for_user=AsyncMock(return_value=_conversation(now)),
        create_message=AsyncMock(),
        touch_conversation=AsyncMock(),
    )
    auth_adapter = SimpleNamespace(
        get_user_by_id=AsyncMock(return_value=_user_record(organization="Acme Corp"))
    )
    service = ChatService(adapter=adapter, auth_adapter=auth_adapter)
    service.get_or_create_conversation = AsyncMock(return_value="conv-1")
    service.resolve_provider = AsyncMock(
        return_value=ResolvedProvider(
            id="p1",
            name="Abi",
            type="abi",
            enabled=True,
            endpoint="inprocess://abi",
            api_key=None,
            account_id=None,
            model="Abi",
        )
    )
    service.build_provider_messages_with_agents = AsyncMock(
        return_value=[ChatInputMessage(role="user", content="hello")]
    )

    captured: dict = {}

    async def _fake_complete_chat(
        messages, config, system_prompt, thread_id=None, injection_preamble=None, workspace_id=None
    ):
        captured["injection_preamble"] = injection_preamble
        return "assistant answer"

    monkeypatch.setattr(
        "naas_abi.apps.nexus.apps.api.app.services.chat.service.complete_with_provider",
        _fake_complete_chat,
    )

    result = await service.complete_chat_request(
        request=CompleteChatInput(
            message="hello",
            agent="abi",
            workspace_id="ws-1",
            messages=[ChatInputMessage(role="user", content="hello")],
        ),
        user_id="user-1",
        now=now,
    )

    assert result.provider_used == "Abi (Abi)"
    preamble = captured["injection_preamble"]
    assert preamble is not None
    assert _SKILLS_HANDOFF_NOTE.strip() in preamble
    assert "Alice Smith" in preamble
    assert "Acme Corp" in preamble


@pytest.mark.asyncio
async def test_complete_chat_request_runs_a_remote_agent_in_its_own_workspace(monkeypatch) -> None:
    """The run is placed where its agent was cleared (the resolved provider's
    workspace), whatever workspace the request names, or none."""
    now = datetime.now()
    adapter = SimpleNamespace(
        get_conversation_by_id_for_user=AsyncMock(return_value=_conversation(now)),
        create_message=AsyncMock(),
        touch_conversation=AsyncMock(),
    )
    service = ChatService(adapter=adapter, auth_adapter=SimpleNamespace())
    service.get_or_create_conversation = AsyncMock(return_value="conv-1")
    service.build_remote_agent_preamble = AsyncMock(return_value=None)
    service.resolve_provider = AsyncMock(
        return_value=ResolvedProvider(
            id="remote-a-9",
            name="Remote (acme.research)",
            type="remote",
            enabled=True,
            endpoint=None,
            api_key=None,
            account_id=None,
            model="acme.research/Researcher",
            run_workspace_id="ws-1",
        )
    )
    service.build_provider_messages_with_agents = AsyncMock(
        return_value=[ChatInputMessage(role="user", content="hello")]
    )
    placed: list = []

    async def _fake_complete_chat(
        messages, config, system_prompt, thread_id=None, injection_preamble=None, workspace_id=None
    ):
        placed.append(workspace_id)
        return "remote answer"

    monkeypatch.setattr(
        "naas_abi.apps.nexus.apps.api.app.services.chat.service.complete_with_provider",
        _fake_complete_chat,
    )

    for named in ("ws-2", None):
        await service.complete_chat_request(
            request=CompleteChatInput(
                message="hello",
                agent="a-9",
                workspace_id=named,
                conversation_id="conv-1",
                messages=[ChatInputMessage(role="user", content="hello")],
            ),
            user_id="user-1",
            now=now,
        )

    assert placed == ["ws-1", "ws-1"]


_WEAK_SLIDES_MODEL = "gpt-4.1-mini"
_SLIDES_CONTEXT_VARS = (
    slides_active_slug,
    slides_brief,
    slides_creation_intent,
    slides_research_queries,
    slides_research_required,
)


async def _complete_and_capture_llm_model(monkeypatch, message: str) -> str | None:
    """Run the non-streaming turn and report the model that reached the provider."""
    now = datetime.now()
    adapter = SimpleNamespace(
        get_conversation_by_id_for_user=AsyncMock(return_value=_conversation(now)),
        create_message=AsyncMock(),
        touch_conversation=AsyncMock(),
    )
    service = ChatService(adapter=adapter)
    service.get_or_create_conversation = AsyncMock(return_value="conv-1")
    service.resolve_provider = AsyncMock(
        return_value=ResolvedProvider(
            id="p1",
            name="OpenAI",
            type="openai",
            enabled=True,
            endpoint="https://api.openai.com/v1",
            api_key="k",
            account_id=None,
            model="gpt-4o-mini",
            llm_model=_WEAK_SLIDES_MODEL,
        )
    )
    service.build_provider_messages_with_agents = AsyncMock(
        return_value=[ChatInputMessage(role="user", content=message)]
    )

    captured: dict = {}

    async def _fake_complete_chat(
        messages, config, system_prompt, thread_id=None, injection_preamble=None, workspace_id=None
    ):
        captured["llm_model"] = config.llm_model
        return "assistant answer"

    monkeypatch.setattr(
        "naas_abi.apps.nexus.apps.api.app.services.chat.service.complete_with_provider",
        _fake_complete_chat,
    )

    # complete_chat_request arms the request-scoped slides gates. Reset them so
    # this turn cannot change how a later test's gate behaves.
    tokens = [(var, var.set(var.get())) for var in _SLIDES_CONTEXT_VARS]
    try:
        await service.complete_chat_request(
            request=CompleteChatInput(
                message=message,
                agent="abi",
                workspace_id="ws-1",
                messages=[ChatInputMessage(role="user", content=message)],
            ),
            user_id="user-1",
            now=now,
        )
    finally:
        for var, token in tokens:
            var.reset(token)
    return captured["llm_model"]


@pytest.mark.asyncio
async def test_complete_chat_request_upgrades_the_model_for_a_deck_brief(
    monkeypatch,
) -> None:
    """The non-streaming path has to hand the user brief to the slides policy.

    ``apply_slides_model_override`` needs the message to spot a deck request
    when no deck is open, and that is the turn that writes the whole deck. The
    policy unit tests pass whatever this call site does, so without a test here
    it can stop passing ``request.message`` and stay green while every
    chat-created deck silently runs on a mini model.
    """
    from naas_abi.agents.slides import configured_slides_model

    reached = await _complete_and_capture_llm_model(
        monkeypatch, "create a deck on the latest developments in EU chip policy"
    )

    assert reached == configured_slides_model()


@pytest.mark.asyncio
async def test_complete_chat_request_keeps_the_selected_model_for_plain_chat(
    monkeypatch,
) -> None:
    """Guard against over-triggering: an ordinary turn keeps the user's model."""
    reached = await _complete_and_capture_llm_model(monkeypatch, "what is 2 + 2?")

    assert reached == _WEAK_SLIDES_MODEL


# ---------------------------------------------------------------------------
# Tests: _inject_chat_vector_context (agent retrieval)
# ---------------------------------------------------------------------------


def _make_service_with_no_adapter() -> ChatService:
    return ChatService(adapter=SimpleNamespace())


def _msg(role: str, content: str) -> ProviderMessage:
    return ProviderMessage(role=role, content=content)


def test_inject_returns_unchanged_when_no_conversation_id() -> None:
    service = _make_service_with_no_adapter()
    msgs = [_msg("user", "What is the capital of France?")]
    result, sources = service._inject_chat_vector_context(
        provider_messages=msgs,
        conversation_id=None,
        user_id="u",
        embedding_model="hash-v1",
        embedding_dimension=32,
    )
    assert result == msgs
    assert sources == []


def test_inject_returns_unchanged_when_no_user_message() -> None:
    service = _make_service_with_no_adapter()
    msgs = [_msg("system", "You are an assistant.")]
    result, sources = service._inject_chat_vector_context(
        provider_messages=msgs,
        conversation_id="conv-1",
        user_id="u",
        embedding_model="hash-v1",
        embedding_dimension=32,
    )
    assert result == msgs
    assert sources == []


def test_inject_returns_unchanged_when_abimmodule_unavailable() -> None:
    """When ABIModule is not initialised (e.g. unit tests), retrieval should be a no-op."""
    service = _make_service_with_no_adapter()
    msgs = [_msg("user", "Tell me about the document.")]
    # ABIModule.get_instance() will raise or return None in this context → graceful fallback
    result, sources = service._inject_chat_vector_context(
        provider_messages=msgs,
        conversation_id="conv-1",
        user_id="u",
        embedding_model="hash-v1",
        embedding_dimension=32,
    )
    # Should return the original messages unchanged (no crash)
    assert result is msgs or result == msgs
    assert sources == []


def test_inject_returns_unchanged_when_collection_does_not_exist(monkeypatch) -> None:
    """If the collection is absent the chat flow must continue without retrieval."""

    @dataclass
    class _FakeVectorStore:
        def list_collections(self):
            return []  # collection does not exist

    class _FakeEngine:
        class services:
            vector_store = _FakeVectorStore()

    class _FakeModule:
        engine = _FakeEngine()

        @classmethod
        def get_instance(cls):
            return cls()

    monkeypatch.setattr(
        "naas_abi.apps.nexus.apps.api.app.services.chat.service.ABIModule",
        _FakeModule,
        raising=False,
    )

    service = _make_service_with_no_adapter()
    msgs = [_msg("user", "Tell me about the document.")]
    result, sources = service._inject_chat_vector_context(
        provider_messages=msgs,
        conversation_id="conv-1",
        user_id="u",
        embedding_model="hash-v1",
        embedding_dimension=32,
    )
    assert result == msgs
    assert sources == []


def test_inject_augments_user_message_when_collection_exists(monkeypatch) -> None:
    """When matching chunks exist the last user message must include the context block."""
    from naas_abi.apps.nexus.apps.api.app.services.chat.chat_file_embeddings import (
        build_chat_collection_name,
    )

    @dataclass
    class _FakeMatch:
        metadata: dict
        score: float = 0.9

    class _FakeVectorStore:
        def list_collections(self):
            return [build_chat_collection_name("conv-1")]

        def search_similar(self, collection_name, query_vector, k, **kwargs):
            return [
                _FakeMatch(
                    metadata={
                        "user_id": "u",
                        "filename": "report.txt",
                        "text": "Important fact from the document.",
                    },
                )
            ]

    class _FakeEngine:
        class services:
            vector_store = _FakeVectorStore()

    class _FakeModule:
        engine = _FakeEngine()

        @classmethod
        def get_instance(cls):
            return cls()

    monkeypatch.setattr("naas_abi.ABIModule", _FakeModule, raising=False)

    service = _make_service_with_no_adapter()
    msgs = [_msg("user", "Tell me about the document.")]
    result, sources = service._inject_chat_vector_context(
        provider_messages=msgs,
        conversation_id="conv-1",
        user_id="u",
        embedding_model="hash-v1",
        embedding_dimension=32,
    )

    assert len(result) == 1
    assert "DOCUMENT CONTEXT" in result[0].content
    assert "Important fact from the document." in result[0].content
    assert sources == ["report.txt"]


def test_inject_embeds_the_question_with_the_index_model(monkeypatch) -> None:
    """The index records the model its vectors come from: the question is embedded
    with it (and its dimension), not with the caller's default."""
    from naas_abi.apps.nexus.apps.api.app.services.chat.chat_file_embeddings import (
        build_chat_collection_name,
    )
    from naas_abi_core.services.vector_store.IVectorStorePort import CollectionInfo

    @dataclass
    class _FakeMatch:
        metadata: dict
        score: float = 0.9

    queries: list[int] = []

    class _FakeVectorStore:
        def list_collections(self):
            return [build_chat_collection_name("conv-1")]

        def get_collection_info(self, collection_name):
            return CollectionInfo(collection_name, 16, "cosine", 1, "hash-v1")

        def search_similar(self, collection_name, query_vector, k, **kwargs):
            queries.append(len(query_vector))
            return [_FakeMatch(metadata={"user_id": "u", "filename": "a.txt", "text": "Fact."})]

    class _FakeEngine:
        class services:
            vector_store = _FakeVectorStore()

    class _FakeModule:
        engine = _FakeEngine()

        @classmethod
        def get_instance(cls):
            return cls()

    monkeypatch.setattr("naas_abi.ABIModule", _FakeModule, raising=False)

    service = _make_service_with_no_adapter()
    msgs = [_msg("user", "Tell me about the document.")]
    result, sources = service._inject_chat_vector_context(
        provider_messages=msgs, conversation_id="conv-1", user_id="u"
    )

    assert queries == [16]
    assert sources == ["a.txt"]


def test_inject_skips_chunks_from_other_users(monkeypatch) -> None:
    """Chunks belonging to a different user must not be injected (user isolation)."""
    from naas_abi.apps.nexus.apps.api.app.services.chat.chat_file_embeddings import (
        build_chat_collection_name,
    )

    @dataclass
    class _FakeMatch:
        metadata: dict
        score: float = 0.9

    class _FakeVectorStore:
        def list_collections(self):
            return [build_chat_collection_name("conv-1")]

        def search_similar(self, collection_name, query_vector, k, **kwargs):
            return [
                _FakeMatch(
                    metadata={
                        "user_id": "other-user",
                        "filename": "secret.txt",
                        "text": "Secret data belonging to another user.",
                    },
                )
            ]

    class _FakeEngine:
        class services:
            vector_store = _FakeVectorStore()

    class _FakeModule:
        engine = _FakeEngine()

        @classmethod
        def get_instance(cls):
            return cls()

    monkeypatch.setattr("naas_abi.ABIModule", _FakeModule, raising=False)

    service = _make_service_with_no_adapter()
    msgs = [_msg("user", "Tell me about the document.")]
    result, sources = service._inject_chat_vector_context(
        provider_messages=msgs,
        conversation_id="conv-1",
        user_id="u",  # different from "other-user"
        embedding_model="hash-v1",
        embedding_dimension=32,
    )
    # No chunks from other-user → message must be unaugmented
    assert result == msgs
    assert sources == []


# ---------------------------------------------------------------------------
# Tests: build_system_prompt (user profile injection on first turn)
# ---------------------------------------------------------------------------


def _user_record(
    name: str = "Alice Smith",
    email: str = "alice@example.com",
    organization: str | None = None,
    job_title: str | None = None,
    bio: str | None = None,
) -> AuthUserRecord:
    return AuthUserRecord(
        id="user-1",
        email=email,
        name=name,
        created_at=datetime.now(),
        organization=organization,
        job_title=job_title,
        bio=bio,
    )


@pytest.mark.asyncio
async def test_build_system_prompt_injects_user_on_first_turn() -> None:
    auth_adapter = SimpleNamespace(
        get_user_by_id=AsyncMock(
            return_value=_user_record(
                organization="Acme Corp",
                job_title="CTO",
                bio="Loves bicycles.",
            )
        )
    )
    service = ChatService(adapter=SimpleNamespace(), auth_adapter=auth_adapter)

    prompt = await service.build_system_prompt(
        agent="aia",
        explicit_system_prompt=None,
        prior_messages=[ChatInputMessage(role="user", content="hi")],
        user_id="user-1",
    )

    assert AGENT_SYSTEM_PROMPTS["aia"] in prompt
    assert "Name: Alice Smith" in prompt
    assert "Email: alice@example.com" in prompt
    assert "Organization: Acme Corp" in prompt
    assert "Job title: CTO" in prompt
    assert "Bio: Loves bicycles." in prompt
    auth_adapter.get_user_by_id.assert_awaited_once_with("user-1")


@pytest.mark.asyncio
async def test_build_system_prompt_uses_the_workspace_organization_member_profile() -> None:
    auth_adapter = SimpleNamespace(
        get_user_by_id=AsyncMock(
            return_value=_user_record(organization="Own Co", job_title="Dev", bio="Account bio.")
        ),
        get_workspace_member_profile=AsyncMock(
            return_value={"organization": "Acme", "job_title": "CTO", "bio": None}
        ),
    )
    service = ChatService(adapter=SimpleNamespace(), auth_adapter=auth_adapter)

    prompt = await service.build_system_prompt(
        agent="aia",
        explicit_system_prompt=None,
        prior_messages=[ChatInputMessage(role="user", content="hi")],
        user_id="user-1",
        workspace_id="ws-1",
    )

    assert "Organization: Acme" in prompt
    assert "Job title: CTO" in prompt
    # No bio set by the organization: the account bio is kept.
    assert "Bio: Account bio." in prompt
    assert "Own Co" not in prompt
    auth_adapter.get_workspace_member_profile.assert_awaited_once_with("user-1", "ws-1")


@pytest.mark.asyncio
async def test_build_system_prompt_keeps_the_account_when_the_member_profile_lookup_fails() -> None:
    auth_adapter = SimpleNamespace(
        get_user_by_id=AsyncMock(return_value=_user_record(job_title="Dev")),
        get_workspace_member_profile=AsyncMock(side_effect=RuntimeError("db down")),
    )
    service = ChatService(adapter=SimpleNamespace(), auth_adapter=auth_adapter)

    prompt = await service.build_system_prompt(
        agent="aia",
        explicit_system_prompt=None,
        prior_messages=[ChatInputMessage(role="user", content="hi")],
        user_id="user-1",
        workspace_id="ws-1",
    )

    assert "Job title: Dev" in prompt


@pytest.mark.asyncio
async def test_build_system_prompt_omits_empty_user_fields() -> None:
    auth_adapter = SimpleNamespace(get_user_by_id=AsyncMock(return_value=_user_record()))
    service = ChatService(adapter=SimpleNamespace(), auth_adapter=auth_adapter)

    prompt = await service.build_system_prompt(
        agent="aia",
        explicit_system_prompt=None,
        prior_messages=[],
        user_id="user-1",
    )

    assert "Name: Alice Smith" in prompt
    assert "Email: alice@example.com" in prompt
    assert "Organization:" not in prompt
    assert "Job title:" not in prompt
    assert "Bio:" not in prompt


@pytest.mark.asyncio
async def test_build_system_prompt_skips_user_when_prior_assistant_message() -> None:
    auth_adapter = SimpleNamespace(get_user_by_id=AsyncMock())
    service = ChatService(adapter=SimpleNamespace(), auth_adapter=auth_adapter)

    prompt = await service.build_system_prompt(
        agent="aia",
        explicit_system_prompt=None,
        prior_messages=[
            ChatInputMessage(role="user", content="hi"),
            ChatInputMessage(role="assistant", content="hello"),
        ],
        user_id="user-1",
    )

    assert "Name:" not in prompt
    assert "MULTI-AGENT NOTICE" in prompt
    auth_adapter.get_user_by_id.assert_not_called()


@pytest.mark.asyncio
async def test_build_system_prompt_without_auth_adapter_returns_base() -> None:
    service = ChatService(adapter=SimpleNamespace())

    prompt = await service.build_system_prompt(
        agent="aia",
        explicit_system_prompt=None,
        prior_messages=[],
        user_id="user-1",
    )

    assert prompt == AGENT_SYSTEM_PROMPTS["aia"] + _SKILLS_HANDOFF_NOTE


@pytest.mark.asyncio
async def test_build_system_prompt_swallows_auth_errors() -> None:
    auth_adapter = SimpleNamespace(get_user_by_id=AsyncMock(side_effect=RuntimeError("db down")))
    service = ChatService(adapter=SimpleNamespace(), auth_adapter=auth_adapter)

    prompt = await service.build_system_prompt(
        agent="aia",
        explicit_system_prompt=None,
        prior_messages=[],
        user_id="user-1",
    )

    assert prompt == AGENT_SYSTEM_PROMPTS["aia"] + _SKILLS_HANDOFF_NOTE


async def _every_skill(_user_id: str, _workspace_id: str, skills: list) -> list:
    """The turn's user may use every listed skill."""
    return skills


@pytest.mark.asyncio
async def test_build_system_prompt_includes_enabled_skills_catalog() -> None:
    skill = SimpleNamespace(
        user_id="user-1",
        scope="user",
        slug="weekly-report",
        name="Weekly report",
        description="Summarize the week",
        prompt="Summarize this week's activity in bullet points.",
        enabled=True,
    )
    disabled_skill = SimpleNamespace(
        slug="disabled-one", name="Disabled", description="", prompt="x", enabled=False
    )
    list_visible = AsyncMock(return_value=[skill, disabled_skill])
    skills_service = SimpleNamespace(adapter=SimpleNamespace(list_visible=list_visible))
    service = ChatService(
        adapter=SimpleNamespace(), skills_service=skills_service, skill_access=_every_skill
    )
    prompt = await service.build_system_prompt(
        agent="aia",
        explicit_system_prompt=None,
        prior_messages=[],
        user_id="user-1",
        workspace_id="ws-1",
    )

    assert "/weekly-report" in prompt
    assert "Summarize this week's activity in bullet points." in prompt
    assert "disabled-one" not in prompt
    list_visible.assert_awaited_once_with("ws-1", "user-1")


@pytest.mark.asyncio
async def test_build_abi_injection_preamble_includes_skills_and_user_profile() -> None:
    skill = SimpleNamespace(
        user_id="user-1",
        scope="user",
        slug="human-writing",
        name="Human Writing",
        description="Write like a human",
        prompt="Avoid robotic phrasing.",
        enabled=True,
    )
    list_visible = AsyncMock(return_value=[skill])
    skills_service = SimpleNamespace(adapter=SimpleNamespace(list_visible=list_visible))
    auth_adapter = SimpleNamespace(get_user_by_id=AsyncMock(return_value=_user_record()))
    service = ChatService(
        adapter=SimpleNamespace(),
        skills_service=skills_service,
        auth_adapter=auth_adapter,
        skill_access=_every_skill,
    )
    preamble = await service.build_abi_injection_preamble(
        prior_messages=[],
        user_id="user-1",
        workspace_id="ws-1",
    )

    assert preamble is not None
    assert "/human-writing" in preamble
    assert "Avoid robotic phrasing." in preamble
    assert "Name: Alice Smith" in preamble
    list_visible.assert_awaited_once_with("ws-1", "user-1")


@pytest.mark.asyncio
async def test_build_abi_injection_preamble_keeps_skills_on_follow_up_turns() -> None:
    skill = SimpleNamespace(
        user_id="user-1",
        scope="user",
        slug="clean-typography",
        name="Clean Typography",
        description="",
        prompt="Remove em-dashes.",
        enabled=True,
    )
    list_visible = AsyncMock(return_value=[skill])
    skills_service = SimpleNamespace(adapter=SimpleNamespace(list_visible=list_visible))
    auth_adapter = SimpleNamespace(get_user_by_id=AsyncMock(return_value=_user_record()))
    service = ChatService(
        adapter=SimpleNamespace(),
        skills_service=skills_service,
        auth_adapter=auth_adapter,
        skill_access=_every_skill,
    )
    preamble = await service.build_abi_injection_preamble(
        prior_messages=[SimpleNamespace(role="assistant", content="Hello")],
        user_id="user-1",
        workspace_id="ws-1",
    )

    assert preamble is not None
    assert "/clean-typography" in preamble
    assert "MULTI-AGENT NOTICE" in preamble
    assert "Name: Alice Smith" not in preamble


@pytest.mark.asyncio
async def test_build_abi_injection_preamble_includes_open_slides_deck() -> None:
    service = ChatService(adapter=SimpleNamespace())
    preamble = await service.build_abi_injection_preamble(
        prior_messages=[SimpleNamespace(role="assistant", content="Hello")],
        user_id="user-1",
        workspace_id="ws-1",
        client_context={
            "slides": {
                "slug": "q3-br",
                "title": "Q3 BR",
                "path": "slides/q3-br/deck.html",
                "branch": "slides/q3-br",
                "mode": "preview",
            }
        },
    )
    assert preamble is not None
    assert "Open Slides presentation" in preamble
    assert "q3-br" in preamble
    assert "Do not ask which deck" in preamble
    assert "Edit HTML sections only" in preamble
    assert "buildPptx" in preamble
    assert "Plan, then write" in preamble
    assert "write_slides_sections" in preamble
    assert "web_search" in preamble
    assert "start editing immediately" not in preamble
    assert "today:" in preamble


@pytest.mark.asyncio
async def test_build_abi_injection_preamble_namespaces_deck_when_path_omitted() -> None:
    service = ChatService(adapter=SimpleNamespace())
    preamble = await service.build_abi_injection_preamble(
        prior_messages=[SimpleNamespace(role="assistant", content="Hello")],
        user_id="user-1",
        workspace_id="ws-894202a3986f",
        client_context={"slides": {"slug": "untitled-mtsg9zse"}},
    )
    assert preamble is not None
    assert "slides/ws-894202a3986f/untitled-mtsg9zse/deck.html" in preamble
    assert "slides/untitled-mtsg9zse/deck.html" not in preamble


_APPS_PANE_CONTEXT = {
    "feature": {
        "key": "apps",
        "path": "/workspace/ws-1/apps",
        "resource": {"kind": "app", "id": "acme.module:wsr", "label": "WSR"},
    }
}


@pytest.mark.asyncio
async def test_abi_preamble_carries_the_open_feature() -> None:
    service = ChatService(adapter=SimpleNamespace())
    preamble = await service.build_abi_injection_preamble(
        prior_messages=[SimpleNamespace(role="assistant", content="Hello")],
        user_id="user-1",
        workspace_id="ws-1",
        client_context=_APPS_PANE_CONTEXT,
    )
    assert preamble is not None
    assert "## Open Nexus feature" in preamble
    assert "- open_app_id: acme.module:wsr" in preamble


@pytest.mark.asyncio
async def test_system_prompt_carries_the_open_feature() -> None:
    service = ChatService(adapter=SimpleNamespace())
    prompt = await service.build_system_prompt(
        agent="aia",
        explicit_system_prompt=None,
        prior_messages=[SimpleNamespace(role="assistant", content="Hello")],
        user_id="user-1",
        workspace_id="ws-1",
        client_context=_APPS_PANE_CONTEXT,
    )
    assert "- feature: apps" in prompt


def test_render_slides_context_block_carries_selected_slide() -> None:
    block = _render_slides_context_block(
        {"slides": {"slug": "q3-br", "selected_index": 4, "slide_count": 12}},
        "ws-1",
    )
    assert "- slide_count: 12" in block
    assert "- selected_slide_index: 4 (slide 5 of 12 in the editor)" in block
    assert "Do not ask which slide" in block


def test_render_slides_context_block_accepts_string_indexes() -> None:
    block = _render_slides_context_block(
        {"slides": {"slug": "q3-br", "selected_index": "0", "slide_count": "3"}},
        "ws-1",
    )
    assert "- selected_slide_index: 0 (slide 1 of 3 in the editor)" in block


def test_render_slides_context_block_drops_out_of_range_selection() -> None:
    block = _render_slides_context_block(
        {"slides": {"slug": "q3-br", "selected_index": 9, "slide_count": 3}},
        "ws-1",
    )
    assert "- slide_count: 3" in block
    assert "- selected_slide_index:" not in block

    block = _render_slides_context_block(
        {"slides": {"slug": "q3-br", "selected_index": -1}},
        "ws-1",
    )
    assert "- selected_slide_index:" not in block
    assert "- slide_count:" not in block


def test_render_slides_context_block_omits_selection_when_absent() -> None:
    block = _render_slides_context_block({"slides": {"slug": "q3-br"}}, "ws-1")
    assert "- selected_slide_index:" not in block
    assert "- slide_count:" not in block
    assert "- slug: q3-br" in block


@pytest.mark.asyncio
async def test_build_abi_injection_preamble_includes_open_document() -> None:
    service = ChatService(adapter=SimpleNamespace())
    preamble = await service.build_abi_injection_preamble(
        prior_messages=[SimpleNamespace(role="assistant", content="Hello")],
        user_id="user-1",
        workspace_id="ws-1",
        client_context={
            "documents": {
                "slug": "q3-br",
                "title": "Q3 BR",
                "path": "documents/q3-br/document.html",
                "branch": "documents/q3-br",
                "mode": "preview",
            }
        },
    )
    assert preamble is not None
    assert "Open Documents file" in preamble
    assert "q3-br" in preamble
    assert "Do not ask which document" in preamble
    assert "Plan, then write" in preamble
    assert "fill_document_slots" in preamble
    assert "Do not call apply_document_commands on a fill turn" in preamble
    assert "Fill the open template" in preamble
    assert "Do not append after the footer" in preamble
    assert "leftover_placeholders" in preamble
    assert "list_document_sections" not in preamble
    assert "write_document_sections" not in preamble
    assert "web_search" in preamble
    assert "today:" in preamble


@pytest.mark.asyncio
async def test_build_abi_injection_preamble_namespaces_document_when_path_omitted() -> None:
    service = ChatService(adapter=SimpleNamespace())
    preamble = await service.build_abi_injection_preamble(
        prior_messages=[SimpleNamespace(role="assistant", content="Hello")],
        user_id="user-1",
        workspace_id="ws-894202a3986f",
        client_context={"documents": {"slug": "untitled-mtsg9zse"}},
    )
    assert preamble is not None
    assert "documents/ws-894202a3986f/untitled-mtsg9zse/document.html" in preamble
    assert "documents/untitled-mtsg9zse/document.html" not in preamble


def test_render_documents_context_block_asks_to_rename_when_untitled() -> None:
    block = _render_documents_context_block(
        {"documents": {"slug": "untitled-abc", "title": "Untitled document"}},
        "ws-1",
    )
    assert "rename_document first" in block
    assert "fill_document_slots" in block
    assert "Do not call apply_document_commands on a fill turn" in block


def test_render_documents_context_block_skips_rename_hint_when_named() -> None:
    block = _render_documents_context_block(
        {"documents": {"slug": "untitled-abc", "title": "Already named"}},
        "ws-1",
    )
    assert "rename_document first" not in block


def test_render_slides_context_block_asks_to_rename_when_untitled() -> None:
    block = _render_slides_context_block(
        {"slides": {"slug": "untitled-abc", "title": "Untitled presentation"}},
        "ws-1",
    )
    assert "rename_deck first" in block


def test_render_documents_context_block_carries_selected_section() -> None:
    block = _render_documents_context_block(
        {"documents": {"slug": "q3-br", "selected_index": 4, "section_count": 12}},
        "ws-1",
    )
    assert "- section_count: 12" in block
    assert "- selected_section_index: 4 (section 5 of 12 in the editor)" in block


@pytest.mark.asyncio
async def test_build_system_prompt_skips_skills_catalog_without_user() -> None:
    list_visible = AsyncMock()
    skills_service = SimpleNamespace(adapter=SimpleNamespace(list_visible=list_visible))
    service = ChatService(adapter=SimpleNamespace(), skills_service=skills_service)

    prompt = await service.build_system_prompt(
        agent="aia",
        explicit_system_prompt=None,
        prior_messages=[],
        user_id=None,
        workspace_id="ws-1",
    )

    assert prompt == AGENT_SYSTEM_PROMPTS["aia"] + _SKILLS_HANDOFF_NOTE
    list_visible.assert_not_awaited()


@pytest.mark.asyncio
async def test_build_system_prompt_swallows_skills_catalog_errors() -> None:
    list_visible = AsyncMock(side_effect=RuntimeError("db down"))
    skills_service = SimpleNamespace(adapter=SimpleNamespace(list_visible=list_visible))
    service = ChatService(adapter=SimpleNamespace(), skills_service=skills_service)
    prompt = await service.build_system_prompt(
        agent="aia",
        explicit_system_prompt=None,
        prior_messages=[],
        user_id="user-1",
        workspace_id="ws-1",
    )

    assert prompt == AGENT_SYSTEM_PROMPTS["aia"] + _SKILLS_HANDOFF_NOTE


@pytest.mark.asyncio
async def test_build_system_prompt_respects_explicit_override() -> None:
    auth_adapter = SimpleNamespace(get_user_by_id=AsyncMock(return_value=_user_record()))
    service = ChatService(adapter=SimpleNamespace(), auth_adapter=auth_adapter)

    prompt = await service.build_system_prompt(
        agent="aia",
        explicit_system_prompt="CUSTOM PROMPT",
        prior_messages=[],
        user_id="user-1",
    )

    assert prompt.startswith("CUSTOM PROMPT")
    assert "Name: Alice Smith" in prompt


@pytest.mark.asyncio
async def test_build_user_context_addendum_returns_block_on_first_turn() -> None:
    auth_adapter = SimpleNamespace(
        get_user_by_id=AsyncMock(
            return_value=_user_record(name="Bob", email="bob@example.com", job_title="PM")
        )
    )
    service = ChatService(adapter=SimpleNamespace(), auth_adapter=auth_adapter)

    addendum = await service.build_user_context_addendum(
        prior_messages=[],
        user_id="user-1",
    )

    assert "Name: Bob" in addendum
    assert "Email: bob@example.com" in addendum
    assert "Job title: PM" in addendum


@pytest.mark.asyncio
async def test_build_user_context_addendum_empty_when_prior_assistant() -> None:
    auth_adapter = SimpleNamespace(get_user_by_id=AsyncMock(return_value=_user_record()))
    service = ChatService(adapter=SimpleNamespace(), auth_adapter=auth_adapter)

    addendum = await service.build_user_context_addendum(
        prior_messages=[SimpleNamespace(role="assistant", content="hi")],
        user_id="user-1",
    )

    assert addendum == ""
    auth_adapter.get_user_by_id.assert_not_called()


@pytest.mark.asyncio
async def test_build_user_context_addendum_empty_without_auth_adapter() -> None:
    service = ChatService(adapter=SimpleNamespace(), auth_adapter=None)

    addendum = await service.build_user_context_addendum(
        prior_messages=[],
        user_id="user-1",
    )

    assert addendum == ""


@pytest.mark.asyncio
async def test_build_user_context_addendum_empty_when_lookup_fails() -> None:
    auth_adapter = SimpleNamespace(get_user_by_id=AsyncMock(side_effect=RuntimeError("db down")))
    service = ChatService(adapter=SimpleNamespace(), auth_adapter=auth_adapter)

    addendum = await service.build_user_context_addendum(
        prior_messages=[],
        user_id="user-1",
    )

    assert addendum == ""


# --- agent memory: bound to the user before an engine agent's turn -----------------------


def _own_conversation(now: datetime, user_id: str = "user-1") -> ChatConversationRecord:
    return ChatConversationRecord(
        id="conv-1",
        workspace_id="ws-1",
        user_id=user_id,
        title="Title",
        agent="aia",
        created_at=now,
        updated_at=now,
    )


@pytest.mark.asyncio
async def test_an_engine_turn_adopts_the_memory_of_the_users_conversation() -> None:
    """The engine decides from the conversation's creation time whether memory
    stored before owners is the user's: Nexus hands it over."""
    created = datetime(2026, 1, 2, 3, 4, 5)
    adopted: list[tuple[str, datetime | None]] = []
    adapter = SimpleNamespace(
        get_conversation_by_id_for_user=AsyncMock(return_value=_own_conversation(created))
    )
    service = ChatService(adapter=adapter, agent_memory=lambda *a: adopted.append(a))

    await service.adopt_agent_memory("user-1", "conv-1")

    adapter.get_conversation_by_id_for_user.assert_awaited_once_with("conv-1", "user-1")
    assert adopted == [("conv-1", created)]


@pytest.mark.asyncio
async def test_a_refusal_is_logged_and_the_turn_goes_on() -> None:
    """Someone else's thread, or a call naming nobody: the turn's own writes are
    refused with a clear message."""

    def refuse(*_args) -> None:
        raise PermissionError("someone else's")

    adapter = SimpleNamespace(
        get_conversation_by_id_for_user=AsyncMock(return_value=_own_conversation(datetime.now()))
    )
    await ChatService(adapter=adapter, agent_memory=refuse).adopt_agent_memory("user-1", "conv-1")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [TimeoutError("nats: timeout"), RuntimeError("document service down")],
)
async def test_a_memory_that_was_not_adopted_stops_the_turn(failure: Exception) -> None:
    """Run anyway, the turn's first write would claim the thread fresh and the
    user's older memory would be out of reach for good: it must not run, so a
    retry can still adopt."""

    def unreachable(*_args) -> None:
        raise failure

    adapter = SimpleNamespace(
        get_conversation_by_id_for_user=AsyncMock(return_value=_own_conversation(datetime.now()))
    )
    with pytest.raises(AgentMemoryUnavailable):
        await ChatService(adapter=adapter, agent_memory=unreachable).adopt_agent_memory(
            "user-1", "conv-1"
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("lookup", [RuntimeError("db down"), None])
async def test_a_conversation_not_found_stops_the_turn_too(lookup) -> None:
    adopted: list[tuple] = []
    found = AsyncMock(side_effect=lookup) if lookup is not None else AsyncMock(return_value=None)
    adapter = SimpleNamespace(get_conversation_by_id_for_user=found)
    with pytest.raises(AgentMemoryUnavailable):
        await ChatService(
            adapter=adapter, agent_memory=lambda *a: adopted.append(a)
        ).adopt_agent_memory("user-1", "conv-1")
    assert adopted == []


@pytest.mark.asyncio
async def test_a_completion_whose_memory_was_not_adopted_runs_no_agent(monkeypatch) -> None:
    called: list[str] = []

    async def _fake_complete_chat(*_args, **_kwargs):
        called.append("agent")
        return "answer"

    monkeypatch.setattr(
        "naas_abi.apps.nexus.apps.api.app.services.chat.service.complete_with_provider",
        _fake_complete_chat,
    )
    provider = ResolvedProvider(
        id="p1",
        name="Abi",
        type="abi",
        enabled=True,
        endpoint="inprocess://abi",
        api_key=None,
        account_id=None,
        model="Abi",
    )
    service = _completing_service(provider, [])

    def unreachable(*_args) -> None:
        raise TimeoutError("nats: timeout")

    service.agent_memory = unreachable

    result = await service.complete_chat_request(
        request=CompleteChatInput(
            message="hello",
            agent="abi",
            workspace_id="ws-1",
            messages=[ChatInputMessage(role="user", content="hello")],
        ),
        user_id="user-1",
        now=datetime.now(),
    )

    assert called == []
    assert result.provider_used == "Abi (error)"
    # Its own message, not a provider-configuration hint.
    content = result.assistant_content
    assert content == AGENT_MEMORY_UNAVAILABLE
    assert "provider configuration" not in content


@pytest.mark.asyncio
async def test_resolving_the_conversation_adopts_nothing() -> None:
    """Only a turn that runs the engine agent touches its memory, whatever the
    conversation (a client-chosen id included)."""
    now = datetime.now()
    adopted: list[tuple] = []
    adapter = SimpleNamespace(
        get_conversation_by_id_for_user=AsyncMock(return_value=_own_conversation(now)),
        update_conversation_agent=AsyncMock(),
    )
    service = ChatService(adapter=adapter, agent_memory=lambda *a: adopted.append(a))

    await service.get_or_create_conversation(
        conversation_id="conv-1",
        workspace_id="ws-1",
        user_id="user-1",
        request_message="hello",
        agent="aia",
        now=now,
    )

    assert adopted == []


def _completing_service(provider: ResolvedProvider, adopted: list) -> ChatService:
    now = datetime.now()
    adapter = SimpleNamespace(
        create_message=AsyncMock(return_value=_message("m-1", "user")),
        touch_conversation=AsyncMock(),
        get_conversation_by_id_for_user=AsyncMock(return_value=_own_conversation(now)),
    )
    service = ChatService(adapter=adapter, agent_memory=lambda *a: adopted.append(a))
    service.get_or_create_conversation = AsyncMock(return_value="conv-1")
    service.resolve_provider = AsyncMock(return_value=provider)
    service.build_provider_messages_with_agents = AsyncMock(
        return_value=[ChatInputMessage(role="user", content="hello")]
    )
    return service


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kind", "endpoint", "adopts"),
    [
        ("abi", "inprocess://abi", True),
        ("abi", "https://abi.example.com", False),
        ("openai", "https://api.openai.com/v1", False),
    ],
)
async def test_only_an_in_process_engine_turn_adopts_memory(
    monkeypatch, kind: str, endpoint: str, adopts: bool
) -> None:
    async def _fake_complete_chat(*_args, **_kwargs):
        return "answer"

    monkeypatch.setattr(
        "naas_abi.apps.nexus.apps.api.app.services.chat.service.complete_with_provider",
        _fake_complete_chat,
    )
    adopted: list[tuple] = []
    provider = ResolvedProvider(
        id="p1",
        name="P",
        type=kind,
        enabled=True,
        endpoint=endpoint,
        api_key=None,
        account_id=None,
        model="m",
    )
    service = _completing_service(provider, adopted)

    await service.complete_chat_request(
        request=CompleteChatInput(
            message="hello",
            agent="abi",
            workspace_id="ws-1",
            messages=[ChatInputMessage(role="user", content="hello")],
        ),
        user_id="user-1",
        now=datetime.now(),
    )

    assert [a[0] for a in adopted] == (["conv-1"] if adopts else [])


@pytest.mark.asyncio
async def test_by_default_the_engine_memory_adopts_as_the_requests_user(monkeypatch) -> None:
    from naas_abi.apps.nexus.apps.api.app.services.chat import service as chat_service
    from naas_abi_core.engine.call_context import (
        CallContext,
        call_subject,
        service_account,
        use_call_context,
        user,
    )

    created = datetime(2026, 1, 2)
    seen: list[tuple] = []
    monkeypatch.setattr(
        chat_service,
        "adopt_agent_thread",
        lambda thread_id, existed_at: seen.append((thread_id, existed_at, call_subject())),
    )
    adapter = SimpleNamespace(
        get_conversation_by_id_for_user=AsyncMock(return_value=_own_conversation(created))
    )
    with use_call_context(
        CallContext(principal=service_account("api"), on_behalf_of=user("user-1"))
    ):
        await ChatService(adapter=adapter).adopt_agent_memory("user-1", "conv-1")

    # In a worker thread, as the request's user.
    assert seen == [("conv-1", created, "user-1")]


@pytest.mark.asyncio
async def test_an_unreachable_memory_says_so_and_when_to_retry() -> None:
    from naas_abi_core.services.agent.thread_owners import (
        NOT_SHARED_MESSAGE,
        AgentMemoryNotShared,
    )

    def unreachable(*_args) -> None:
        raise AgentMemoryNotShared()

    adapter = SimpleNamespace(
        get_conversation_by_id_for_user=AsyncMock(return_value=_own_conversation(datetime.now()))
    )
    with pytest.raises(AgentMemoryUnavailable) as stopped:
        await ChatService(adapter=adapter, agent_memory=unreachable).adopt_agent_memory(
            "user-1", "conv-1"
        )
    assert str(stopped.value) == NOT_SHARED_MESSAGE


@pytest.mark.asyncio
async def test_complete_chat_request_keeps_to_the_workspaces_models(monkeypatch) -> None:
    """In a workspace limited to some models (``iam/workspace_models``): an agent with a
    provider of its own on another model is refused, an in-process agent's picked model
    runs on the workspace's default."""
    from naas_abi.apps.nexus.apps.api.app.services.iam import workspace_models
    from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_models import WorkspaceModels

    async def only_qwen(workspace_id):
        return WorkspaceModels(frozenset({"qwen-3.8"}), "qwen-3.8")

    monkeypatch.setattr(workspace_models, "models_in_workspace", only_qwen)
    now = datetime.now()
    captured: dict = {}

    async def _fake_complete_chat(
        messages, config, system_prompt, thread_id=None, injection_preamble=None, workspace_id=None
    ):
        captured["llm_model"] = config.llm_model
        return "answer"

    monkeypatch.setattr(
        "naas_abi.apps.nexus.apps.api.app.services.chat.service.complete_with_provider",
        _fake_complete_chat,
    )

    async def turn(provider: ResolvedProvider, llm_model: str | None):
        adapter = SimpleNamespace(
            get_conversation_by_id_for_user=AsyncMock(return_value=_conversation(now)),
            create_message=AsyncMock(),
            touch_conversation=AsyncMock(),
        )
        # The engine agent's memory is adopted first (#904): nothing to adopt here.
        service = ChatService(adapter=adapter, agent_memory=lambda *a: None)
        service.get_or_create_conversation = AsyncMock(return_value="conv-1")
        service.resolve_provider = AsyncMock(return_value=provider)
        service.build_provider_messages_with_agents = AsyncMock(
            return_value=[ChatInputMessage(role="user", content="hello")]
        )
        return await service.complete_chat_request(
            request=CompleteChatInput(
                message="hello",
                agent="aia",
                workspace_id="ws-1",
                messages=[ChatInputMessage(role="user", content="hello")],
            ),
            user_id="user-1",
            now=now,
        )

    own = ResolvedProvider(
        id="p1",
        name="OpenAI",
        type="openai",
        enabled=True,
        endpoint="https://api.openai.com/v1",
        api_key="k",
        account_id=None,
        model="gpt-4o-mini",
    )
    refused = await turn(own, None)
    assert refused.provider_used == "OpenAI (refused)"
    assert "not offered in this workspace" in refused.assistant_content
    assert "llm_model" not in captured
    inprocess = ResolvedProvider(
        id="p2",
        name="Abi",
        type="abi",
        enabled=True,
        endpoint="inprocess://abi",
        api_key=None,
        account_id=None,
        model="Abi",
        llm_model="gpt-x",
    )
    done = await turn(inprocess, None)
    assert done.assistant_content == "answer" and captured["llm_model"] == "qwen-3.8"

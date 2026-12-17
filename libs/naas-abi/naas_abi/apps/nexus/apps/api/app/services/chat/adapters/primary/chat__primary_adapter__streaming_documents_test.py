"""Call-site coverage for the sections model override in the streaming adapter.

The policy unit tests in ``documents/policy_test.py`` already pass, so they cannot
catch the adapter handing the policy too few arguments. These tests drive
``stream_chat_response`` end to end with fakes and assert on the model that
actually reaches the provider, which is the only thing the user experiences.
"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager, contextmanager
from types import SimpleNamespace
from typing import Any

import pytest
from naas_abi.agents.documents import configured_documents_model
from naas_abi.apps.nexus.apps.api.app.services.chat.adapters.primary import (
    chat__primary_adapter__streaming as streaming,
)
from naas_abi.apps.nexus.apps.api.app.services.chat.adapters.primary.chat__primary_adapter__schemas import (
    ChatRequest,
)
from naas_abi.apps.nexus.apps.api.app.services.chat.service import AgentMemoryUnavailable
from naas_abi_core.services.agent.context import (
    documents_active_slug,
    documents_creation_intent,
    documents_research_queries,
    documents_research_required,
)

WEAK_MODEL = "gpt-4.1-mini"


@pytest.fixture(autouse=True)
def _reset_sections_context():
    tokens = [
        (documents_active_slug, documents_active_slug.set("")),
        (documents_creation_intent, documents_creation_intent.set(False)),
        (documents_research_required, documents_research_required.set(False)),
        (documents_research_queries, documents_research_queries.set(None)),
    ]
    yield
    for var, token in tokens:
        var.reset(token)


class _Capture:
    """Records what the adapter handed the provider for this turn."""

    def __init__(self) -> None:
        self.llm_model: str | None = None
        self.metadata: dict[str, Any] | None = None
        self.frames: list[dict[str, Any]] = []
        # The (user, conversation) whose agent memory the turn adopted first.
        self.adopted: list[tuple[str, str]] = []
        # Set to make the adoption fail, as an unreachable memory service would.
        self.memory_unavailable = False


def _install_fakes(monkeypatch: pytest.MonkeyPatch, capture: _Capture) -> None:
    provider = SimpleNamespace(
        id="p1",
        name="Abi",
        type="abi",
        enabled=True,
        endpoint=None,
        api_key=None,
        account_id=None,
        model="abi",
        llm_model=WEAK_MODEL,
    )

    async def fake_resolve_provider(*_args: Any, **_kwargs: Any):
        return provider

    @asynccontextmanager
    async def fake_session():
        db = SimpleNamespace()

        async def _noop() -> None:
            return None

        db.commit = _noop
        db.rollback = _noop
        yield db

    class _FakeChat:
        def _inject_chat_vector_context(self, provider_messages, **_kwargs):
            return provider_messages, []

        async def apply_skill_invocation(self, provider_messages, **_kwargs):
            return provider_messages

        async def build_system_prompt(self, **_kwargs) -> str:
            return "system"

        async def build_abi_injection_preamble(self, **_kwargs) -> None:
            return None

        async def get_conversation_for_user(self, **_kwargs):
            return None

        async def create_streaming_message_pair(self, **_kwargs):
            return None, "assistant-msg-1"

        async def adopt_agent_memory(self, user_id: str, conversation_id: str) -> None:
            if capture.memory_unavailable:
                raise AgentMemoryUnavailable("This conversation's memory could not be loaded.")
            capture.adopted.append((user_id, conversation_id))

    @contextmanager
    def fake_bind_registry(_db):
        yield SimpleNamespace(chat=_FakeChat())

    async def fake_get_or_create_conversation(**_kwargs) -> str:
        return "conv-1"

    async def fake_build_provider_messages(**_kwargs) -> list[Any]:
        return []

    async def fake_persist_stream_content(**_kwargs) -> None:
        return None

    async def fake_persist_stream_metadata(**_kwargs) -> None:
        capture.metadata = _kwargs.get("metadata")

    async def fake_stream_with_abi_inprocess(_messages, config, **_kwargs):
        capture.llm_model = config.llm_model
        yield "ok"

    monkeypatch.setattr(streaming, "resolve_provider", fake_resolve_provider)
    monkeypatch.setattr(streaming, "AsyncSessionLocal", fake_session)
    monkeypatch.setattr(streaming, "bind_registry", fake_bind_registry)
    monkeypatch.setattr(streaming, "get_or_create_conversation", fake_get_or_create_conversation)
    monkeypatch.setattr(
        streaming, "build_provider_messages_with_agents", fake_build_provider_messages
    )
    monkeypatch.setattr(streaming, "persist_stream_content", fake_persist_stream_content)
    monkeypatch.setattr(streaming, "persist_stream_metadata", fake_persist_stream_metadata)
    monkeypatch.setattr(streaming, "stream_with_abi_inprocess", fake_stream_with_abi_inprocess)


async def _run_turn(
    monkeypatch: pytest.MonkeyPatch,
    message: str,
    context: dict[str, Any] | None = None,
    capture: _Capture | None = None,
) -> _Capture:
    capture = capture or _Capture()
    _install_fakes(monkeypatch, capture)
    request = ChatRequest(
        conversation_id="conv-1",
        workspace_id=None,
        message=message,
        agent="abi",
        llm_model=WEAK_MODEL,
        context=context,
    )
    response = await streaming.stream_chat_response(
        request=request,
        current_user=SimpleNamespace(id="user-1", name=None, email=None),
    )
    async for chunk in response.body_iterator:
        text = chunk.decode() if isinstance(chunk, bytes) else str(chunk)
        for line in text.splitlines():
            if not line.startswith("data: "):
                continue
            payload = line[len("data: ") :].strip()
            if payload == "[DONE]":
                continue
            try:
                parsed = json.loads(payload)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                capture.frames.append(parsed)
    return capture


@pytest.mark.asyncio
async def test_french_document_request_from_main_chat_upgrades_the_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The turn that writes the whole document must not run on a mini model.

    Creating a document from the main chat is a supported flow, so no document is open
    yet and ``client_context`` carries no slug. The user brief is the only
    signal available, and the adapter has to pass it to the policy.
    """
    capture = await _run_turn(
        monkeypatch,
        "Fais-moi une document sur la souveraineté numérique européenne",
    )
    assert capture.llm_model == configured_documents_model()


@pytest.mark.asyncio
async def test_english_document_request_from_main_chat_upgrades_the_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    capture = await _run_turn(
        monkeypatch,
        "create a document on the latest developments in EU chip policy",
    )
    assert capture.llm_model == configured_documents_model()


@pytest.mark.asyncio
async def test_open_document_still_upgrades_the_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    capture = await _run_turn(
        monkeypatch,
        "ajoute une section sur les risques",
        context={"documents": {"slug": "souverainete-numerique"}},
    )
    assert capture.llm_model == configured_documents_model()


@pytest.mark.asyncio
async def test_persisted_metadata_reports_the_model_actually_used(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The chat footer renders this field, so it must not echo the request.

    Persisting the incoming selection makes the UI claim GPT-4.1 Mini while the
    document is really being written by the sections model, which is how the
    downgrade stayed invisible.
    """
    capture = await _run_turn(
        monkeypatch,
        "Fais-moi un document sur la situation au Sahel",
    )
    assert capture.metadata is not None
    assert capture.metadata["llm_model"] == configured_documents_model()


@pytest.mark.asyncio
async def test_opening_frame_announces_the_model_to_the_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The client cannot know the model was upgraded unless we tell it.

    The chat footer renders the model from client state, and the client also
    PATCHes it back onto the message. Without the model on the opening frame it
    reports the mini model it selected and overwrites what the server stored,
    which is what made a working upgrade still look like a downgrade.
    """
    capture = await _run_turn(
        monkeypatch,
        "Fais-moi un document sur la souverainet\u00e9 num\u00e9rique",
    )
    assert capture.frames, "expected at least the opening frame"
    opening = capture.frames[0]
    assert opening.get("assistant_message_id") == "assistant-msg-1"
    assert opening.get("llm_model") == configured_documents_model()


@pytest.mark.asyncio
async def test_ordinary_question_keeps_the_selected_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Guard against over-triggering: a plain chat turn must be left alone."""
    capture = await _run_turn(monkeypatch, "combien font 2 + 2 ?")
    assert capture.llm_model == WEAK_MODEL


@pytest.mark.asyncio
async def test_an_in_process_turn_binds_the_agent_memory_to_its_user_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#909: the engine agent reads the conversation's memory, so the turn
    hands it to the user (or claims it fresh) before the agent runs."""
    capture = await _run_turn(monkeypatch, "hello")
    assert capture.adopted == [("user-1", "conv-1")]


@pytest.mark.asyncio
async def test_a_turn_whose_memory_was_not_adopted_does_not_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#909: run anyway, its first write would set the user's older memory
    aside for good. The request answers 503; a retry adopts it."""
    from fastapi import HTTPException

    capture = _Capture()
    capture.memory_unavailable = True
    with pytest.raises(HTTPException) as refused:
        await _run_turn(monkeypatch, "hello", capture=capture)
    assert refused.value.status_code == 503
    assert capture.llm_model is None  # the agent never ran

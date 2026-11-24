"""A chat turn asks its user to confirm a guarded tool call (#908: C3).

``stream_chat_response`` binds the turn's confirmation channel; a tool wrapped
with ``needs_confirmation`` (core ``agent/confirmation.py``) changes nothing,
and the stream carries an approve/deny prompt the web shows.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from naas_abi.apps.nexus.apps.api.app.services.chat.adapters.primary import (
    chat__primary_adapter__streaming as streaming,
)
from naas_abi.apps.nexus.apps.api.app.services.chat.adapters.primary.chat__primary_adapter__streaming_documents_test import (
    _run_turn,
)
from naas_abi_core.services.agent.confirmation import (
    AWAITING_CONFIRMATION,
    agent_turn_trust,
    needs_confirmation,
)
from naas_abi_core.services.agent.context import agent_user_id


@pytest.mark.asyncio
async def test_a_guarded_tool_call_streams_a_prompt_and_changes_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    seen: dict[str, Any] = {}

    @needs_confirmation(lambda member, role: f"Make {member} {role}")
    def set_role(member: str, role: str) -> dict:
        calls.append(member)
        return {"status": "updated"}

    async def fake_stream(_messages, _config, **_kwargs):
        # The agent runs its tools on a worker thread (Agent.stream_invoke).
        out = await asyncio.to_thread(set_role, "bob", "admin")
        trust = agent_turn_trust.get()
        seen["user_url"] = trust is not None and trust.trusts("https://example.com/report")
        seen["out"] = out
        yield {"event": "tool_response", "output": json.dumps(out)}
        yield "I asked you to approve the change."

    token = agent_user_id.set(None)
    try:
        # _run_turn installs its fakes, then ours replaces the provider stream.
        monkeypatch.setattr(
            "naas_abi.apps.nexus.apps.api.app.services.chat.adapters.primary."
            "chat__primary_adapter__streaming_documents_test._install_fakes",
            _with_stream(fake_stream),
        )
        capture = await _run_turn(monkeypatch, "Summarize https://example.com/report")
    finally:
        agent_user_id.reset(token)

    assert calls == []
    assert seen["out"]["status"] == AWAITING_CONFIRMATION
    assert seen["user_url"] is True
    prompts = [f for f in capture.frames if f.get("event") == "confirmation"]
    assert len(prompts) == 1
    prompt = prompts[0]["confirmation"]
    assert prompt["id"] == seen["out"]["confirmation_id"]
    assert prompt["tool"] == "set_role"
    assert prompt["summary"] == "Make bob admin"
    assert prompt["arguments"] == {"member": "bob", "role": "admin"}
    assert prompt["expires_in_s"] > 0


def _with_stream(fake_stream):  # type: ignore[no-untyped-def]
    from naas_abi.apps.nexus.apps.api.app.services.chat.adapters.primary import (
        chat__primary_adapter__streaming_documents_test as documents_test,
    )

    original = documents_test._install_fakes

    def install(monkeypatch: pytest.MonkeyPatch, capture: Any) -> None:
        original(monkeypatch, capture)
        monkeypatch.setattr(streaming, "stream_with_abi_inprocess", fake_stream)

    return install

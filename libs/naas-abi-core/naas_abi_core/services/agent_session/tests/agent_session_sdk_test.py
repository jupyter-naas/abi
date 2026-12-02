"""A remote module drives a session through the SDK (``services.agent_session``),
over NATS, with the fake ACP agent: start, prompt, answer a permission, and
follow the events, from the start and from a ``seq``."""

from __future__ import annotations

import asyncio
from contextlib import aclosing

from naas_abi_sdk.call_context import inside
from naas_abi_sdk.client import ABIClient
from naas_abi_sdk.module import ModuleDependencies, ServicesProxy

from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.services.agent_session.tests.nats_support import (
    Served,
    workspace_container,
)
from naas_abi_core.services.agent_session.tests.support import build
from naas_abi_core.services.iam.tests.authorization_contract import nats_server

MODULE = "sessions-module"


async def _until_turn_end(sessions, session_id, turn_id, after_seq, on_event=None):
    seen = []
    async with aclosing(sessions.follow(session_id, after_seq=after_seq)) as events:
        async for event in events:
            seen.append(event)
            if on_event is not None:
                await on_event(event)
            if event.kind == "turn_end" and event.data["turn_id"] == turn_id:
                return seen
    raise AssertionError("The follow ended before the turn")


async def _drive(url: str) -> None:
    client = ABIClient(url, TEST_TOKENS.token(MODULE))
    sessions = ServicesProxy(
        client, ModuleDependencies(services=("agent_session",)), MODULE
    ).agent_session
    try:
        with inside(workspace_container("ws-1")):
            session = await sessions.start(workspace_id="ws-1", profile_id="fake")
        assert session.state == "starting" and session.owner == MODULE
        for _ in range(300):
            if (await sessions.get(session.id)).state == "idle":
                break
            await asyncio.sleep(0.05)
        turn = await sessions.prompt(session.id, "text permission")

        async def answer(event):
            if event.kind == "permission":
                await sessions.answer(
                    session.id, event.data["request_id"], option_id="allow"
                )

        seen = await _until_turn_end(sessions, session.id, turn, 0, answer)
        kinds = [e.kind for e in seen]
        assert "permission" in kinds and "permission_answer" in kinds
        assert [e.seq for e in seen] == list(range(1, len(seen) + 1))
        assert seen[-1].data["stop_reason"] == "end_turn"

        # From a seq in the middle of the turn: the same events, no more.
        middle = seen[len(seen) // 2].seq
        again = await _until_turn_end(sessions, session.id, turn, middle)
        assert [e.seq for e in again] == [e.seq for e in seen if e.seq > middle]
        stored = await sessions.events(session.id, limit=1000)
        assert [e.seq for e in stored][: len(seen)] == [e.seq for e in seen]

        page = await sessions.list(workspace_id="ws-1")
        assert [s.id for s in page.items] == [session.id]
        closed = await sessions.close(session.id)
        assert closed.state == "closed"
    finally:
        await client.close()


def test_a_module_starts_prompts_answers_and_follows_through_the_sdk(tmp_path):
    with nats_server() as url:
        service = build(tmp_path)
        service.start_runner("engine-1")
        served = Served(service, url)
        try:
            asyncio.run(_drive(url))
        finally:
            served.stop()
            service.stop_runner()

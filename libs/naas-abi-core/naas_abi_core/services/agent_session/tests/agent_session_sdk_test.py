"""A remote module drives a session through the SDK (``services.agent_session``),
over NATS, with the fake ACP agent: start, prompt, answer a permission, follow
the events, from the start and from a ``seq``, and add a file that a prompt
links to."""

from __future__ import annotations

import asyncio
import hashlib
from contextlib import aclosing

import pytest
from naas_abi_sdk.call_context import inside
from naas_abi_sdk.client import ABIClient
from naas_abi_sdk.module import ModuleDependencies, ServicesProxy
from naas_abi_sdk.services.agent_session import TerminalEnded, TerminalStatus
from naas_abi_sdk.transport import RPCError

from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.services.agent_session.AgentSessionPorts import Profile
from naas_abi_core.services.agent_session.ProfileService import ProfileCatalog
from naas_abi_core.services.agent_session.tests.nats_support import (
    Served,
    workspace_container,
)
from naas_abi_core.services.agent_session.tests.support import (
    build,
    program_of,
    spec_of,
)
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

        # A file in the sandbox; a prompt links to it and the agent reads it.
        data = bytes(range(256)) * 4096
        link = await sessions.add_file(
            session.id,
            name="notes 1.bin",
            data=data,
            content_type="application/octet-stream",
        )
        assert link["type"] == "resource_link" and link["name"] == "notes-1.bin"
        assert link["size"] == len(data) and link["uri"].startswith("file:///")
        turn = await sessions.prompt(
            session.id, [{"type": "text", "text": "files"}, link]
        )
        seen = await _until_turn_end(sessions, session.id, turn, seen[-1].seq)
        said = "".join(e.data["text"] for e in seen if e.kind == "text")
        assert said == f"notes-1.bin {len(data)} {hashlib.sha256(data).hexdigest()}"
        message = next(e for e in seen if e.kind == "user_message")
        assert message.data["content"][1] == link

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


async def _efforts(url: str) -> None:
    client = ABIClient(url, TEST_TOKENS.token(MODULE))
    sessions = ServicesProxy(
        client, ModuleDependencies(services=("agent_session",)), MODULE
    ).agent_session
    try:
        with inside(workspace_container("ws-1")):
            session = await sessions.start(
                workspace_id="ws-1", profile_id="fake", effort="high"
            )

        async def settled(effort: str):
            for _ in range(300):
                read = await sessions.get(session.id)
                assert read.settings is not None and read.settings.effort is not None
                if read.state == "idle" and read.settings.effort.asked == effort:
                    return read.settings
                await asyncio.sleep(0.05)
            raise AssertionError(f"The effort is not {effort}")

        settings = await settled("high")
        assert settings.program == "Fake"
        assert settings.model.asked == settings.model.option == "fake-model"
        assert settings.model.used is None and settings.model.refused is False
        assert settings.effort.option == "high" and not settings.effort.refused
        await sessions.resume(session.id, effort="ultra")
        settings = await settled("ultra")
        assert settings.effort.option == "high" and settings.effort.refused
        await sessions.resume(session.id, effort="")
        assert (await settled("low")).effort.option == "low"  # the profile's own
        with inside(workspace_container("ws-1")):
            views = await sessions.list_profiles(workspace_id="ws-1")
        specs = [v.profile.spec for v in views if v.profile]
        assert [s.effort for s in specs if s] == ["low"]
    finally:
        await client.close()


def test_a_module_chooses_the_effort_and_reads_what_the_agent_works_with(tmp_path):
    profile = Profile(
        id="fake",
        command="fake-acp-agent",
        name="Fake",
        env={"FAKE_ACP_AS": "codex"},
    )
    with nats_server() as url:
        service = build(
            tmp_path,
            profiles=ProfileCatalog(
                programs=[program_of(profile)],
                builtins=[("fake", spec_of(profile, effort="low"))],
            ),
        )
        service.start_runner("engine-1")
        served = Served(service, url)
        try:
            asyncio.run(_efforts(url))
        finally:
            served.stop()
            service.stop_runner()


async def _take_over(url: str, timeout: float = 10.0) -> None:
    client = ABIClient(url, TEST_TOKENS.token(MODULE), timeout=timeout)
    sessions = ServicesProxy(
        client, ModuleDependencies(services=("agent_session",)), MODULE
    ).agent_session
    try:
        with inside(workspace_container("ws-1")):
            session = await sessions.start(
                workspace_id="ws-1", profile_id="fake-tui", prompt="hello"
            )
        for _ in range(300):
            if (await sessions.get(session.id)).state == "idle":
                break
            await asyncio.sleep(0.05)
        with inside(workspace_container("ws-1")):
            views = await sessions.list_profiles(workspace_id="ws-1")
        profiles = {v.profile.id: v.terminal for v in views if v.profile}
        assert profiles == {"fake": False, "fake-tui": True}
        taken = await sessions.take_over(session.id)
        assert taken.state == "taken_over"
        assert taken.lease is not None and taken.lease.holder == MODULE
        async with await sessions.attach_terminal(session.id, cols=100, rows=30) as tab:
            screen = bytearray()
            status = await asyncio.wait_for(tab.receive(), 10)
            assert isinstance(status, TerminalStatus)
            assert status.writer is True and status.holder == MODULE

            async def until(text: bytes) -> None:
                while text not in screen:
                    message = await asyncio.wait_for(tab.receive(), 10)
                    if isinstance(message, bytes):
                        screen.extend(message)

            await until(b"> ")
            assert await tab.send(b"/size\r")
            await until(b"30 100")
            await tab.give_back()
            while not tab.ended:
                await asyncio.wait_for(tab.receive(), 10)
            ended = await tab.receive()
            assert isinstance(ended, TerminalEnded) and ended.reason == "button"
        back = await sessions.get(session.id)
        assert back.state == "idle" and back.lease is None
    finally:
        await client.close()


def test_a_module_takes_a_session_over_through_the_sdk(tmp_path):
    from naas_abi_core.services.agent_session.tests.support import FAKE, FAKE_TUI

    with nats_server() as url:
        service = build(tmp_path, profiles=(FAKE, FAKE_TUI))
        service.start_runner("engine-1")
        served = Served(service, url)
        try:
            asyncio.run(_take_over(url))
        finally:
            served.stop()
            service.stop_runner()


def test_the_sdk_waits_for_a_slow_takeover_and_give_back(tmp_path):
    """``take_over`` and ``give_back`` have their own deadline, longer than
    the client's (here 2 s)."""
    from naas_abi_core.services.agent_session.tests.support import FAKE, FAKE_TUI

    with nats_server() as url:
        service = build(tmp_path, profiles=(FAKE, FAKE_TUI))
        service.start_runner("engine-1")
        runner = service.runner
        for name in ("_replay", "_bring_up"):
            real = getattr(runner, name)

            async def slow(*args, _real=real, **kwargs):
                await asyncio.sleep(2.5)
                return await _real(*args, **kwargs)

            setattr(runner, name, slow)
        served = Served(service, url)
        try:
            asyncio.run(_take_over(url, timeout=2.0))
        finally:
            served.stop()
            service.stop_runner()


def test_the_sdk_waits_for_a_slow_stop(tmp_path):
    """``stop`` too: the engine gives the turn its time to end first."""

    async def stop(url: str) -> str:
        client = ABIClient(url, TEST_TOKENS.token(MODULE), timeout=1.0)
        sessions = ServicesProxy(
            client, ModuleDependencies(services=("agent_session",)), MODULE
        ).agent_session
        try:
            with inside(workspace_container("ws-1")):
                session = await sessions.start(workspace_id="ws-1", profile_id="fake")
            for _ in range(300):
                if (await sessions.get(session.id)).state == "idle":
                    break
                await asyncio.sleep(0.05)
            return (await sessions.stop(session.id)).state
        finally:
            await client.close()

    with nats_server() as url:
        service = build(tmp_path)
        service.start_runner("engine-1")
        real = service.runner._cancel_and_halt

        async def slow(*args, **kwargs):
            await asyncio.sleep(1.5)
            return await real(*args, **kwargs)

        service.runner._cancel_and_halt = slow
        served = Served(service, url)
        try:
            assert asyncio.run(stop(url)) == "stopped"
        finally:
            served.stop()
            service.stop_runner()


def test_an_administrator_stops_all_agents_through_the_sdk(tmp_path):
    async def drive(url: str) -> None:
        client = ABIClient(url, TEST_TOKENS.token(MODULE))
        sessions = ServicesProxy(
            client, ModuleDependencies(services=("agent_session",)), MODULE
        ).agent_session
        try:
            with inside(workspace_container("ws-1")):
                session = await sessions.start(workspace_id="ws-1", profile_id="fake")
            for _ in range(300):
                if (await sessions.get(session.id)).state == "idle":
                    break
                await asyncio.sleep(0.05)
            [live] = await sessions.list_live(workspace_id="ws-1")
            assert (live.id, live.owner, live.title) == (session.id, MODULE, "")
            assert (await sessions.agents_stop()).stopped is False

            stop = await sessions.stop_all_agents("A leaked key")
            assert (stop.stopped, stop.reason, stop.ended) == (True, "A leaked key", 1)
            assert stop.by == MODULE and stop.at is not None
            assert await sessions.agents_stop() == stop
            assert (await sessions.get(session.id)).state == "stopped"
            assert await sessions.list_live(workspace_id="ws-1") == []
            with pytest.raises(RPCError) as refused:
                await sessions.prompt(session.id, "text")
            assert "AGENTS_STOPPED" in repr(vars(refused.value)) + str(refused.value)
        finally:
            await client.close()

    with nats_server() as url:
        service = build(tmp_path)
        service.start_runner("engine-1")
        served = Served(service, url)
        try:
            asyncio.run(drive(url))
            assert service.agents_stop().stopped
        finally:
            served.stop()
            service.stop_runner()

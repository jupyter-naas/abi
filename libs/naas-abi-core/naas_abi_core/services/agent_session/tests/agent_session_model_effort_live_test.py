"""The model and the effort of a real Claude Code session in a real OpenShell
sandbox, against its own transcript (``message.model`` and ``effort`` of its
assistant lines): the effort of the start, a typed ``/model`` and ``/effort``,
a helper agent, a resume, a takeover, and an effort that it refuses.

Skipped unless ``AGENT_EFFORT_LIVE_TEST=1``. It needs what
``agent_session_login_credential_live_test.py`` does: Docker on this host,
``OPENSHELL_LIVE_IMAGE``, and ``CLAUDE_SUBSCRIPTION_TEST_TOKEN`` (read from the
environment only). ``AGENT_LOGIN_SESSION_LIVE_PREFIX`` is the prefix of what it
makes.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from datetime import UTC, datetime
from typing import Any

import pytest

from naas_abi_core.services.agent_session.AgentSessionPorts import (
    AgentSettings,
    EventKind,
)
from naas_abi_core.services.agent_session.tests import (
    agent_session_login_credential_live_test as login_live,
)
from naas_abi_core.services.agent_session.tests.agent_session_login_credential_live_test import (
    gateway,
)

__all__ = ["gateway"]  # the fixture

pytestmark = pytest.mark.skipif(
    os.environ.get("AGENT_EFFORT_LIVE_TEST") != "1",
    reason="AGENT_EFFORT_LIVE_TEST is not 1",
)


def _say(what: str) -> None:
    print(f"[effort-live] {what}", flush=True)


def _shown(settings: AgentSettings) -> str:
    return json.dumps(settings.told(), sort_keys=True)


def test_live_the_values_are_those_of_claude_codes_transcript(
    gateway: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from naas_abi_core.engine.call_context import use_call_context
    from naas_abi_core.services.agent_session.adapters.secondary import (
        OpenShellSandboxAdapters_live_test as sandbox_live,
    )
    from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
        FakeClock,
    )
    from naas_abi_core.services.agent_session.LoginPorts import (
        ACKNOWLEDGEMENT_VERSION,
        CLAUDE_CODE_TOKEN,
    )

    monkeypatch.setattr(login_live, "MODEL", "claude-sonnet-5")
    monkeypatch.setattr(login_live, "USAGE", "static")
    clock = FakeClock(datetime.now(UTC))
    with login_live._world(gateway, clock=clock) as world:
        service = world.service

        def start(effort: str) -> str:
            with use_call_context(world.as_alice):
                session = service.start(
                    workspace_id="ws-1",
                    profile_id="claude-code",
                    credential=login.id,
                    effort=effort,
                )
            stored = login_live._wait_state(service, session.id, "idle", "failed")
            assert stored.state.value == "idle", sandbox_live._errors(
                service, session.id
            )
            return session.id

        def say(session_id: str, text: str) -> None:
            with use_call_context(world.as_alice):
                turn = service.prompt(session_id, text)
            sandbox_live._wait_turn(service, session_id, turn)
            login_live._wait_state(service, session_id, "idle")

        def now(session_id: str) -> AgentSettings:
            settings = service.store.get_session(session_id).agent_settings
            assert settings is not None
            return settings

        def transcript(session_id: str) -> tuple[str | None, str | None]:
            """The model and the effort of the main agent's last answer (its
            file is written a moment after the turn ends)."""
            stored = service.store.get_session(session_id)
            path = f"$HOME/.claude/projects/*/{stored.acp_session_id}.jsonl"
            deadline = time.monotonic() + 15
            while True:
                with use_call_context(world.as_engine):
                    out = asyncio.run(
                        login_live._out(
                            world.ce, stored.environment_id, f"cat {path}; true"
                        )
                    )
                lines = [json.loads(line) for line in out.decode().splitlines()]
                texts = [x for x in lines if x.get("type") in ("user", "assistant")]
                answers = [
                    x
                    for x in texts
                    if x["type"] == "assistant"
                    and not x.get("isSidechain")
                    and x["message"].get("model") != "<synthetic>"
                ]
                if answers and texts[-1] is answers[-1]:
                    break
                assert time.monotonic() < deadline, "no answer in the transcript"
                time.sleep(1)
            return answers[-1]["message"]["model"], answers[-1].get("effort")

        def same(session_id: str, what: str) -> None:
            settings, real = now(session_id), transcript(session_id)
            model = settings.model.value
            if model == "live-model":  # the profile's own name of it
                model = login_live.MODEL
            _say(f"{what}: {_shown(settings)}; transcript: {real}")
            assert (model, settings.effort.value) == real

        def told(session_id: str) -> int:
            events = service.store.read_events(session_id, limit=1000)
            return sum(e.kind is EventKind.AGENT_SETTINGS for e in events)

        with use_call_context(world.as_alice):
            login = service.logins.add_login(
                CLAUDE_CODE_TOKEN,
                "Live",
                world.token,
                acknowledged=ACKNOWLEDGEMENT_VERSION,
            )

        session = start("max")
        _say(f"at the start: {_shown(now(session))}")
        assert now(session).effort.option == "max" and not now(session).effort.refused
        say(session, "Reply with the single word: PONG")
        same(session, "after a turn")

        before = told(session)
        say(
            session,
            "Use the Agent tool to start one general-purpose subagent with model "
            "haiku. Its prompt: run the Bash command `echo sub`, then answer done. "
            "After it ends, say finished.",
        )
        same(session, "after a helper agent")
        assert told(session) == before

        say(session, "/effort low")
        say(session, "/model haiku")
        _say(f"typed, before an answer: {_shown(now(session))}")
        say(session, "Reply with the single word: PONG")
        same(session, "after typed /effort low and /model haiku")
        assert now(session).effort.value == "low" and told(session) > before

        clock.advance(login_live.START_SECONDS * 10)
        service.runner.check_idle()
        login_live._wait_state(service, session, "stopped")
        with use_call_context(world.as_alice):
            service.resume(session)
        login_live._wait_state(service, session, "idle", "failed")
        _say(f"resumed: {_shown(now(session))}")
        assert now(session).effort.option == "max"
        assert now(session).model.used is None
        say(session, "Reply with the single word: PONG")
        same(session, "after a turn of the resumed session")

        with use_call_context(world.as_alice):
            service.take_over(session)
        taken = now(session)
        _say(f"taken over: {_shown(taken)}")
        assert taken.model.value is None and taken.effort.value is None
        with use_call_context(world.as_alice):
            service.give_back(session)
        login_live._wait_state(service, session, "idle", "failed")
        assert now(session).effort.option == "max"
        say(session, "Reply with the single word: PONG")
        same(session, "after a give-back")

        refused = start("ultra")
        _say(f"a level that it refuses: {_shown(now(refused))}")
        assert now(refused).effort.refused
        say(refused, "Reply with the single word: PONG")
        same(refused, "after a turn")
        assert now(refused).effort.refused

        for session_id in (session, refused):
            texts = repr(service.store.read_events(session_id, limit=1000))
            assert ("abi-effort" in texts, world.token in texts) == (False, False)
            with use_call_context(world.as_alice):
                service.close(session_id)

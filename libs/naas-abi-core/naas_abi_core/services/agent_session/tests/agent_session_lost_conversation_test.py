"""A resume whose conversation is gone: ``error`` code ``conversation_lost``.

The sandbox that held the conversation was removed (``replaced``: ``ensure``
made a new one, with another creation time), or the conversation alone is gone
(``kept``: the files may still be there). The service deletes nothing in either
case, and every other failure of a resume keeps its code.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from acp import RequestError

from naas_abi_core.services.agent_session.adapters.secondary.AgentTransportInMemoryAdapter import (
    AgentTransportInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.session_codec import (
    session_from_data,
    session_to_data,
)
from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
    FakeClock,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    EventKind,
    Session,
    SessionState,
    TakeoverUnsupportedError,
)
from naas_abi_core.services.agent_session.AgentSessionRunner import (
    _conversation_gone,
)
from naas_abi_core.services.agent_session.tests.support import (
    FAKE,
    FAKE_TUI,
    Sandboxes,
    build,
    of_kind,
    wait_for,
    wait_state,
    wait_turn_end,
)

FIRST = Sandboxes.FIRST
SECOND = "2026-12-28T11:00:00+00:00"


@pytest.fixture
def world(tmp_path: Path):
    sandboxes = Sandboxes()
    clock = FakeClock()
    transport = AgentTransportInMemoryAdapter(state_root=str(tmp_path / "agents"))
    service = build(
        tmp_path,
        clock=clock,
        sandboxes=sandboxes,
        transport=transport,
        profiles=(
            FAKE,
            FAKE_TUI,
            *(
                replace(FAKE, id=name, env={**FAKE.env, "FAKE_ACP_LOAD_ERROR": name})
                for name in ("codex", "opencode", "opencode-broken")
            ),
        ),
    )
    service.start_runner("engine-1")
    yield SimpleNamespace(
        service=service, sandboxes=sandboxes, clock=clock, root=tmp_path / "agents"
    )
    service.stop_runner()


def stopped(world: Any, profile: str = "fake") -> Session:
    """A session with one turn, stopped when idle."""
    service = world.service
    session = service.start(workspace_id="ws-1", profile_id=profile, prompt="hello")
    turn = wait_for(lambda: of_kind(service, session.id, EventKind.TURN_START))
    wait_turn_end(service, session.id, turn[0].data["turn_id"])
    idle_stop(world, session.id)
    return service.store.get_session(session.id)


def idle_stop(world: Any, session_id: str) -> None:
    wait_state(world.service, session_id, "idle")
    world.clock.advance(1801)
    assert world.service.runner.check_idle() == [session_id]
    wait_state(world.service, session_id, "stopped")


def forget(world: Any, session: Session) -> None:
    """The agent's record of the conversation goes."""
    (
        world.root
        / session.owner
        / session.id
        / "sessions"
        / f"{session.acp_session_id}.jsonl"
    ).unlink()


def failed_resume(world: Any, session: Session) -> dict[str, Any]:
    """The ``error`` event of a resume that fails."""
    service = world.service
    before = len(of_kind(service, session.id, EventKind.ERROR))
    service.resume(session.id)
    wait_for(lambda: len(of_kind(service, session.id, EventKind.ERROR)) > before)
    wait_state(service, session.id, "stopped")
    return of_kind(service, session.id, EventKind.ERROR)[-1].data


def test_a_removed_sandbox_gives_conversation_lost_and_replaced(world):
    session = stopped(world)
    assert session.sandbox_created_at == FIRST
    world.sandboxes.lose(session, SECOND)
    forget(world, session)

    error = failed_resume(world, session)

    assert (error["code"], error["sandbox"]) == ("conversation_lost", "replaced")
    assert "not found" in error["message"].lower()
    left = world.service.store.get_session(session.id)
    # Stopped, never failed: nothing is deleted, and the time is still the one
    # of the sandbox that held the conversation.
    assert (left.state, left.sandbox_created_at) == (SessionState.STOPPED, FIRST)
    assert world.sandboxes.deleted == []
    # So a second resume says the same.
    assert failed_resume(world, session)["sandbox"] == "replaced"


@pytest.mark.parametrize("case", ["same", "no record", "no time"])
def test_a_sandbox_not_known_to_be_another_is_kept(world, case):
    session = stopped(world)
    if case == "no record":  # a session stored before the time was recorded
        data = session_to_data(session)
        del data["sandbox_created_at"]
        session = world.service.store.put_session(
            session_from_data(data, session.version)
        )
        assert session.sandbox_created_at is None
        world.sandboxes.lose(session, SECOND)
    if case == "no time":
        world.sandboxes.lose(session, None)
    forget(world, session)

    error = failed_resume(world, session)

    assert (error["code"], error["sandbox"]) == ("conversation_lost", "kept")
    assert world.sandboxes.deleted == []


@pytest.mark.parametrize("agent", ["codex", "opencode"])
def test_the_answers_of_the_other_agents_are_a_loss_too(world, agent):
    """Neither gives ACP's code: Codex names the missing thread, and OpenCode's
    own list of its sessions shows that it is not there."""
    session = stopped(world, agent)
    forget(world, session)

    error = failed_resume(world, session)

    assert (error["code"], error["sandbox"]) == ("conversation_lost", "kept")


def test_a_session_store_the_agent_cannot_read_is_no_loss(world):
    """OpenCode gives the same answer for it as for a missing session, and its
    list fails too: nothing says that the conversation is gone."""
    session = stopped(world, "opencode-broken")

    assert failed_resume(world, session)["code"] == "resume_failed"


@pytest.mark.parametrize(
    ("listed", "more", "gone"),
    [
        (["other"], None, True),
        ([], None, True),
        (["other", "mine"], None, False),  # it has it: the load failed otherwise
        (["other"], "2", False),  # another page can hold it
    ],
)
def test_only_a_whole_list_without_the_session_says_it_is_gone(listed, more, gone):
    class Client:
        async def list_sessions(self, cwd: str) -> Any:
            sessions = [SimpleNamespace(session_id=i) for i in listed]
            return SimpleNamespace(sessions=sessions, next_cursor=more)

    def says(client: Any, *error: Any) -> bool:
        return asyncio.run(
            _conversation_gone(client, RequestError(*error), "mine", "/w")
        )

    failed = (-32603, "OpenCode service failure", {"service": "session"})
    assert says(Client(), *failed) is gone
    # Any other error asks nothing, and is no loss.
    assert says(None, -32603, "Internal error", {"details": "it broke"}) is False
    assert says(None, -32000, "Authentication required") is False


def test_every_other_failure_of_a_resume_keeps_its_code(world):
    session = stopped(world)
    world.sandboxes.fail = RuntimeError("the gateway does not answer")

    error = failed_resume(world, session)

    assert (error["code"], "sandbox" in error) == ("resume_failed", False)
    # The gateway is back: the same conversation continues.
    world.sandboxes.fail = None
    world.service.resume(session.id)
    wait_state(world.service, session.id, "idle")
    assert (
        world.service.store.get_session(session.id).acp_session_id
        == session.acp_session_id
    )


def test_each_start_that_works_records_the_sandbox_it_runs_in(world):
    """A sandbox made again whose agent still has its conversation (a volume
    that outlives it): the time moves on with the agent, not before it."""
    session = stopped(world)
    world.sandboxes.lose(session, SECOND)

    world.service.resume(session.id)

    wait_state(world.service, session.id, "idle")
    assert world.service.store.get_session(session.id).sandbox_created_at == SECOND


def test_a_terminal_takeover_records_the_time_and_keeps_its_own_code(world):
    session = stopped(world, "fake-tui")
    world.sandboxes.lose(session, SECOND)
    world.service.take_over(session.id)
    assert world.service.store.get_session(session.id).sandbox_created_at == SECOND
    world.service.give_back(session.id)
    idle_stop(world, session.id)

    session = world.service.store.get_session(session.id)
    world.sandboxes.lose(session, FIRST)
    forget(world, session)
    with pytest.raises(TakeoverUnsupportedError):
        world.service.take_over(session.id)

    wait_state(world.service, session.id, "stopped")
    errors = of_kind(world.service, session.id, EventKind.ERROR)
    assert errors[-1].data["code"] == "takeover_failed"
    # The next resume names the loss.
    error = failed_resume(world, session)
    assert (error["code"], error["sandbox"]) == ("conversation_lost", "replaced")

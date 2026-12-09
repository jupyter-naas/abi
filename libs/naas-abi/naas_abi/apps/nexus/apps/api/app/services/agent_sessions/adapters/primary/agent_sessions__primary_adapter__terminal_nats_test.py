"""Done when: a user takes over an agent's terminal and gives it back, in the same
session, through the Nexus routes and the terminal's WebSocket.

The routes run on a client engine, which reaches the serving engine's sessions over
a local ``nats-server`` (the ``agent_session`` NATS client: its ``attach_terminal``
moves the tab's frames on stream inboxes). The serving engine runs the fake ACP
agent and its fake TUI. Needs ``nats-server`` on ``PATH``.
"""

from __future__ import annotations

import pytest
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary import (
    agent_sessions__primary_adapter__FastAPI as routes,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary import (
    agent_sessions__primary_adapter__terminal as terminal,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary.agent_sessions__primary_adapter__FastAPI_nats_test import (  # noqa: E501, F401 - the fixture
    over_nats,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.testing import (
    MARKER,
    FakeClock,
    TerminalClient,
    captured_logs,
    lines_with_marker,
    refused_status,
    wait_for,
)
from naas_abi_core.services.agent_session.adapters.secondary.AgentSessionSecondaryAdapterNATSClient import (  # noqa: E501
    AgentSessionSecondaryAdapterNATSClient,
)
from websockets.exceptions import InvalidStatus

pytestmark = [pytest.mark.usefixtures("engine_iam"), pytest.mark.integration]

PREFIX = "/api/agent-sessions"


def _events(client, sid: str) -> list[dict]:
    return client.get(f"{PREFIX}/{sid}/events?limit=500").json()["items"]


def _state(client, sid: str) -> str:
    return client.get(f"{PREFIX}/{sid}").json()["state"]


def _turn_end(client, sid: str, turn: str) -> dict:
    return wait_for(
        lambda: next(
            (
                e
                for e in _events(client, sid)
                if e["kind"] == "turn_end" and e["data"]["turn_id"] == turn
            ),
            None,
        ),
        what=f"the end of turn {turn}",
    )


def test_a_user_takes_over_the_terminal_and_gives_it_back_over_nats(over_nats):  # noqa: F811
    nexus, service, server = over_nats
    # The routes' service is the client engine's NATS client.
    routes_service = server.app.dependency_overrides[routes.get_agent_session_service]()
    assert isinstance(routes_service, AgentSessionSecondaryAdapterNATSClient)
    alice = server.client("alice")

    # Start a session; its first prompt.
    started = alice.post(
        PREFIX, json={"workspace_id": "ws-1", "profile_id": "fake-tui", "prompt": "hello"}
    )
    assert started.status_code == 201, started.text
    sid = started.json()["id"]
    first = wait_for(
        lambda: next((e for e in _events(alice, sid) if e["kind"] == "turn_start"), None),
        what="the first turn",
    )["data"]["turn_id"]
    assert _turn_end(alice, sid, first)["data"]["stop_reason"] == "end_turn"
    wait_for(lambda: _state(alice, sid) == "idle", what="idle")
    acp_session = service.get(sid).acp_session_id
    assert acp_session

    # Take over during a turn: refused without cancel_turn, then the turn is cancelled.
    turn = alice.post(f"{PREFIX}/{sid}/prompt", json={"content": "wait"}).json()["turn_id"]
    wait_for(lambda: _state(alice, sid) == "running", what="running")
    refused = alice.post(f"{PREFIX}/{sid}/takeover", json={})
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "TURN_RUNNING"
    taken = alice.post(f"{PREFIX}/{sid}/takeover", json={"cancel_turn": True})
    assert taken.status_code == 200, taken.text
    assert taken.json()["state"] == "taken_over"
    assert _turn_end(alice, sid, turn)["data"]["stop_reason"] == "cancelled"

    # Another user, and a page of another site, get no terminal.
    with pytest.raises(InvalidStatus) as other:
        TerminalClient.open(server, sid, user="bob")
    assert refused_status(other.value)[0] == 404
    with pytest.raises(InvalidStatus) as elsewhere:
        TerminalClient.open(server, sid, origin="https://evil.example.test")
    assert refused_status(elsewhere.value)[0] == 403

    # A prompt typed in the TUI, over the WebSocket; a marker both ways.
    with captured_logs() as captured:
        with TerminalClient.open(server, sid, cols=100, rows=30) as tab:
            status = tab.until_status(writer=True)
            assert status["state"] == "taken_over"
            tab.until("> ")
            tab.send_bytes(f"/echo {MARKER}\r".encode())
            tab.until(f"{MARKER}\r\n> ")
            tab.send_bytes(b"/size\r")
            tab.until("30 100")
            tab.send_bytes(b"text\r")
            tab.until("Hello from the fake agent.")
            tab.until("> ")
            # Give back, from the tab.
            tab.control({"type": "give_back"})
            assert tab.until_closed() == 1000
            assert tab.ended == {"type": "ended", "reason": "button"}
        wait_for(lambda: _state(alice, sid) == "idle", what="idle after the give-back")
    assert not lines_with_marker(captured.lines)

    # The TUI's turn is in the log, as typed events with source "terminal", between
    # the takeover and the give-back.
    events = _events(alice, sid)
    takeover = [e for e in events if e["kind"] == "takeover"][-1]
    give_back = [e for e in events if e["kind"] == "give_back"][-1]
    assert takeover["data"]["turn_cancelled"] is True
    assert give_back["data"]["reason"] == "button"
    assert give_back["data"]["import"] == "done"
    imported = [e for e in events if e["data"].get("source") == "terminal"]
    assert imported and all(takeover["seq"] < e["seq"] < give_back["seq"] for e in imported)
    assert give_back["data"]["count"] == len(imported)
    prompts = [e for e in imported if e["kind"] == "user_message"]
    assert [p["data"]["content"][0]["text"] for p in prompts] == ["text"]
    said = "".join(e["data"]["text"] for e in imported if e["kind"] == "text")
    assert "Hello from the fake agent." in said
    assert all(e["turn_id"] is None for e in imported)
    assert not [e for e in events if MARKER in str(e["data"])]

    # The next prompt works, on the same ACP session.
    again = alice.post(f"{PREFIX}/{sid}/prompt", json={"content": "again"})
    assert again.status_code == 202, again.text
    assert _turn_end(alice, sid, again.json()["turn_id"])["data"]["stop_reason"] == "end_turn"
    assert service.get(sid).acp_session_id == acp_session


def test_the_rights_are_read_again_over_nats(over_nats, monkeypatch):  # noqa: F811
    """The re-check of an open socket when the service is a NATS client: a
    session that the caller no longer sees closes the socket with 1008, and the
    engine's tab is detached."""
    nexus, service, server = over_nats
    clock = FakeClock()
    monkeypatch.setattr(terminal, "_sleep", clock.sleep)
    alice = server.client("alice")
    sid = alice.post(PREFIX, json={"workspace_id": "ws-1", "profile_id": "fake-tui"}).json()["id"]
    wait_for(lambda: _state(alice, sid) == "idle", what="idle")
    assert alice.post(f"{PREFIX}/{sid}/takeover").status_code == 200

    def tabs() -> int:
        live = service.runner._lives.get(sid)
        return live.tui.tab_count if live is not None and live.tui else 0

    with TerminalClient.open(server, sid) as tab:
        tab.until("> ")
        wait_for(lambda: clock.sleeping == 1, what="the re-check's wait")
        clock.tick()
        wait_for(lambda: clock.sleeping == 1, what="the next wait")
        assert tabs() == 1
        nexus.deny(
            "alice",
            ["agent_session:GetSession"],
            ["${scope}/agent_session:session/*"],
            nexus.workspace("org-1", "ws-1"),
        )
        clock.tick()
        assert tab.until_closed() == 1008
    wait_for(lambda: tabs() == 0, what="the engine's tab detached")

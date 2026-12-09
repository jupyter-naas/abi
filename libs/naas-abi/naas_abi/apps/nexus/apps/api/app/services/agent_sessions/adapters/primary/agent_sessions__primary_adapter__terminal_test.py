"""The terminal takeover through the routes: ``POST /{id}/takeover``,
``POST /{id}/give-back`` and the terminal's WebSocket, with the fake agent's TUI
(in-memory transport), a real IAM and the routes served by ``uvicorn``.

The handshake (sign-in, ``Origin``, a view, another user, the feature, the
owner), the re-check of the rights every 60 s with a fake clock (each way the
rights go, and a check that fails), the limits, the control messages, and the
bytes rule: a marker sent both ways is in no log line and no error text.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from naas_abi.apps.nexus.apps.api.app.core import origins
from naas_abi.apps.nexus.apps.api.app.core.feature_flags import KNOWN_FEATURE_KEYS
from naas_abi.apps.nexus.apps.api.app.core.workspace_catalog_seed import live_settings
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary import (
    agent_sessions__primary_adapter__terminal as terminal,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.testing import (
    MARKER,
    ORIGIN,
    FakeClock,
    Served,
    TerminalClient,
    build_app,
    build_service,
    captured_logs,
    document_root,
    flags,
    lines_with_marker,
    refused_status,
    sessions_iam,
    wait_for,
)
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    EventKind,
    NotOwnerError,
    TerminalEnded,
    TerminalSize,
    TerminalStream,
)
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from websockets.exceptions import InvalidStatus

pytestmark = pytest.mark.usefixtures("engine_iam")

PREFIX = "/api/agent-sessions"


@pytest.fixture
def world(tmp_path) -> Iterator[tuple]:
    with sessions_iam() as nexus, document_root(tmp_path) as documents:
        service = build_service(tmp_path, nexus, documents)
        service.start_runner("engine-1")
        try:
            yield nexus, service
        finally:
            service.stop_runner()


@pytest.fixture
def served(world) -> Iterator[Served]:
    nexus, service = world
    with Served(build_app(nexus, service)) as server:
        yield server


@pytest.fixture
def clock(monkeypatch) -> FakeClock:
    fake = FakeClock()
    monkeypatch.setattr(terminal, "_sleep", fake.sleep)
    return fake


def _state(client, sid: str) -> str:
    return client.get(f"{PREFIX}/{sid}").json()["state"]


def _idle_session(served: Served, profile: str = "fake-tui", user: str = "alice") -> str:
    """A session of ``user`` whose first turn ended."""
    alice = served.client(user)
    started = alice.post(
        PREFIX, json={"workspace_id": "ws-1", "profile_id": profile, "prompt": "hello"}
    )
    assert started.status_code == 201, started.text
    sid = started.json()["id"]

    def first_turn_ended() -> bool:
        events = alice.get(f"{PREFIX}/{sid}/events?limit=500").json()["items"]
        return any(e["kind"] == "turn_end" for e in events)

    wait_for(first_turn_ended, what="the first turn's end")
    wait_for(lambda: _state(alice, sid) == "idle", what="idle")
    return sid


def _taken_over(served: Served, user: str = "alice") -> str:
    sid = _idle_session(served, user=user)
    taken = served.client(user).post(f"{PREFIX}/{sid}/takeover", json={})
    assert taken.status_code == 200, taken.text
    assert taken.json()["state"] == "taken_over"
    return sid


def _tabs(service, sid: str) -> int:
    live = service.runner._lives.get(sid)
    return live.tui.tab_count if live is not None and live.tui else 0


def _refused(served: Served, sid: str, **options) -> tuple[int, object]:
    with pytest.raises(InvalidStatus) as refused:
        TerminalClient.open(served, sid, **options)
    return refused_status(refused.value)


# -- the HTTP routes ---------------------------------------------------------------


def test_take_over_and_give_back_through_the_routes(world, served):
    _, service = world
    alice = served.client("alice")
    sid = _idle_session(served)

    taken = alice.post(f"{PREFIX}/{sid}/takeover")
    assert taken.status_code == 200, taken.text
    body = taken.json()
    assert body["state"] == "taken_over"
    assert body["lease"]["holder"] == service.get(sid).owner
    assert alice.get(f"{PREFIX}/{sid}").json()["lease"] == body["lease"]

    # While taken over: a prompt and a second takeover are refused.
    prompted = alice.post(f"{PREFIX}/{sid}/prompt", json={"content": "hi"})
    assert prompted.status_code == 409 and prompted.json()["detail"]["code"] == "TAKEN_OVER"
    again = alice.post(f"{PREFIX}/{sid}/takeover")
    assert again.status_code == 409 and again.json()["detail"]["code"] == "TAKEN_OVER"

    given = alice.post(f"{PREFIX}/{sid}/give-back")
    assert given.status_code == 200, given.text
    wait_for(lambda: _state(alice, sid) == "idle", what="idle after the give-back")
    assert alice.get(f"{PREFIX}/{sid}").json()["lease"] is None
    not_taken = alice.post(f"{PREFIX}/{sid}/give-back")
    assert not_taken.status_code == 409
    assert not_taken.json()["detail"]["code"] == "NOT_TAKEN_OVER"


def test_a_takeover_during_a_turn_needs_cancel_turn(served):
    alice = served.client("alice")
    sid = _idle_session(served)
    turn = alice.post(f"{PREFIX}/{sid}/prompt", json={"content": "wait"}).json()["turn_id"]
    wait_for(lambda: _state(alice, sid) == "running", what="running")

    refused = alice.post(f"{PREFIX}/{sid}/takeover", json={"cancel_turn": False})
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "TURN_RUNNING"
    taken = alice.post(f"{PREFIX}/{sid}/takeover", json={"cancel_turn": True})
    assert taken.status_code == 200, taken.text
    events = alice.get(f"{PREFIX}/{sid}/events?limit=500").json()["items"]
    ends = [e for e in events if e["kind"] == "turn_end" and e["data"]["turn_id"] == turn]
    assert ends[0]["data"]["stop_reason"] == "cancelled"
    takeover = [e for e in events if e["kind"] == "takeover"][-1]
    assert takeover["data"]["turn_cancelled"] is True


def test_the_takeover_routes_refuse_others(world, served):
    nexus, _ = world
    sid = _idle_session(served)
    unsupported = _idle_session(served, profile="fake")
    alice = served.client("alice")
    no_tui = alice.post(f"{PREFIX}/{unsupported}/takeover")
    assert no_tui.status_code == 409
    assert no_tui.json()["detail"]["code"] == "TAKEOVER_UNSUPPORTED"
    assert alice.post(f"{PREFIX}/{sid}/takeover", json={"other": 1}).status_code == 422
    for path in ("takeover", "give-back"):
        # Another member: the session is not seen. A platform admin reads it, and
        # may not act on it.
        assert served.client("bob").post(f"{PREFIX}/{sid}/{path}").status_code == 404
        assert served.client("dave").post(f"{PREFIX}/{sid}/{path}").status_code == 404
        assert served.client("root").post(f"{PREFIX}/{sid}/{path}").status_code == 403


def test_a_profile_says_whether_it_has_a_terminal(served):
    profiles = served.client("alice").get(f"{PREFIX}/profiles?workspace_id=ws-1").json()["items"]
    terminal_of = {p["id"]: p["terminal"] for p in profiles}
    assert terminal_of == {"fake": False, "fake-tui": True}


# -- the handshake -----------------------------------------------------------------


def test_the_terminal_relays_both_ways_and_gives_back(world, served):
    _, service = world
    sid = _taken_over(served)
    with TerminalClient.open(served, sid, cols=100, rows=30) as tab:
        status = tab.until_status(writer=True)
        assert status == {
            "type": "status",
            "state": "taken_over",
            "writer": True,
            "holder": service.get(sid).owner,
        }
        tab.until("> ")
        tab.send_bytes(b"/size\r")
        tab.until("30 100")  # the query's size is the PTY's
        tab.control({"type": "resize", "cols": 120, "rows": 40})
        tab.until("[redraw 40 120]")
        tab.send_bytes(b"text\r")
        tab.until("Hello from the fake agent.")
        tab.control({"type": "give_back"})
        assert tab.until_closed() == 1000
        assert tab.ended == {"type": "ended", "reason": "button"}
    alice = served.client("alice")
    wait_for(lambda: _state(alice, sid) == "idle", what="idle")
    events = alice.get(f"{PREFIX}/{sid}/events?limit=500").json()["items"]
    give_back = [e for e in events if e["kind"] == "give_back"][-1]
    assert give_back["data"]["reason"] == "button"
    assert give_back["data"]["import"] == "done"
    terminal_events = [e for e in events if e["data"].get("source") == "terminal"]
    assert {e["kind"] for e in terminal_events} >= {"user_message", "text"}
    wait_for(lambda: _tabs(service, sid) == 0, what="no tab left")


def test_the_handshake_needs_a_signed_in_owner_from_the_web_app(world, served):
    nexus, service = world
    sid = _taken_over(served)
    sign_in = served.app.state.terminal_sign_in

    assert _refused(served, sid, user=None)[0] == 401
    sign_in.signed_out.add("alice")
    assert _refused(served, sid)[0] == 401
    sign_in.signed_out.clear()

    # A page of another site, or no page at all.
    assert _refused(served, sid, origin="https://evil.example.test")[0] == 403
    assert _refused(served, sid, origin=None)[0] == 403

    # A cookie session that runs a view ("view as"): 403.
    sign_in.views.add("alice")
    status, body = _refused(served, sid)
    assert status == 403 and body == {"detail": terminal.NO_VIEW}
    sign_in.views.clear()

    # Another member does not see the session; one whose level does not use the
    # feature neither; an unknown session is the same 404.
    assert _refused(served, sid, user="bob") == (404, {"detail": "Not found"})
    assert _refused(served, sid, user="dave") == (404, {"detail": "Not found"})
    assert _refused(served, "no-such-session") == (404, {"detail": "Not found"})
    # A platform admin reads the session, and opens no terminal.
    assert _refused(served, sid, user="root") == (403, {"detail": terminal.NOT_THE_OWNER})

    # A size out of bounds is no handshake (FastAPI closes before the accept).
    with pytest.raises(InvalidStatus):
        TerminalClient.open(served, sid, cols=5000)

    assert _tabs(service, sid) == 0
    with TerminalClient.open(served, sid) as tab:
        tab.until_status(writer=True)


def test_a_session_that_is_not_taken_over_has_no_terminal(served):
    sid = _idle_session(served)
    status, body = _refused(served, sid)
    assert status == 409 and body["detail"]["code"] == "NOT_TAKEN_OVER"


def test_the_feature_off_is_a_404(served, monkeypatch):
    sid = _taken_over(served)
    monkeypatch.setattr(live_settings(), "feature_flags", flags(offered=False))
    assert _refused(served, sid) == (404, {"detail": "Not found"})


def test_the_service_off_is_a_404(world):
    nexus, _ = world
    with Served(build_app(nexus, None)) as server:
        assert _refused(server, "s-1") == (404, {"detail": "Not found"})


def test_the_owner_text_is_only_for_another_user():
    assert terminal._refusal(NotOwnerError("agent_session:TakeOver", "s")) == (
        403,
        terminal.NOT_THE_OWNER,
    )
    # The owner whose use of the feature is refused: not "only the owner".
    refused = PermissionDeniedError("UseFeature", "agent_session", message="no")
    assert terminal._refusal(refused) == (403, terminal.NOT_ALLOWED)


def test_origins_are_those_of_cors(monkeypatch):
    app = FastAPI()
    app.state.abi_cors_origins = ["https://nexus.example.test/"]
    monkeypatch.setattr(origins.settings, "nexus_env", "cloudflare")
    monkeypatch.setattr(origins.settings, "environment", "production")
    assert origins.origin_allowed(app, "https://nexus.example.test")
    assert origins.origin_allowed(app, "HTTPS://NEXUS.example.test")
    assert not origins.origin_allowed(app, "https://nexus.example.test.evil.test")
    assert not origins.origin_allowed(app, "http://localhost:3000")
    assert not origins.origin_allowed(app, "null")
    assert not origins.origin_allowed(app, None)
    # In local development, any localhost port, as the CORS middleware allows.
    monkeypatch.setattr(origins.settings, "nexus_env", "local")
    assert origins.origin_allowed(app, "http://localhost:3042")
    assert origins.origin_allowed(app, "http://127.0.0.1:9")
    assert not origins.origin_allowed(app, "http://localhost.evil.test")


# -- the rights, read again every 60 s ----------------------------------------------


def _open_and_tick(served: Served, clock: FakeClock, sid: str) -> TerminalClient:
    tab = TerminalClient.open(served, sid)
    tab.until_status(writer=True)
    tab.until("> ")
    wait_for(lambda: clock.sleeping == 1, what="the re-check's wait")
    return tab


def _assert_closed_for_rights(tab: TerminalClient, service, sid: str) -> None:
    assert tab.until_closed() == 1008
    assert tab.close_reason == terminal.ACCESS_ENDED
    # The tab is detached: nothing passes after the close.
    wait_for(lambda: _tabs(service, sid) == 0, what="the tab detached")


def test_kept_rights_keep_the_socket_open(world, served, clock):
    _, service = world
    sid = _taken_over(served)
    with _open_and_tick(served, clock, sid) as tab:
        for _ in range(2):
            clock.tick()
            wait_for(lambda: clock.sleeping == 1, what="the next wait")
        tab.send_bytes(b"/echo still here\r")
        tab.until("still here")
        assert tab.close_code is None
        assert _tabs(service, sid) == 1


def test_a_suspended_user_is_closed_with_1008(world, served, clock):
    _, service = world
    sid = _taken_over(served)
    with _open_and_tick(served, clock, sid) as tab:
        served.app.state.terminal_sign_in.signed_out.add("alice")
        clock.tick()
        _assert_closed_for_rights(tab, service, sid)


def test_a_view_started_since_is_closed_with_1008(world, served, clock):
    _, service = world
    sid = _taken_over(served)
    with _open_and_tick(served, clock, sid) as tab:
        served.app.state.terminal_sign_in.views.add("alice")
        clock.tick()
        _assert_closed_for_rights(tab, service, sid)


def test_a_session_no_longer_seen_is_closed_with_1008(world, served, clock):
    nexus, service = world
    sid = _taken_over(served)
    with _open_and_tick(served, clock, sid) as tab:
        nexus.deny(
            "alice",
            ["agent_session:GetSession"],
            ["${scope}/agent_session:session/*"],
            nexus.workspace("org-1", "ws-1"),
        )
        clock.tick()
        _assert_closed_for_rights(tab, service, sid)


def test_a_feature_no_longer_offered_is_closed_with_1008(world, served, clock, monkeypatch):
    _, service = world
    sid = _taken_over(served)
    with _open_and_tick(served, clock, sid) as tab:
        monkeypatch.setattr(live_settings(), "feature_flags", flags(offered=False))
        clock.tick()
        _assert_closed_for_rights(tab, service, sid)


def test_a_use_of_the_feature_denied_is_closed_with_1008(world, served, clock):
    nexus, service = world
    sid = _taken_over(served)
    with _open_and_tick(served, clock, sid) as tab:
        nexus.deny(
            "alice",
            ["nexus:UseFeature"],
            ["${scope}/nexus:feature/agent_session"],
            nexus.workspace("org-1", "ws-1"),
        )
        clock.tick()
        _assert_closed_for_rights(tab, service, sid)


def test_a_takeover_denied_is_closed_with_1008(world, served, clock):
    nexus, service = world
    sid = _taken_over(served)
    with _open_and_tick(served, clock, sid) as tab:
        nexus.deny(
            "alice",
            ["agent_session:TakeOver"],
            ["${scope}/agent_session:session/*"],
            nexus.workspace("org-1", "ws-1"),
        )
        clock.tick()
        _assert_closed_for_rights(tab, service, sid)


def test_a_right_of_an_idp_group_left_since_is_closed_with_1008(world, served, clock):
    """The re-check reads the cookie session's groups of now: a person removed
    at the identity provider from the group that gave the workspace, the
    feature and ``TakeOver`` loses the open terminal."""
    nexus, service = world
    workspace = nexus.workspace("org-1", "ws-1")
    gus = nexus.principal("gus")
    # gus starts and takes over the session with grants of their own...
    nexus.features_with_roles = False
    nexus.grant("gus", "member", workspace)
    features = nexus.give_features(gus, list(KNOWN_FEATURE_KEYS), workspace)
    nexus.features_with_roles = True
    sid = _taken_over(served, user="gus")
    # ...then holds the same only through a group of the identity provider.
    sign_in = served.app.state.terminal_sign_in
    with as_service_account("engine"):
        group = nexus.iam.create_group("engineers").id
        nexus.iam.attach_policy("builtin.member", group, workspace)
        nexus.iam.attach_policy(features, group, workspace)
        nexus.iam.detach_policy("builtin.member", gus, workspace)
        nexus.iam.detach_policy(features, gus, workspace)
    sign_in.groups["gus"] = frozenset({group})

    with TerminalClient.open(served, sid, user="gus") as tab:
        tab.until_status(writer=True)
        wait_for(lambda: clock.sleeping == 1, what="the re-check's wait")
        clock.tick()  # the group is still there: the socket stays
        # The first check is done: its sleep ended, and the next one started.
        wait_for(lambda: clock.woken == 1 and clock.sleeping == 1, what="the next wait")
        assert tab.close_code is None

        sign_in.groups["gus"] = frozenset()  # a refresh at the identity provider
        clock.tick()
        _assert_closed_for_rights(tab, service, sid)


def test_checks_that_fail_three_times_close_with_1011(world, served, clock):
    _, service = world
    sid = _taken_over(served)
    sign_in = served.app.state.terminal_sign_in
    with _open_and_tick(served, clock, sid) as tab:
        sign_in.failing = True
        for _ in range(terminal.RIGHTS_CHECK_FAILURES - 1):
            clock.tick()
            wait_for(lambda: clock.sleeping == 1, what="the next wait")
        assert tab.close_code is None
        tab.send_bytes(b"/echo one more\r")
        tab.until("one more")
        clock.tick()
        assert tab.until_closed() == 1011
        wait_for(lambda: _tabs(service, sid) == 0, what="the tab detached")


# -- limits and control messages ---------------------------------------------------


def test_open_sockets_are_limited_per_user_and_per_worker(world, served, monkeypatch):
    _, service = world
    sid = _taken_over(served)
    monkeypatch.setattr(terminal.SLOTS, "per_user", 1)
    with TerminalClient.open(served, sid) as first:
        first.until_status(writer=True)
        status, body = _refused(served, sid)
        assert status == 503 and body["detail"]["code"] == "CAPACITY"
    wait_for(lambda: terminal.SLOTS.count == 0, what="the place given back")
    monkeypatch.setattr(terminal.SLOTS, "per_user", 8)
    monkeypatch.setattr(terminal.SLOTS, "total", 1)
    with TerminalClient.open(served, sid) as first:
        first.until_status(writer=True)
        assert _refused(served, sid)[0] == 503
    wait_for(lambda: terminal.SLOTS.count == 0, what="the place given back")
    # Refusals take no place.
    _refused(served, sid, user="bob")
    assert terminal.SLOTS.count == 0


def test_a_message_over_the_limit_closes_with_1009(world, served):
    _, service = world
    sid = _taken_over(served)
    with TerminalClient.open(served, sid) as tab:
        tab.until_status(writer=True)
        tab.send_bytes(b"x" * (terminal.MAX_MESSAGE_BYTES + 1))
        assert tab.until_closed() == 1009
    with TerminalClient.open(served, sid) as tab:
        tab.until_status(writer=True)
        tab.control('{"type": "resize", "pad": "' + "y" * terminal.MAX_CONTROL_BYTES + '"}')
        assert tab.until_closed() == 1009
    wait_for(lambda: _tabs(service, sid) == 0, what="the tabs detached")


def test_bad_control_messages_get_an_error_and_the_socket_stays(served):
    sid = _taken_over(served)
    with TerminalClient.open(served, sid) as tab:
        tab.until_status(writer=True)
        tab.control("not json")
        assert tab.until_error(1)["code"] == "INVALID_REQUEST"
        tab.control({"type": "paste"})
        assert tab.until_error(2)["code"] == "INVALID_REQUEST"
        # Brackets nested too deep for the JSON reader, under the size limit.
        tab.control("[" * 2000 + "]" * 2000)
        assert tab.until_error(3)["code"] == "INVALID_REQUEST"
        for size in (
            {"cols": 0, "rows": 10},
            {"cols": "80", "rows": 24},
            {"cols": True, "rows": 2},
        ):
            tab.control({"type": "resize", **size})
        assert tab.until_error(6)["code"] == "INVALID_REQUEST"
        tab.send_bytes(b"/size\r")
        tab.until("24 80")


def test_one_writer_and_take_the_keyboard_here(world, served):
    _, service = world
    sid = _taken_over(served)
    with TerminalClient.open(served, sid) as first, TerminalClient.open(served, sid) as second:
        first.until_status(writer=True)
        second.until_status(writer=False)
        second.until("> ")  # a tab that attaches gets the current screen
        second.send_bytes(b"/echo from the reader\r")
        first.send_bytes(b"/echo from the writer\r")
        first.until("from the writer")
        second.until("from the writer")
        assert b"from the reader" not in first.screen
        second.control({"type": "take_keyboard"})
        second.until_status(writer=True)
        first.until_status(writer=False)
        second.send_bytes(b"/echo now the second\r")
        first.until("now the second")
        # A read-only tab's give-back is the owner's too: the agent comes back.
        first.control({"type": "give_back"})
        assert first.until_closed() == 1000 and second.until_closed() == 1000
        assert first.ended == second.ended == {"type": "ended", "reason": "button"}


def test_the_tui_exit_ends_the_socket_with_its_reason(served):
    sid = _taken_over(served)
    with TerminalClient.open(served, sid) as tab:
        tab.until("> ")
        tab.send_bytes(b"/exit\r")
        assert tab.until_closed() == 1000
        assert tab.ended == {"type": "ended", "reason": "tui_exit"}


class _LosingTab(TerminalStream):
    """A tab as a client engine's over NATS: read in a thread (no ``areceive``
    of its own). ``lost`` ends it with ``error``, as a frame stream that a
    short drop of the broker closed: the TUI goes on."""

    def __init__(self, inner: TerminalStream) -> None:
        self.inner = inner
        self.lost = threading.Event()

    def send(self, data: bytes) -> bool:
        return self.inner.send(data)

    def receive(self, timeout: float | None = None):
        if self.lost.is_set():
            return TerminalEnded("error")
        return self.inner.receive(0.2 if timeout is None else min(timeout, 0.2))

    def resize(self, cols: int, rows: int) -> None:
        self.inner.resize(cols, rows)

    def take_keyboard(self) -> None:
        self.inner.take_keyboard()

    def give_back(self) -> None:
        self.inner.give_back()

    def close(self) -> None:
        self.inner.close()


def test_a_lost_stream_closes_with_1011_and_the_browser_attaches_again(world, served, monkeypatch):
    _, service = world
    sid = _taken_over(served)
    attached: list[_LosingTab] = []
    attach = service.attach_terminal

    def losing_attach(*args, **kwargs):
        tab = _LosingTab(attach(*args, **kwargs))
        attached.append(tab)
        return tab

    monkeypatch.setattr(service, "attach_terminal", losing_attach)
    with TerminalClient.open(served, sid) as tab:
        tab.until_status(writer=True)
        tab.until("> ")
        attached[0].lost.set()
        # No `ended`: the terminal did not end, the stream did.
        assert tab.until_closed() == 1011
        assert tab.close_reason == terminal.STREAM_LOST
        assert tab.ended is None
    assert service.get(sid).state.value == "taken_over"
    wait_for(lambda: _tabs(service, sid) == 0, what="the lost tab detached")

    # The browser's retry: the same TUI, its screen sent again.
    with TerminalClient.open(served, sid) as again:
        again.until_status(writer=True)
        again.send_bytes(b"/echo back again\r")
        again.until("back again")


def test_a_tab_attached_after_a_cancel_is_closed():
    """Nexus stops during an attach: the thread ends the attach after the
    handler's cancel, and the tab it gives is closed (no tab is left)."""

    class Tab:
        def __init__(self) -> None:
            self.closed = threading.Event()

        def close(self) -> None:
            self.closed.set()

    tab = Tab()
    go = threading.Event()

    class Service:
        def attach_terminal(self, session_id: str, *, cols: int, rows: int):
            go.wait(5)
            return tab

    async def run() -> None:
        handler = asyncio.ensure_future(
            terminal._attach(Service(), "s-1", TerminalSize(80, 24))  # type: ignore[arg-type]
        )
        await asyncio.sleep(0.05)
        handler.cancel()
        with pytest.raises(asyncio.CancelledError):
            await handler
        assert not tab.closed.is_set()
        go.set()
        for _ in range(250):
            if tab.closed.is_set():
                return
            await asyncio.sleep(0.02)

    asyncio.run(run())
    assert tab.closed.is_set()


def test_a_closed_browser_detaches_its_tab(world, served):
    _, service = world
    sid = _taken_over(served)
    tab = TerminalClient.open(served, sid)
    tab.until_status(writer=True)
    assert _tabs(service, sid) == 1
    tab.close()
    wait_for(lambda: _tabs(service, sid) == 0, what="the tab detached")
    wait_for(lambda: terminal.SLOTS.count == 0, what="the place given back")
    assert service.get(sid).state.value == "taken_over"


# -- the bytes rule ----------------------------------------------------------------


def _type_markers(server: Served, sid: str) -> None:
    """A marker both ways: typed (the TUI echoes it) and printed by the TUI, in
    refused control messages, and in a message over the limit."""
    with TerminalClient.open(server, sid, cols=90, rows=20) as tab:
        tab.until("> ")
        tab.send_bytes(MARKER.encode() * 3)
        tab.send_bytes(b"\r")
        tab.until(f"echo: {MARKER}")
        tab.send_bytes(f"/echo {MARKER}\r".encode())
        tab.until(f"{MARKER}\r\n> ")
        tab.control({"type": MARKER})
        tab.control(f'{{"type": "resize", "cols": "{MARKER}", "rows": 2}}')
        tab.control(MARKER)
        tab.until_error(3)
        assert all(MARKER not in str(error) for error in tab.errors)
    with TerminalClient.open(server, sid) as tab:
        tab.until_status(writer=True)
        tab.send_bytes(MARKER.encode() * (terminal.MAX_MESSAGE_BYTES // len(MARKER) + 1))
        assert tab.until_closed() == 1009
        assert MARKER not in tab.close_reason


def test_no_terminal_byte_is_in_a_log_line_or_an_error(world):
    nexus, service = world
    terminal.install_websocket_log_filter()
    with Served(build_app(nexus, service), log_level="debug") as server:
        sid = _taken_over(server)
        with captured_logs() as captured:
            _type_markers(server, sid)
            server.client("alice").post(f"{PREFIX}/{sid}/give-back")
            wait_for(lambda: service.get(sid).state.value == "idle", what="idle")

    names = {name for name, _ in captured.lines}
    assert "uvicorn.error" in names, names
    assert not lines_with_marker(captured.lines)
    # No credential either: the session cookie's value is hidden.
    assert not [text for _, text in captured.lines if "test_session=alice" in text]
    # uvicorn's WebSocket lines and the handshake's request line show the path only.
    websocket_lines = [
        text for _, text in captured.lines if '"WebSocket ' in text or text.startswith("< GET ")
    ]
    assert websocket_lines
    assert all("/terminal" in line and "?" not in line for line in websocket_lines)
    # The TUI's turn is a typed event (its text is the agent's history); the raw
    # bytes of the terminal (the echo, the refused messages) are in no event.
    stored = service.store.read_events(sid, after_seq=0, limit=1000)
    assert not [e for e in stored if f"/echo {MARKER}" in str(e.data)]
    assert not [e for e in stored if e.kind == EventKind.ERROR]


def test_without_the_filter_the_frames_would_be_logged(world, monkeypatch):
    """The check above sees what it looks for: with no filter, the WebSocket
    library logs the frames (the marker) at the debug level."""
    nexus, service = world
    error = logging.getLogger("uvicorn.error")
    monkeypatch.setattr(
        error,
        "filters",
        [f for f in error.filters if not isinstance(f, terminal.WebSocketLogFilter)],
    )
    monkeypatch.setattr(terminal, "install_websocket_log_filter", lambda: None)
    with Served(build_app(nexus, service), log_level="debug") as server:
        sid = _taken_over(server)
        with captured_logs() as captured:
            _type_markers(server, sid)
    assert lines_with_marker(captured.lines)
    assert [text for _, text in captured.lines if "test_session=alice" in text]


def test_the_log_filter():
    def record(msg: str, args: tuple) -> logging.LogRecord:
        return logging.LogRecord("uvicorn.error", logging.INFO, __file__, 1, msg, args, None)

    log_filter = terminal.WebSocketLogFilter()
    line = record(
        '%s - "WebSocket %s" [accepted]',
        ("127.0.0.1:5", "/api/agent-sessions/s-1/terminal?cols=80&rows=24"),
    )
    assert log_filter.filter(line)
    assert (
        line.getMessage() == '127.0.0.1:5 - "WebSocket /api/agent-sessions/s-1/terminal" [accepted]'
    )
    other = record('%s - "WebSocket %s" [accepted]', ("127.0.0.1:5", "/ws/socket.io/?EIO=4"))
    assert log_filter.filter(other)
    assert other.getMessage().endswith('"WebSocket /ws/socket.io/?EIO=4" [accepted]')
    # A frame's debug line, read or written: dropped.
    assert not log_filter.filter(record("< %s", ("BINARY 7a 71 [2 bytes]",)))
    assert not log_filter.filter(record("> %s", ("TEXT '{}' [2 bytes]",)))
    # The handshake's debug lines: the terminal's path only, no credential.
    request = record("< GET %s HTTP/1.1", ("/api/agent-sessions/s-1/terminal?cols=80",))
    assert log_filter.filter(request)
    assert request.getMessage() == "< GET /api/agent-sessions/s-1/terminal HTTP/1.1"
    for name in ("Cookie", "authorization", "Set-Cookie"):
        header = record("< %s: %s", (name, "nexus_session=secret"))
        assert log_filter.filter(header)
        assert header.getMessage() == f"< {name}: [hidden]"
    host = record("< %s: %s", ("Host", "nexus.example.test"))
    assert log_filter.filter(host) and host.getMessage() == "< Host: nexus.example.test"


def test_origin_of_the_test_app(served):
    assert origins.origin_allowed(served.app, ORIGIN)

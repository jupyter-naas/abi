"""A remote app page's WebSockets through Nexus (``serve_remote_app_socket``):
the grant at the handshake and every 60 s, no socket from a view, the header
allow-lists, the limits, the close in both directions, and the log lines."""

from __future__ import annotations

import asyncio
import logging
import threading
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.services.apps.remote import http_routes as http
from naas_abi.apps.nexus.apps.api.app.services.apps.remote.adapters.in_memory import (
    InMemoryRemoteAppDirectory,
)
from naas_abi.apps.nexus.apps.api.app.services.apps.remote.grant import mint_remote_app_grant
from naas_abi.apps.nexus.apps.api.app.services.apps.remote.port import (
    RemoteApp,
    RemoteAppUnavailable,
    RemoteSocketRefused,
    SocketMessage,
    SocketRequest,
)
from naas_abi.apps.nexus.apps.api.app.services.auth import credentials
from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    current_call_context,
    service_account,
    use_call_context,
    user,
)
from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import IAMStoreMemory
from naas_abi_core.services.iam.IAMService import IAMService
from starlette.testclient import WebSocketDenialResponse
from starlette.websockets import WebSocketDisconnect

CONSOLE = RemoteApp("acme.research", "console")
IAM = IAMService(IAMStoreMemory())
IAM.bootstrap()


@pytest.fixture(autouse=True)
def engine_iam():
    previous = credentials.configure_iam(lambda: IAM)
    yield IAM
    credentials.configure_iam(previous)


def _grant(user_id: str = "u-42", app: str = "console", view=None) -> str:
    previous = credentials.configure_iam(lambda: IAM)
    try:
        return mint_remote_app_grant(
            user_id=user_id, module_id="acme.research", app=app, workspace_id="", view=view
        )
    finally:
        credentials.configure_iam(previous)


def _root(grant: str) -> str:
    return f"/app-remote/{grant}/acme.research/console"


class EchoSocket:
    """The module's side of a socket, in memory: an echo app. "bye" makes it
    close with 4000, "vanish" makes its module go away."""

    def __init__(self, request: SocketRequest, subprotocol: str, headers) -> None:
        self.request = request
        self.subprotocol, self.headers = subprotocol, tuple(headers)
        self.outbox: asyncio.Queue[SocketMessage] = asyncio.Queue()
        self.received: list[SocketMessage] = []
        self.closed_with: list[tuple[int, str]] = []
        self.context = current_call_context()

    async def send(self, message: SocketMessage) -> None:
        self.received.append(message)
        if message.text and message.data == b"bye":
            await self.outbox.put(SocketMessage(closed=True, code=4000, reason="done"))
        elif message.text and message.data == b"vanish":
            await self.outbox.put(SocketMessage(closed=True, code=1006, reason="gone"))
        elif message.text:
            await self.outbox.put(SocketMessage(message.data.upper(), text=True))
        else:
            await self.outbox.put(SocketMessage(message.data[::-1]))

    async def receive(self) -> SocketMessage:
        return await self.outbox.get()

    async def close(self, code: int, reason: str = "") -> None:
        self.closed_with.append((code, reason))


@pytest.fixture
def opened(monkeypatch) -> list[EchoSocket]:
    """The sockets the module's app accepted."""
    sockets: list[EchoSocket] = []

    async def open_socket(request: SocketRequest) -> EchoSocket:
        socket = EchoSocket(request, "v2", _APP_HEADERS)
        sockets.append(socket)
        return socket

    _directory(monkeypatch, open_socket)
    return sockets


_APP_HEADERS = (
    ("x-app", "1"),
    ("x-accel-redirect", "/etc/passwd"),
    ("server", "module"),
    ("set-cookie", "sid=1; Path=/"),
)


def _directory(monkeypatch, open_socket) -> None:
    directory = InMemoryRemoteAppDirectory({}, {CONSOLE: open_socket})
    monkeypatch.setattr(http, "get_remote_app_directory", lambda: directory)


def _client() -> TestClient:
    app = FastAPI()
    app.add_api_websocket_route(
        "/app-remote/{grant}/{module_id}/{app}/{path:path}", http.serve_remote_app_socket
    )
    return TestClient(app)


def _wait_for(check, seconds: float = 3.0) -> None:
    deadline = time.monotonic() + seconds
    while not check() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert check()


def test_a_page_opens_a_websocket_to_its_app_and_frames_go_both_ways(opened):
    grant = _grant()
    with _client().websocket_connect(
        f"{_root(grant)}/ws/term?rows=24&token={grant}",
        subprotocols=["v1", "v2"],
        headers={
            "user-agent": "browser",
            "authorization": f"Bearer {grant}",
            "x-forwarded-for": "10.0.0.1",
            "cookie": "abi_session=s; abi_app.theme=dark",
            "origin": "null",
        },
    ) as ws:
        assert ws.accepted_subprotocol == "v2"
        headers = dict(ws.extra_headers)
        assert headers[b"x-app"] == b"1"
        assert b"x-accel-redirect" not in headers and b"server" not in headers
        assert b"set-cookie" not in headers  # a cookie outside the app's path
        ws.send_text("hello")
        assert ws.receive_text() == "HELLO"
        ws.send_bytes(b"\x00\x01")
        assert ws.receive_bytes() == b"\x01\x00"
    request = opened[0].request
    assert (request.path, request.query) == ("/ws/term", "rows=24")  # no grant
    assert request.root_path == _root(grant)
    assert request.subprotocols == ("v1", "v2")
    assert (request.user_id, request.workspace_id) == ("u-42", "")
    # The same allow-list as HTTP: the app's own cookies only, no credential.
    forwarded = dict(request.headers)
    assert (forwarded["user-agent"], forwarded["cookie"]) == ("browser", "theme=dark")
    assert not {"authorization", "x-forwarded-for", "origin", "host", "upgrade"} & set(forwarded)
    assert not [name for name in forwarded if name.startswith("sec-websocket-")]
    # Opened for the grant's user, narrowed to the grant's scope.
    context = opened[0].context
    assert context.principal == service_account("api")
    assert context.on_behalf_of == user("u-42")
    assert context.scope == http.read_remote_app_grant(grant).scope


def test_a_grant_that_does_not_open_this_app_is_refused_with_401(opened):
    client = _client()
    for grant in (_grant(app="other"), "abi_gk_unknown_secret", "x"):
        with pytest.raises(WebSocketDenialResponse) as denied:
            with client.websocket_connect(f"{_root(grant)}/ws"):
                pass
        assert denied.value.status_code == 401
        assert denied.value.headers["content-security-policy"] == http.SANDBOX
    assert opened == []


def test_a_revoked_grant_or_a_suspended_user_opens_no_socket(opened):
    client = _client()
    revoked = _grant(user_id="u-revoked")
    with use_call_context(
        CallContext(principal=service_account("api"), on_behalf_of=user("u-revoked"))
    ):
        IAM.revoke_key("u-revoked", revoked.split("_")[2])
    suspended = _grant(user_id="u-suspended-ws")
    with as_service_account("engine"):
        IAM.suspend_principal(IAM.resolve_user("u-suspended-ws").id)
    for grant in (revoked, suspended):
        with pytest.raises(WebSocketDenialResponse) as denied:
            with client.websocket_connect(f"{_root(grant)}/ws"):
                pass
        assert denied.value.status_code == 401
    assert opened == []


def test_a_link_made_in_a_view_opens_no_websocket(opened):
    from naas_abi.apps.nexus.apps.api.app.services.view_as.port import LinkView

    grant = _grant(user_id="u-dave", view=LinkView(mark="abc123", person="Dave"))
    with pytest.raises(WebSocketDenialResponse) as denied:
        with _client().websocket_connect(f"{_root(grant)}/ws"):
            pass
    assert denied.value.status_code == 403
    assert denied.value.json() == {"detail": "Read-only: you are viewing as Dave"}
    assert opened == []


@pytest.mark.parametrize(
    ("failure", "status"),
    [
        (RemoteAppUnavailable(404, "App not published by a ready module"), 404),
        (RemoteAppUnavailable(503, "The app takes no WebSocket"), 503),
        (RemoteSocketRefused(4403, "not for you"), 403),
    ],
)
def test_a_socket_the_module_does_not_accept_is_refused_with_its_status(
    monkeypatch, failure, status
):
    async def open_socket(request):
        raise failure

    _directory(monkeypatch, open_socket)
    with pytest.raises(WebSocketDenialResponse) as denied:
        with _client().websocket_connect(f"{_root(_grant())}/ws"):
            pass
    assert denied.value.status_code == status


def test_without_the_denial_extension_a_refusal_is_a_close(monkeypatch):
    sent: list[dict] = []

    class Handshake:
        scope = {"type": "websocket", "extensions": {}}

        async def close(self, code: int, reason: str = "") -> None:
            sent.append({"code": code, "reason": reason})

    asyncio.run(http._deny(Handshake(), 401, "expired"))  # type: ignore[arg-type]
    asyncio.run(http._deny(Handshake(), 503, "busy"))  # type: ignore[arg-type]
    assert sent == [{"code": 1008, "reason": "expired"}, {"code": 1011, "reason": "busy"}]


def test_the_browsers_close_reaches_the_module_with_its_code(opened):
    with _client().websocket_connect(f"{_root(_grant())}/ws") as ws:
        ws.send_text("x")
        assert ws.receive_text() == "X"
        ws.close(4001, "tab closed")
    _wait_for(lambda: opened[0].closed_with == [(4001, "tab closed")])


def test_the_modules_close_reaches_the_browser_with_its_code(opened):
    with _client().websocket_connect(f"{_root(_grant())}/ws") as ws:
        ws.send_text("bye")
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_text()
        assert (closed.value.code, closed.value.reason) == (4000, "done")
    _wait_for(lambda: opened[0].closed_with == [(4000, "done")])


def test_a_module_that_goes_away_closes_the_browsers_socket_with_1011(opened):
    with _client().websocket_connect(f"{_root(_grant())}/ws") as ws:
        ws.send_text("vanish")
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_text()
        assert closed.value.code == 1011  # 1006 is never sent in a close frame


def test_a_message_above_the_limit_closes_both_sides_with_1009(monkeypatch, opened):
    monkeypatch.setattr(http, "MAX_SOCKET_MESSAGE_BYTES", 10)
    with _client().websocket_connect(f"{_root(_grant())}/ws") as ws:
        ws.send_bytes(b"x" * 11)
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_bytes()
        assert closed.value.code == 1009
    _wait_for(lambda: opened[0].closed_with == [(1009, "Message too large")])
    assert opened[0].received == []


def test_one_modules_sockets_are_capped_per_worker(monkeypatch, opened):
    monkeypatch.setattr(http, "_sockets", http._Slots(1, "Too many open sockets to this app"))
    client = _client()
    with client.websocket_connect(f"{_root(_grant())}/ws") as first:
        with pytest.raises(WebSocketDenialResponse) as denied:
            with client.websocket_connect(f"{_root(_grant())}/ws"):
                pass
        assert denied.value.status_code == 503
        first.send_text("still")
        assert first.receive_text() == "STILL"
    _wait_for(lambda: not http._sockets.active)
    with client.websocket_connect(f"{_root(_grant())}/ws") as again:  # the slot is back
        again.send_text("a")
        assert again.receive_text() == "A"


def test_the_grant_is_checked_again_every_60_seconds(monkeypatch, opened):
    """A fake clock: each tick is 60 s. The grant is valid at the first tick,
    revoked at the second, and the socket closes with 1008 both ways."""
    tick = threading.Event()
    waits: list[float] = []

    async def clock(seconds: float) -> None:
        waits.append(seconds)
        if seconds != http.GRANT_RECHECK_SECONDS:
            return
        while not tick.is_set():
            await asyncio.sleep(0.01)
        tick.clear()

    monkeypatch.setattr(http, "_sleep", clock)
    grant = _grant(user_id="u-recheck")
    with _client().websocket_connect(f"{_root(grant)}/ws") as ws:
        tick.set()  # 60 s: still valid
        _wait_for(lambda: waits.count(60.0) == 2)
        ws.send_text("a")
        assert ws.receive_text() == "A"
        with use_call_context(
            CallContext(principal=service_account("api"), on_behalf_of=user("u-recheck"))
        ):
            IAM.revoke_key("u-recheck", grant.split("_")[2])
        tick.set()  # 120 s: revoked
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_text()
        assert closed.value.code == 1008
    assert set(waits) == {60.0}
    _wait_for(lambda: opened[0].closed_with == [(1008, http._EXPIRED)])


def test_the_websocket_log_lines_hide_the_grant():
    grant = _grant()
    for message, args in [
        ('%s - "WebSocket %s" [accepted]', ("127.0.0.1:1", f"{_root(grant)}/ws?token=t&a=1")),
        ('%s - "WebSocket %s" 403', ("127.0.0.1:1", f"{_root(grant)}/ws?token=t&a=1")),
        ('%s - "WebSocket %s" %d', ("127.0.0.1:1", f"{_root(grant)}/ws?token=t&a=1", 401)),
    ]:
        record = logging.LogRecord("uvicorn.error", logging.INFO, __file__, 1, message, args, None)
        assert http.RedactWebSocketGrantFilter().filter(record)
        assert grant not in record.getMessage()
        assert (
            "/app-remote/[grant]/acme.research/console/ws?token=[redacted]&a=1"
            in record.getMessage()
        )


def test_the_filters_are_on_the_loggers_uvicorn_writes_to(monkeypatch):
    access, error = logging.getLogger("uvicorn.access"), logging.getLogger("uvicorn.error")
    monkeypatch.setattr(access, "filters", [])
    monkeypatch.setattr(error, "filters", [])
    http.redact_grants_in_access_log()
    http.redact_grants_in_access_log()  # once each
    assert [type(f) for f in access.filters] == [http.RedactGrantFilter]
    assert [type(f) for f in error.filters] == [http.RedactWebSocketGrantFilter]
    # Another line of uvicorn.error is left as it is.
    record = logging.LogRecord(
        "uvicorn.error", logging.INFO, __file__, 1, "Started server process [%d]", (42,), None
    )
    assert http.RedactWebSocketGrantFilter().filter(record) and record.args == (42,)


def test_a_grant_check_that_fails_is_tried_again_before_it_closes(monkeypatch, opened):
    """IAM errors at two ticks keep the socket open; three in a row close it
    with 1011. One IAM error never closes every socket of a worker at once."""
    tick = threading.Event()
    checks: list[str] = []
    real = http.read_remote_app_grant
    answers = iter(["fail", "fail", "ok", "fail", "fail", "fail"])

    async def clock(seconds: float) -> None:
        if seconds != http.GRANT_RECHECK_SECONDS:
            return
        while not tick.is_set():
            await asyncio.sleep(0.01)
        tick.clear()

    def flaky(grant: str):
        answer = next(answers)
        checks.append(answer)
        if answer == "fail":
            raise RuntimeError("IAM is not there")
        return real(grant)

    monkeypatch.setattr(http, "_sleep", clock)
    grant = _grant()
    with _client().websocket_connect(f"{_root(grant)}/ws") as ws:
        monkeypatch.setattr(http, "read_remote_app_grant", flaky)
        for count in (1, 2, 3):  # fail, fail, ok
            tick.set()
            _wait_for(lambda count=count: len(checks) == count)
        ws.send_text("a")
        assert ws.receive_text() == "A"
        for count in (4, 5):  # fail, fail: still open
            tick.set()
            _wait_for(lambda count=count: len(checks) == count)
        ws.send_text("b")
        assert ws.receive_text() == "B"
        tick.set()  # the third failure in a row
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_text()
        assert closed.value.code == 1011


class StuckSocket(EchoSocket):
    """A module whose queue is full: a send waits until the socket closes."""

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.closed_when_send_ended: list[bool] = []
        self.sending = threading.Event()

    async def send(self, message: SocketMessage) -> None:
        self.sending.set()
        try:
            await asyncio.Event().wait()
        finally:
            self.closed_when_send_ended.append(bool(self.closed_with))


def test_the_module_gets_the_real_close_before_a_waiting_send_is_cut_off(monkeypatch):
    """The grant is revoked while the browser's send waits at the module.
    The module gets 1008 first; only then is the waiting send stopped (so it
    adds no close of its own, such as 1011 "cut off")."""
    tick = threading.Event()
    sockets: list[StuckSocket] = []

    async def clock(seconds: float) -> None:
        if seconds != http.GRANT_RECHECK_SECONDS:
            return
        while not tick.is_set():
            await asyncio.sleep(0.01)
        tick.clear()

    async def open_socket(request: SocketRequest) -> StuckSocket:
        socket = StuckSocket(request, "", ())
        sockets.append(socket)
        return socket

    monkeypatch.setattr(http, "_sleep", clock)
    _directory(monkeypatch, open_socket)
    grant = _grant(user_id="u-stuck")
    with _client().websocket_connect(f"{_root(grant)}/ws") as ws:
        ws.send_bytes(b"x" * 100)
        _wait_for(sockets[0].sending.is_set)
        with use_call_context(
            CallContext(principal=service_account("api"), on_behalf_of=user("u-stuck"))
        ):
            IAM.revoke_key("u-stuck", grant.split("_")[2])
        tick.set()
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_text()
        assert closed.value.code == 1008
    _wait_for(lambda: sockets[0].closed_when_send_ended == [True])
    assert sockets[0].closed_with == [(1008, http._EXPIRED)]

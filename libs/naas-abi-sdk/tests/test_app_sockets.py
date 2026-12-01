"""WebSockets through a module's ASGI app (AppHost), over a real nats-server.

Each test plays Nexus: it holds the browser's frames (FrameSource), opens the
socket on the app's ``.ws`` subject and pulls the app's frames (FrameReader).
"""

import asyncio
import json
import shutil
import socket
import subprocess
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from naas_abi_proto.app.v1 import app_pb2 as pb
from naas_abi_proto.discovery.v1 import discovery_pb2 as discovery_pb
from nats.errors import NoRespondersError

from naas_abi_sdk import app_frames
from naas_abi_sdk.app_frames import FrameReader, FrameSource
from naas_abi_sdk.app_host import AppHost, open_socket, socket_subject
from naas_abi_sdk.apps import read_app
from naas_abi_sdk.transport import RPCError, Transport

pytestmark = pytest.mark.skipif(
    shutil.which("nats-server") is None, reason="nats-server not installed"
)
fastapi = pytest.importorskip("fastapi")
from fastapi import WebSocket, WebSocketDisconnect

ROOT = "/app-remote/g/acme.research/console"


@pytest.fixture
def broker():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    process = subprocess.Popen(
        ["nats-server", "-a", "127.0.0.1", "-p", str(port)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.time() + 5
    while time.time() < deadline:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.05)
    yield f"nats://127.0.0.1:{port}"
    process.terminate()
    process.wait(timeout=5)


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(app_frames, "KEEPALIVE_SECONDS", 0.3)
    monkeypatch.setattr(app_frames, "PULL_TIMEOUT_SECONDS", 0.8)
    monkeypatch.setattr(app_frames, "NO_RESPONDERS_SECONDS", 0.5)
    monkeypatch.setattr(app_frames, "LINGER_SECONDS", 0.5)


def test_the_subject_is_the_apps_with_ws():
    assert (
        socket_subject("acme", "sa1", "i-1", "console")
        == "abi.mod.acme.sa1.i-1.app.console.ws"
    )


def _app(seen):
    api = fastapi.FastAPI()

    @api.websocket("/ws/echo")
    async def echo(websocket: WebSocket):
        seen["scope"] = {
            key: websocket.scope[key]
            for key in ("type", "path", "root_path", "query_string", "scheme")
        }
        seen["abi"] = websocket.scope["abi"]
        seen["subprotocols"] = websocket.scope["subprotocols"]
        seen["headers"] = dict(websocket.headers)
        await websocket.accept(subprotocol="v2", headers=[(b"x-app", b"1")])
        try:
            while True:
                message = await websocket.receive()
                if message["type"] == "websocket.disconnect":
                    seen["disconnect"] = message["code"]
                    return
                if message.get("text") == "close":
                    await websocket.close(4000, "done")
                    return
                if message.get("text") is not None:
                    await websocket.send_text(message["text"].upper())
                else:
                    await websocket.send_bytes(message["bytes"][::-1])
        except asyncio.CancelledError:
            seen["cancelled"] = True
            raise

    @api.websocket("/ws/refuse")
    async def refuse(websocket: WebSocket):
        await websocket.close(4403, "not for you")

    @api.websocket("/ws/fail")
    async def fail(websocket: WebSocket):
        raise RuntimeError("broken")

    @api.websocket("/ws/listen")
    async def listen(websocket: WebSocket):
        await websocket.accept()
        try:
            await websocket.receive_text()
        except WebSocketDisconnect as exc:
            seen["disconnect"] = exc.code

    @api.websocket("/ws/flood")
    async def flood(websocket: WebSocket):
        """Sends until its send blocks (nobody pulls), then until it fails."""
        await websocket.accept()
        try:
            while True:
                await websocket.send_bytes(b"f" * 100_000)
                seen["sent"] = seen.get("sent", 0) + 1
        except WebSocketDisconnect as exc:
            seen["send_failed"] = exc.code

    @api.websocket("/ws/later")
    async def later(websocket: WebSocket):
        """Reads nothing until told, then everything."""
        await websocket.accept()
        await seen["read_now"].wait()
        seen["messages"] = []
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                seen["disconnect"] = message["code"]
                return
            seen["messages"].append(len(message["bytes"]))

    @api.websocket("/ws/large")
    async def large(websocket: WebSocket):
        await websocket.accept()
        try:
            await websocket.send_bytes(b"x" * 5000)
        except WebSocketDisconnect as exc:
            seen["send_failed"] = exc.code

    return api


def _session(transport, call=None):
    return SimpleNamespace(
        instance_id="i-1",
        service_account="sa1",
        lease_token="l" * 32,
        client=SimpleNamespace(
            transport=transport,
            project="acme",
            _call=call
            or AsyncMock(
                return_value=discovery_pb.AuthorizeAppResponse(
                    caller_identity="u-7",
                    caller_user_id="u-7",
                    caller_principal_id="sa_api",
                    caller_principal_kind="service_account",
                    caller_principal_name="api",
                )
            ),
        ),
    )


@asynccontextmanager
async def _module(url, tmp_path, app, call=None, **kwargs):
    folder = tmp_path / "apps" / "console"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "manifest.json").write_text(json.dumps({"name": "Console"}))
    transport = Transport(url, "module-token")
    host = AppHost(
        _session(transport, call), {"console": (read_app(folder), app)}, **kwargs
    )
    await host.start()
    try:
        yield host
    finally:
        await host.close()
        await transport.close()


class _Nexus:
    """Opens sockets as Nexus does, and keeps what it must stop."""

    def __init__(self, url):
        self.transport = Transport(
            url, "nexus-token", timeout=10, host_token=lambda sa: "nexus-host-token"
        )
        self.parts: list = []

    async def open(self, path, *, subprotocols=(), headers=(), user_id="forged"):
        nc = await self.transport.connect()
        browser = FrameSource(nc)
        await browser.start()
        self.parts.append(browser)
        request = pb.WebSocketOpen(
            app="console",
            path=path,
            query="a=1",
            root_path=ROOT,
            user_id=user_id,
            workspace_id="ws-1",
            subprotocols=list(subprotocols),
            frames_inbox=browser.inbox,
        )
        request.context.container = "abi:nexus:workspace/ws-1"
        for name, value in headers:
            request.headers.add(name=name, value=value)
        answer = await open_socket(
            self.transport, "acme", "i-1", request, service_account="sa1"
        )
        frames = None
        if answer.accepted:
            frames = FrameReader(nc, answer.frames_inbox)
            self.parts.append(frames)
        return answer, browser, frames

    async def close(self):
        for part in self.parts:
            await part.stop()
        await self.transport.close()


def test_a_websocket_route_gets_its_scope_and_frames_both_ways(broker, tmp_path):
    seen: dict = {}

    async def scenario():
        async with _module(broker, tmp_path, _app(seen)):
            nexus = _Nexus(broker)
            try:
                answer, browser, frames = await nexus.open(
                    "/ws/echo",
                    subprotocols=("v1", "v2"),
                    headers=(("user-agent", "test"), ("connection", "upgrade")),
                )
                assert answer.accepted and answer.subprotocol == "v2"
                assert [(h.name, h.value) for h in answer.headers] == [("x-app", "1")]
                await browser.send(b"hello", text=True)
                await browser.send(b"\x00\x01\x02")
                first, second = await frames.receive(), await frames.receive()
                assert (first.text, first.data) == (True, b"HELLO")
                assert (second.text, second.data) == (False, b"\x02\x01\x00")
                await browser.send(b"close", text=True)
                end = await frames.receive()
                assert (end.closed, end.code, end.reason) == (True, 4000, "done")
            finally:
                await nexus.close()

    asyncio.run(scenario())
    assert seen["scope"] == {
        "type": "websocket",
        "path": f"{ROOT}/ws/echo",
        "root_path": ROOT,
        "query_string": b"a=1",
        "scheme": "wss",
    }
    # The user is discovery's, never the request's.
    assert seen["abi"] == {
        "user_id": "u-7",
        "container": "abi:nexus:workspace/ws-1",
        "workspace_id": "ws-1",
        "principal": {"id": "sa_api", "kind": "service_account", "name": "api"},
    }
    assert seen["subprotocols"] == ["v1", "v2"]
    assert seen["headers"] == {"user-agent": "test"}  # no hop-by-hop header


def test_an_app_that_closes_before_it_accepts_refuses_the_socket(broker, tmp_path):
    async def scenario():
        async with _module(broker, tmp_path, _app({})):
            nexus = _Nexus(broker)
            try:
                answer, _, frames = await nexus.open("/ws/refuse")
                assert not answer.accepted and frames is None
                assert (answer.close_code, answer.close_reason) == (4403, "not for you")
                # A route the app does not have: Starlette refuses it too.
                missing, _, _ = await nexus.open("/ws/missing")
                assert not missing.accepted and missing.close_code == 1000
            finally:
                await nexus.close()

    asyncio.run(scenario())


def test_an_app_that_fails_before_it_accepts_is_an_app_error(broker, tmp_path):
    async def scenario():
        async with _module(broker, tmp_path, _app({})):
            nexus = _Nexus(broker)
            try:
                with pytest.raises(RPCError) as failed:
                    await nexus.open("/ws/fail")
                assert failed.value.code == "APP_ERROR"
            finally:
                await nexus.close()

    asyncio.run(scenario())


def test_a_caller_discovery_refuses_opens_nothing(broker, tmp_path):
    seen: dict = {}
    refused = AsyncMock(side_effect=RPCError("PERMISSION_DENIED", "no"))

    async def scenario():
        async with _module(broker, tmp_path, _app(seen), call=refused):
            nexus = _Nexus(broker)
            try:
                with pytest.raises(RPCError) as denied:
                    await nexus.open("/ws/echo")
                assert denied.value.code == "PERMISSION_DENIED"
                assert "scope" not in seen  # the app never ran
            finally:
                await nexus.close()

    asyncio.run(scenario())


def test_the_browsers_close_reaches_the_app_with_its_code(broker, tmp_path):
    seen: dict = {}

    async def scenario():
        async with _module(broker, tmp_path, _app(seen)) as host:
            nexus = _Nexus(broker)
            try:
                _, browser, _ = await nexus.open("/ws/listen")
                browser.send_close(1001, "tab closed")
                for _ in range(50):
                    if "disconnect" in seen and not host._sockets:
                        break
                    await asyncio.sleep(0.05)
                assert seen["disconnect"] == 1001
                assert not host._sockets  # its slot is free
            finally:
                await nexus.close()

    asyncio.run(scenario())


def test_when_nexus_is_gone_the_app_gets_a_disconnect(broker, tmp_path):
    seen: dict = {}

    async def scenario():
        async with _module(broker, tmp_path, _app(seen)):
            nexus = _Nexus(broker)
            try:
                await nexus.open("/ws/listen")
                for part in nexus.parts:  # Nexus's process stops
                    await part.stop()
                for _ in range(100):
                    if "disconnect" in seen:
                        break
                    await asyncio.sleep(0.05)
                assert seen["disconnect"] == 1006
            finally:
                await nexus.close()

    asyncio.run(scenario())


def test_messages_above_the_limit_close_the_socket_with_1009(broker, tmp_path):
    seen: dict = {}

    async def scenario():
        async with _module(broker, tmp_path, _app(seen), max_message_bytes=1000):
            nexus = _Nexus(broker)
            try:
                # From the browser: the app gets 1009, and so does Nexus.
                _, browser, frames = await nexus.open("/ws/listen")
                await browser.send(b"x" * 2000)
                end = await frames.receive()
                assert (end.closed, end.code) == (True, 1009)
                for _ in range(50):
                    if "disconnect" in seen:
                        break
                    await asyncio.sleep(0.05)
                assert seen["disconnect"] == 1009
                # From the app: its send fails, and Nexus gets 1009.
                _, _, frames = await nexus.open("/ws/large")
                end = await frames.receive()
                assert (end.closed, end.code) == (True, 1009)
                for _ in range(50):
                    if "send_failed" in seen:
                        break
                    await asyncio.sleep(0.05)
                assert seen["send_failed"] == 1006
            finally:
                await nexus.close()

    asyncio.run(scenario())


def test_one_socket_more_than_the_limit_is_refused(broker, tmp_path):
    async def scenario():
        async with _module(broker, tmp_path, _app({}), max_sockets=1) as host:
            nexus = _Nexus(broker)
            try:
                first, _, _ = await nexus.open("/ws/listen")
                assert first.accepted
                with pytest.raises(RPCError) as refused:
                    await nexus.open("/ws/listen")
                # Nexus tries another instance on this code.
                assert refused.value.code == "MODULE_UNAVAILABLE"
                assert len(host._sockets) == 1
            finally:
                await nexus.close()

    asyncio.run(scenario())


def test_draining_closes_open_sockets_with_1012(broker, tmp_path):
    seen: dict = {}

    async def scenario():
        async with _module(broker, tmp_path, _app(seen)) as host:
            nexus = _Nexus(broker)
            try:
                _, _, frames = await nexus.open("/ws/listen")
                draining = asyncio.create_task(host.drain(5))
                end = await asyncio.wait_for(frames.receive(), 3)
                assert (end.closed, end.code) == (True, 1012)
                await asyncio.wait_for(draining, 5)
                assert seen["disconnect"] == 1012 and not host._sockets
                # A drained host opens no more sockets.
                with pytest.raises((NoRespondersError, RPCError)):
                    await nexus.open("/ws/listen")
            finally:
                await nexus.close()

    asyncio.run(scenario())


def test_closing_ends_open_sockets_with_1001(broker, tmp_path):
    seen: dict = {}

    async def scenario():
        async with _module(broker, tmp_path, _app(seen)) as host:
            nexus = _Nexus(broker)
            try:
                _, _, frames = await nexus.open("/ws/listen")
                closing = asyncio.create_task(host.close())
                end = await asyncio.wait_for(frames.receive(), 3)
                assert (end.closed, end.code) == (True, 1001)
                await asyncio.wait_for(closing, 6)
                assert seen["disconnect"] == 1001
            finally:
                await nexus.close()

    asyncio.run(scenario())


def test_an_app_without_an_asgi_backend_takes_no_socket(broker, tmp_path):
    async def scenario():
        async with _module(broker, tmp_path, None):
            nexus = _Nexus(broker)
            try:
                with pytest.raises(NoRespondersError):
                    await nexus.open("/ws/echo")
            finally:
                await nexus.close()

    asyncio.run(scenario())


def test_a_frames_inbox_must_be_a_stream_inbox(broker, tmp_path):
    async def scenario():
        async with _module(broker, tmp_path, _app({})):
            nexus = Transport(
                broker, "nexus-token", timeout=5, host_token=lambda sa: "token"
            )
            try:
                request = pb.WebSocketOpen(
                    app="console", path="/ws/echo", frames_inbox="abi.svc.secret.v1.get"
                )
                with pytest.raises(RPCError) as refused:
                    await open_socket(
                        nexus, "acme", "i-1", request, service_account="sa1"
                    )
                assert refused.value.code == "INVALID_ARGUMENT"
            finally:
                await nexus.close()

    asyncio.run(scenario())


def test_a_drain_reaches_an_app_blocked_in_send(broker, tmp_path):
    """Nexus pulls nothing: the app's queue is full and its send waits. A
    drain still ends the socket at once: the send fails, and Nexus gets the
    queued frames, then 1012."""
    seen: dict = {}

    async def scenario():
        async with _module(broker, tmp_path, _app(seen)) as host:
            nexus = _Nexus(broker)
            try:
                _, _, frames = await nexus.open("/ws/flood")
                for _ in range(50):
                    sent = seen.get("sent", 0)
                    await asyncio.sleep(0.05)
                    if sent and seen.get("sent", 0) == sent:
                        break  # it stopped: its send waits for room
                started = time.monotonic()
                draining = asyncio.create_task(host.drain(10))
                await asyncio.sleep(0.2)
                assert "send_failed" in seen  # the drain reached the blocked send
                end = None  # Nexus reads, as it does while the socket is open
                while end is None or not end.closed:
                    end = await asyncio.wait_for(frames.receive(), 5)
                assert end.code == 1012  # after the frames already queued
                await asyncio.wait_for(draining, 10)
                assert time.monotonic() - started < 5
                assert seen["send_failed"] == 1006
            finally:
                await nexus.close()

    asyncio.run(scenario())


def test_a_browser_close_reaches_an_app_that_reads_late(broker, tmp_path):
    """The app reads nothing, its reader's queue is full, and the browser
    closes (Nexus sends the close, then stops pulling). The app later reads
    every message, then the browser's 1001, not 1006."""
    seen: dict = {"read_now": asyncio.Event()}

    async def scenario():
        seen["read_now"] = asyncio.Event()
        async with _module(broker, tmp_path, _app(seen)):
            nexus = _Nexus(broker)
            try:
                _, browser, frames = await nexus.open("/ws/later")
                for _ in range(5):
                    await browser.send(b"m" * 250_000)
                await asyncio.sleep(0.5)  # the module's reader is full
                browser.send_close(1001, "tab closed")
                await frames.stop()  # Nexus stops pulling the app's frames
                await asyncio.sleep(2)  # past the old one-second wait
                seen["read_now"].set()
                for _ in range(100):
                    if "disconnect" in seen:
                        break
                    await asyncio.sleep(0.05)
                assert seen["messages"] == [250_000] * 5
                assert seen["disconnect"] == 1001
            finally:
                await nexus.close()

    asyncio.run(scenario())

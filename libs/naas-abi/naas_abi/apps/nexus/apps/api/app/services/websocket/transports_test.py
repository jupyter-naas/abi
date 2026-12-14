"""Socket.IO on WebSocket only (#1797): with several API workers, a long-polling
session would need every poll on the worker that holds it (sticky sessions at the
proxy). The server refuses polling; a WebSocket opens, and offers no upgrade."""

from __future__ import annotations

import json

import httpx
import pytest
import socketio
from naas_abi.apps.nexus.apps.api.app.services.coordination.adapters.secondary.local_broadcast import (  # noqa: E501
    LocalBroadcast,
)
from naas_abi.apps.nexus.apps.api.app.services.websocket import runtime
from naas_abi.apps.nexus.apps.api.app.services.websocket.broadcast_manager import (
    BroadcastSocketIOManager,
    use_manager,
)
from starlette.testclient import TestClient


def _asgi() -> socketio.ASGIApp:
    # As ``mount_websocket`` mounts it: no path filtering of its own.
    return socketio.ASGIApp(runtime.sio, socketio_path=None)


def test_the_server_offers_the_websocket_transport_only() -> None:
    assert runtime.TRANSPORTS == ["websocket"]
    assert runtime.sio.eio.transports == ["websocket"]


@pytest.mark.asyncio
async def test_a_polling_handshake_is_refused() -> None:
    transport = httpx.ASGITransport(app=_asgi())
    async with httpx.AsyncClient(transport=transport, base_url="http://api.test") as client:
        response = await client.get("/socket.io/", params={"EIO": "4", "transport": "polling"})

    assert response.status_code == 400


def test_a_websocket_opens_without_an_upgrade_to_offer() -> None:
    with TestClient(_asgi()) as client:
        with client.websocket_connect(
            "/socket.io/?EIO=4&transport=websocket",
            # A browser's handshake names the upgrade; the test client does not.
            headers={"upgrade": "websocket"},
        ) as ws:
            packet = ws.receive_text()

    # Engine.IO's open packet: "0" then the handshake.
    assert packet.startswith("0")
    handshake = json.loads(packet[1:])
    assert handshake["sid"]
    assert handshake["upgrades"] == []


@pytest.mark.asyncio
async def test_the_cross_process_manager_keeps_the_transports() -> None:
    # S1's manager replaces the server's client manager, not its Engine.IO
    # server: the transports chosen at construction stay.
    server = socketio.AsyncServer(async_mode="asgi", transports=runtime.TRANSPORTS)
    use_manager(server, BroadcastSocketIOManager(LocalBroadcast()))
    try:
        assert isinstance(server.manager, BroadcastSocketIOManager)
        assert server.eio.transports == ["websocket"]
    finally:
        thread = getattr(server.manager, "thread", None)
        if thread is not None:
            thread.cancel()

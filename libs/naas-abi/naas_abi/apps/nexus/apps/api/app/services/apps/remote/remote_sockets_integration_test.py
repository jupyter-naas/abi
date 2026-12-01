"""A remote module app's WebSocket through Nexus, end to end.

A real ``nats-server``, an SDK module whose FastAPI app has a WebSocket route
(the real app host and frame transport), and Nexus's ``/app-remote/`` route on
a real HTTP server. A browser-like client opens the socket under a grant,
sends and gets text and binary frames, reads the scope's ``abi`` block, keeps
the socket through a reconnect of the module's NATS connection, and closes.
The grants are IAM's (in memory) and discovery's answer is a double.
"""

from __future__ import annotations

import asyncio
import json
import logging
import socket
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

pytest.importorskip("naas_abi_sdk")
from fastapi import FastAPI, WebSocket, WebSocketDisconnect  # noqa: E402
from naas_abi.apps.nexus.apps.api.app.services.apps.remote import http_routes as http  # noqa: E402
from naas_abi.apps.nexus.apps.api.app.services.apps.remote.adapters.discovery import (  # noqa: E402
    DiscoveryRemoteAppDirectory,
)
from naas_abi.apps.nexus.apps.api.app.services.apps.remote.grant import (  # noqa: E402
    mint_remote_app_grant,
)
from naas_abi.apps.nexus.apps.api.app.services.auth import credentials  # noqa: E402
from naas_abi_core.engine.nats_test_server import (  # noqa: E402
    native_nats_server,
    nats_server_binary,
)
from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import (  # noqa: E402
    IAMStoreMemory,
)
from naas_abi_core.services.iam.IAMService import IAMService  # noqa: E402

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(nats_server_binary() is None, reason="nats-server not installed"),
]

IAM = IAMService(IAMStoreMemory())
IAM.bootstrap()


@pytest.fixture(autouse=True)
def engine_iam():
    previous = credentials.configure_iam(lambda: IAM)
    yield IAM
    credentials.configure_iam(previous)


@pytest.fixture
def broker(tmp_path):
    with native_nats_server(tmp_path) as url:
        yield url


def _module_app() -> FastAPI:
    """The module's app: its WebSocket route echoes, and tells who it serves."""
    api = FastAPI()

    @api.websocket("/ws/echo")
    async def echo(websocket: WebSocket) -> None:
        await websocket.accept(subprotocol="term.v1")
        await websocket.send_json(
            {"abi": websocket.scope["abi"], "path": websocket.scope["path"]}
        )
        try:
            while True:
                message = await websocket.receive()
                if message["type"] == "websocket.disconnect":
                    return
                if message.get("text") == "close":
                    await websocket.close(4000, "done")
                    return
                if message.get("text") is not None:
                    await websocket.send_text(message["text"].upper())
                else:
                    await websocket.send_bytes(message["bytes"][::-1])
        except WebSocketDisconnect:
            return

    return api


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def _module(url: str, tmp_path):
    """An SDK module serving the app ``console`` over NATS; discovery (a
    double) verifies every caller as the user u-42."""
    from naas_abi_proto.discovery.v1 import discovery_pb2 as discovery_pb
    from naas_abi_sdk.app_host import AppHost
    from naas_abi_sdk.apps import read_app
    from naas_abi_sdk.transport import Transport

    folder = tmp_path / "apps" / "console"
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text(json.dumps({"name": "Console"}))
    transport = Transport(url, "module-token")
    session = SimpleNamespace(
        instance_id="i-1",
        service_account="sa1",
        lease_token="l" * 32,
        client=SimpleNamespace(
            transport=transport,
            project="acme",
            _call=AsyncMock(
                return_value=discovery_pb.AuthorizeAppResponse(
                    caller_identity="u-42",
                    caller_user_id="u-42",
                    caller_principal_id="sa_api",
                    caller_principal_kind="service_account",
                    caller_principal_name="api",
                )
            ),
        ),
    )
    host = AppHost(session, {"console": (read_app(folder), _module_app())})
    await host.start()
    return host, transport


def _nexus_directory(url: str):
    """Nexus's real discovery adapter, over a discovery double that lists the
    module's one READY instance."""
    from naas_abi_sdk.apps import AppDescriptor
    from naas_abi_sdk.discovery import ModuleInstance
    from naas_abi_sdk.transport import Transport

    instance = ModuleInstance(
        "acme.research",
        "i-1",
        "1.0",
        1,
        "READY",
        0.0,
        (),
        apps=(AppDescriptor("console", "Console"),),
        service_account="sa1",
    )

    class Discovery:
        async def list_modules(self, *, limit, after_instance_id):
            return (instance,), ""

    transport = Transport(url, "nexus-token", timeout=30, host_token=lambda sa: "host-token")
    return (
        DiscoveryRemoteAppDirectory(lambda: (Discovery(), transport, transport, "acme")),
        transport,
    )


async def _nexus_server(port: int):
    import uvicorn

    app = FastAPI()
    app.add_api_websocket_route(
        "/app-remote/{grant}/{module_id}/{app}/{path:path}", http.serve_remote_app_socket
    )
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, lifespan="off", log_config=None)
    )
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.02)
    return server, task


def test_a_module_app_opens_a_websocket_through_nexus(broker, tmp_path, monkeypatch, caplog):
    from websockets.asyncio.client import connect
    from websockets.exceptions import ConnectionClosed

    caplog.set_level(logging.INFO, logger="uvicorn.error")
    http.redact_grants_in_access_log()
    grant = mint_remote_app_grant(
        user_id="u-42", module_id="acme.research", app="console", workspace_id="ws-1"
    )
    port = _free_port()
    url = f"ws://127.0.0.1:{port}/app-remote/{grant}/acme.research/console/ws/echo"

    async def scenario():
        host, module_transport = await _module(broker, tmp_path)
        directory, nexus_transport = _nexus_directory(broker)
        monkeypatch.setattr(http, "get_remote_app_directory", lambda: directory)
        server, serving = await _nexus_server(port)
        try:
            async with connect(url, subprotocols=["term.v1"], open_timeout=10) as ws:
                assert ws.subprotocol == "term.v1"
                hello = json.loads(await asyncio.wait_for(ws.recv(), 10))
                assert hello["path"] == (
                    f"/app-remote/{grant}/acme.research/console/ws/echo"
                )
                assert hello["abi"]["user_id"] == "u-42"
                assert hello["abi"]["principal"] == {
                    "id": "sa_api",
                    "kind": "service_account",
                    "name": "api",
                }
                await ws.send("hello")
                assert await asyncio.wait_for(ws.recv(), 10) == "HELLO"
                await ws.send(b"\x00\x01\x02")
                assert await asyncio.wait_for(ws.recv(), 10) == b"\x02\x01\x00"
                large = bytes(range(256)) * 2048  # 512 KiB: in parts over NATS
                await ws.send(large)
                assert await asyncio.wait_for(ws.recv(), 20) == large[::-1]

                # The engine ends the module's connection (an IAM change):
                # nats-py reconnects, and the socket stays open.
                nc = await module_transport.connect()
                reconnects = nc.stats["reconnects"]
                await nc._process_op_err(ConnectionResetError("kicked"))
                for _ in range(200):
                    if nc.stats["reconnects"] > reconnects and nc.is_connected:
                        break
                    await asyncio.sleep(0.05)
                assert nc.stats["reconnects"] > reconnects
                await ws.send("after the reconnect")
                assert await asyncio.wait_for(ws.recv(), 20) == "AFTER THE RECONNECT"
                await ws.send(b"ab")
                assert await asyncio.wait_for(ws.recv(), 20) == b"ba"

                await ws.send("close")
                with pytest.raises(ConnectionClosed) as closed:
                    await asyncio.wait_for(ws.recv(), 10)
                assert (closed.value.rcvd.code, closed.value.rcvd.reason) == (4000, "done")
            for _ in range(100):
                if not host._sockets:
                    break
                await asyncio.sleep(0.05)
            assert not host._sockets  # the app returned: its slot is free
        finally:
            server.should_exit = True
            await serving
            await host.close()
            await module_transport.close()
            await nexus_transport.close()

    asyncio.run(scenario())
    lines = [r.getMessage() for r in caplog.records if r.name == "uvicorn.error"]
    assert any('"WebSocket /app-remote/[grant]/acme.research/console/ws/echo"' in m for m in lines)
    assert not any(grant in m for m in lines)

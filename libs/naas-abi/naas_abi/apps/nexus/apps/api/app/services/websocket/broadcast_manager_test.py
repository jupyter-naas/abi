"""Socket.IO rooms across API processes (#1795): two servers, each with its own
``BroadcastSocketIOManager`` on one shared broadcast, stand in for two processes. An
emit to a room in one reaches the room's socket held by the other."""

from __future__ import annotations

import asyncio

import pytest
import socketio
from naas_abi.apps.nexus.apps.api.app.services.coordination.adapters.secondary.local_broadcast import (  # noqa: E501
    LocalBroadcast,
)
from naas_abi.apps.nexus.apps.api.app.services.websocket.broadcast_manager import (
    BroadcastSocketIOManager,
    use_manager,
)


class Process:
    """A server whose sockets are recorded instead of written to the network."""

    def __init__(self, bus: LocalBroadcast) -> None:
        self.server = socketio.AsyncServer(async_mode="asgi")
        use_manager(self.server, BroadcastSocketIOManager(bus))
        self.sent: list[tuple[str, str]] = []

        async def send(eio_sid, packet):  # noqa: ANN001, ANN202
            self.sent.append((eio_sid, packet.data))

        self.server._send_eio_packet = send  # type: ignore[method-assign]

    async def socket_in(self, room: str, eio_sid: str) -> str:
        sid = self.server.manager.connect(eio_sid, "/")
        if asyncio.iscoroutine(sid):
            sid = await sid
        await self.server.manager.enter_room(sid, "/", room, eio_sid=eio_sid)
        return sid

    def stop(self) -> None:
        thread = getattr(self.server.manager, "thread", None)
        if thread is not None:
            thread.cancel()


async def _until(check, timeout: float = 5.0) -> None:  # noqa: ANN001
    deadline = asyncio.get_running_loop().time() + timeout
    while not check():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("timed out")
        await asyncio.sleep(0.01)


@pytest.mark.asyncio
async def test_an_emit_reaches_the_room_in_every_process() -> None:
    bus = LocalBroadcast()
    first, second = Process(bus), Process(bus)
    try:
        await asyncio.sleep(0)  # the listeners subscribe
        await second.socket_in("workspace:ws-1", "eio-b")
        await first.socket_in("workspace:ws-1", "eio-a")
        await second.socket_in("workspace:ws-2", "eio-c")

        await first.server.emit("chat.ingestion.status", {"job_id": "j1"}, room="workspace:ws-1")

        await _until(lambda: second.sent and first.sent)
        await asyncio.sleep(0.05)
        assert [sid for sid, _ in first.sent] == ["eio-a"]
        assert [sid for sid, _ in second.sent] == ["eio-b"]  # once, and not ws-2's
        assert "chat.ingestion.status" in second.sent[0][1]
    finally:
        first.stop()
        second.stop()


@pytest.mark.asyncio
async def test_alone_a_process_reaches_its_own_sockets() -> None:
    first, second = Process(LocalBroadcast()), Process(LocalBroadcast())
    try:
        await asyncio.sleep(0)
        await first.socket_in("admin_events", "eio-a")
        await second.socket_in("admin_events", "eio-b")

        await first.server.emit("platform_event", {"n": 1}, room="admin_events")

        await _until(lambda: first.sent)
        await asyncio.sleep(0.05)
        assert second.sent == []
    finally:
        first.stop()
        second.stop()

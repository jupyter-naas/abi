"""Socket.IO rooms across API processes (#1795): a client manager on the
coordination's ``BroadcastPort``.

python-socketio's ``AsyncPubSubManager`` sends each emit (and each room change or
disconnect of a socket held by another process) on a channel every server hears,
and each server emits to its own sockets of the room. This one sends on the
broadcast instead of Redis or AMQP: the engine's bus (core NATS) once the
coordination started, so a status emitted by the process that ran a job reaches the
uploader's socket wherever it is connected. Messages are JSON, small, and may be
lost while the bus restarts (as a socket's own events may).

``use_manager`` puts it on the server (the lifespan, before any socket connects) and
starts its listener on the running loop.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.coordination.port import BroadcastPort
from socketio.async_pubsub_manager import AsyncPubSubManager

CHANNEL = "socketio"


class BroadcastSocketIOManager(AsyncPubSubManager):
    name = "nexus-broadcast"

    def __init__(self, broadcast: BroadcastPort, *, channel: str = CHANNEL) -> None:
        super().__init__(channel=channel)
        self._broadcast = broadcast
        self._queue: asyncio.Queue[bytes] | None = None

    async def _publish(self, data: Any) -> None:
        payload = self.json.dumps(data).encode()
        # The bus's publish may block on the broker: off the event loop.
        await asyncio.to_thread(self._broadcast.publish, self.channel, payload)

    async def _listen(self) -> AsyncIterator[bytes]:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[bytes] = asyncio.Queue()
        self._queue = queue

        def heard(payload: bytes) -> None:
            try:
                loop.call_soon_threadsafe(queue.put_nowait, payload)
            except RuntimeError:  # the loop is closed: shutting down
                pass

        self._broadcast.subscribe(self.channel, heard)
        while True:
            yield await queue.get()


def use_manager(server: Any, manager: AsyncPubSubManager) -> None:
    """Make ``manager`` the server's and start listening (in a running loop)."""
    manager.set_server(server)
    server.manager = manager
    server.manager_initialized = True
    manager.initialize()


__all__ = ["CHANNEL", "BroadcastSocketIOManager", "use_manager"]

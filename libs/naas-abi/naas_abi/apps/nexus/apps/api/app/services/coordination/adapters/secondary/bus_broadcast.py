"""``BroadcastPort`` on the engine's bus (``BusService`` pub/sub).

On a NATS engine the bus's pub/sub is core NATS: every subscriber of a subject gets
each message, nothing is stored, a process not subscribed at the time misses it.
The subject is ``nexus.coordination.<channel>`` (``TOPIC`` and the channel as the
routing key). Each ``subscribe`` is one consumer thread of the bus; its handler runs
there.
"""

from __future__ import annotations

from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.coordination.port import BroadcastPort, Handler
from naas_abi_core import logger

TOPIC = "nexus.coordination"


class BusBroadcast(BroadcastPort):
    def __init__(self, bus: Any, *, topic: str = TOPIC) -> None:
        self._bus = bus
        self._topic = topic
        self._closed = False

    def publish(self, channel: str, payload: bytes) -> None:
        if self._closed:
            return
        self._bus.publish(self._topic, channel, payload)

    def subscribe(self, channel: str, handler: Handler) -> None:
        def deliver(payload: bytes) -> None:
            if self._closed:
                raise StopIteration  # ends this consumer at its next message
            try:
                handler(payload)
            except Exception as exc:  # noqa: BLE001 - the consumer goes on
                logger.warning(f"Broadcast handler on {channel!r} failed: {exc!r}")

        self._bus.subscribe(self._topic, channel, deliver)

    def close(self) -> None:
        self._closed = True

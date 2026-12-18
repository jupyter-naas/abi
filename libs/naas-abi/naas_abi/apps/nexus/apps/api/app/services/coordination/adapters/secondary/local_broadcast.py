"""``BroadcastPort`` in one process: what is published reaches this process's
subscribers, on the publishing thread. The fallback when the engine has no bus, and
the "bus" two services share in a test standing in for two processes."""

from __future__ import annotations

import threading

from naas_abi.apps.nexus.apps.api.app.services.coordination.port import BroadcastPort, Handler
from naas_abi_core import logger


class LocalBroadcast(BroadcastPort):
    def __init__(self) -> None:
        self._handlers: dict[str, list[Handler]] = {}
        self._lock = threading.Lock()
        self._closed = False

    def publish(self, channel: str, payload: bytes) -> None:
        with self._lock:
            handlers = [] if self._closed else list(self._handlers.get(channel, ()))
        for handler in handlers:
            try:
                handler(payload)
            except Exception as exc:  # noqa: BLE001 - one subscriber never stops the others
                logger.warning(f"Broadcast handler on {channel!r} failed: {exc!r}")

    def subscribe(self, channel: str, handler: Handler) -> None:
        with self._lock:
            self._handlers.setdefault(channel, []).append(handler)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._handlers.clear()

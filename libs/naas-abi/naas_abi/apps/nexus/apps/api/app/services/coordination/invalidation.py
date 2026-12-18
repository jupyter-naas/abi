"""Caches that every API process drops together (#1795).

A cache registers what to drop per channel (``on``). ``invalidate(channel, key)``
drops it in this process at once and tells the other processes, which drop theirs
when they hear it; ``tell_others`` only tells them (the caller dropped its own, an
instance's). A process ignores what it sent itself (``origin``).

The message goes out on ``BroadcastPort``: the engine's bus once ``attach`` gave it
one (``coordination.runtime.start_coordination``), ``LocalBroadcast`` before (one
process: nothing to tell). Sending never blocks or fails the caller: it is handed
to one background thread, and a failure is logged. A message that is lost leaves
each cache to its own TTL, the bound it had before (ADR
``20261204_nexus_multi_process_state``).

A handler gets the key (a workspace id, a graph IRI...) or None for "everything".
Handlers run on the bus's thread: they drop entries, nothing slower.
"""

from __future__ import annotations

import json
import threading
import uuid
from collections.abc import Callable
from concurrent.futures import Executor, ThreadPoolExecutor

from naas_abi.apps.nexus.apps.api.app.services.coordination.adapters.secondary.local_broadcast import (  # noqa: E501
    LocalBroadcast,
)
from naas_abi.apps.nexus.apps.api.app.services.coordination.port import BroadcastPort
from naas_abi_core import logger

Drop = Callable[[str | None], None]

# Every channel is under this prefix on the broadcast.
CHANNEL_PREFIX = "invalidate."


class CacheInvalidation:
    def __init__(
        self,
        broadcast: BroadcastPort | None = None,
        *,
        origin: str | None = None,
        sender: Executor | None = None,
    ) -> None:
        self.origin = origin or uuid.uuid4().hex
        self._handlers: dict[str, list[Drop]] = {}
        self._lock = threading.Lock()
        self._broadcast: BroadcastPort = broadcast or LocalBroadcast()
        self._sender = sender
        self._subscribed: set[str] = set()

    # -- wiring -----------------------------------------------------------------------

    def attach(self, broadcast: BroadcastPort) -> None:
        """Send and hear on ``broadcast`` from now on (every channel registered so far,
        and those registered later)."""
        with self._lock:
            self._broadcast = broadcast
            self._subscribed = set()
            channels = list(self._handlers)
        for channel in channels:
            self._subscribe(channel)

    def detach(self) -> None:
        """Back to this process alone (shutdown, tests)."""
        self.attach(LocalBroadcast())

    def on(self, channel: str, drop: Drop) -> Drop:
        """Run ``drop(key)`` when ``channel`` is invalidated here or elsewhere."""
        with self._lock:
            self._handlers.setdefault(channel, []).append(drop)
        self._subscribe(channel)
        return drop

    def _subscribe(self, channel: str) -> None:
        with self._lock:
            if channel in self._subscribed:
                return
            self._subscribed.add(channel)
            broadcast = self._broadcast
        broadcast.subscribe(CHANNEL_PREFIX + channel, lambda payload: self._heard(channel, payload))

    # -- invalidating -----------------------------------------------------------------

    def invalidate(self, channel: str, key: str | None = None) -> None:
        """Drop ``key`` (None: everything) of ``channel`` here, then in every process."""
        self._run(channel, key)
        self.tell_others(channel, key)

    def tell_others(self, channel: str, key: str | None = None) -> None:
        """Have the other processes drop ``key`` of ``channel``; this one is left as it is."""
        payload = json.dumps({"origin": self.origin, "key": key}).encode()
        with self._lock:
            broadcast = self._broadcast
        if type(broadcast) is LocalBroadcast and self._sender is None:
            # No other process to tell, unless a test shares this "bus": in line.
            self._send(broadcast, channel, payload)
            return
        self._sender_executor().submit(self._send, broadcast, channel, payload)

    def _sender_executor(self) -> Executor:
        with self._lock:
            if self._sender is None:
                self._sender = ThreadPoolExecutor(
                    max_workers=1, thread_name_prefix="nexus-invalidation"
                )
            return self._sender

    @staticmethod
    def _send(broadcast: BroadcastPort, channel: str, payload: bytes) -> None:
        try:
            broadcast.publish(CHANNEL_PREFIX + channel, payload)
        except Exception as exc:  # noqa: BLE001 - the others fall back on their TTL
            logger.warning(f"Cache invalidation {channel!r} not sent: {exc!r}")

    def _heard(self, channel: str, payload: bytes) -> None:
        try:
            message = json.loads(payload)
            origin, key = message["origin"], message.get("key")
        except (ValueError, KeyError, TypeError):
            logger.warning(f"Cache invalidation {channel!r}: unreadable message ignored")
            return
        if origin == self.origin:
            return
        self._run(channel, key if isinstance(key, str) else None)

    def _run(self, channel: str, key: str | None) -> None:
        with self._lock:
            handlers = list(self._handlers.get(channel, ()))
        for drop in handlers:
            try:
                drop(key)
            except Exception as exc:  # noqa: BLE001 - one cache never keeps another stale
                logger.warning(f"Cache invalidation {channel!r} failed in {drop!r}: {exc!r}")


__all__ = ["CHANNEL_PREFIX", "CacheInvalidation", "Drop"]

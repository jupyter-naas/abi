"""Live fan-out of stored events: in memory, and on the bus.

The bus adapter publishes each event on topic ``agent_session`` with the
session id as routing key. Each process subscribes once, to every key of the
topic (``#``), on its first ``subscribe``, and hands each message to the local
subscribers of its session: one bus subscription per process, not one per
stream (a bus subscription can end only when a message arrives).
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from datetime import datetime
from typing import Any

from naas_abi_core import logger
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    EventKind,
    LivePublisher,
    SessionEvent,
    Subscription,
)

TOPIC = "agent_session"


def encode_event(event: SessionEvent) -> bytes:
    return json.dumps(
        {
            "session_id": event.session_id,
            "seq": event.seq,
            "at": event.at.isoformat(),
            "turn_id": event.turn_id,
            "kind": event.kind.value,
            "data": event.data,
        },
        separators=(",", ":"),
        default=str,
    ).encode()


def decode_event(payload: bytes) -> SessionEvent:
    data = json.loads(payload)
    return SessionEvent(
        session_id=data["session_id"],
        seq=int(data["seq"]),
        at=datetime.fromisoformat(data["at"]),
        turn_id=data.get("turn_id"),
        kind=EventKind(data["kind"]),
        data=data.get("data") or {},
    )


class _Fanout:
    """Local subscribers by session id."""

    def __init__(self) -> None:
        self._subscribers: dict[str, dict[int, Callable[[SessionEvent], None]]] = {}
        self._lock = threading.Lock()
        self._next = 0

    def add(self, session_id: str, callback: Callable[[SessionEvent], None]) -> int:
        with self._lock:
            self._next += 1
            self._subscribers.setdefault(session_id, {})[self._next] = callback
            return self._next

    def remove(self, session_id: str, key: int) -> None:
        with self._lock:
            callbacks = self._subscribers.get(session_id)
            if callbacks is not None:
                callbacks.pop(key, None)
                if not callbacks:
                    del self._subscribers[session_id]

    def deliver(self, event: SessionEvent) -> None:
        with self._lock:
            callbacks = list(self._subscribers.get(event.session_id, {}).values())
        for callback in callbacks:
            try:
                callback(event)
            except Exception as exc:  # noqa: BLE001 - one subscriber never stops another
                logger.warning(f"agent_session: a live subscriber failed: {exc}")


class _FanoutSubscription(Subscription):
    def __init__(self, fanout: _Fanout, session_id: str, key: int) -> None:
        self._fanout, self._session_id, self._key = fanout, session_id, key

    def close(self) -> None:
        self._fanout.remove(self._session_id, self._key)


class LivePublisherInMemoryAdapter(LivePublisher):
    """In this process only (tests, one-process development)."""

    def __init__(self) -> None:
        self._fanout = _Fanout()
        self.published: list[SessionEvent] = []
        self.drop: Callable[[SessionEvent], bool] = lambda event: False

    def publish(self, event: SessionEvent) -> None:
        self.published.append(event)
        if not self.drop(event):  # tests drop messages, as a bus can
            self._fanout.deliver(event)

    def subscribe(
        self, session_id: str, callback: Callable[[SessionEvent], None]
    ) -> Subscription:
        return _FanoutSubscription(
            self._fanout, session_id, self._fanout.add(session_id, callback)
        )


class LivePublisherBusAdapter(LivePublisher):
    """On the engine's bus service: topic ``agent_session``, key = session id."""

    def __init__(self, bus: Any = None) -> None:
        self._bus = bus
        self._fanout = _Fanout()
        self._subscribed = False
        self._lock = threading.Lock()

    def wire_services(self, services: Any) -> None:
        if services.bus_available():
            self._bus = services.bus

    def publish(self, event: SessionEvent) -> None:
        if self._bus is None:
            return
        try:
            self._bus.publish(TOPIC, event.session_id, encode_event(event))
        except Exception as exc:  # noqa: BLE001 - live is best effort
            logger.warning(f"agent_session: live publish failed: {exc}")

    def _on_message(self, payload: bytes) -> None:
        try:
            event = decode_event(payload)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"agent_session: unreadable live message: {exc}")
            return
        self._fanout.deliver(event)

    def subscribe(
        self, session_id: str, callback: Callable[[SessionEvent], None]
    ) -> Subscription:
        with self._lock:
            if not self._subscribed and self._bus is not None:
                self._bus.subscribe(TOPIC, "#", self._on_message)
                self._subscribed = True
        return _FanoutSubscription(
            self._fanout, session_id, self._fanout.add(session_id, callback)
        )

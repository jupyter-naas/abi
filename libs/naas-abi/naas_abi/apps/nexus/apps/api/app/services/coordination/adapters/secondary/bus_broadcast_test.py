"""``BusBroadcast`` on the engine's bus: the subject it uses, fan-out to every process,
and a closed broadcast that stops delivering. The bus is a fake with the pub/sub
semantics of ``BusService`` (every subscriber of a topic and routing key gets each
message)."""

from __future__ import annotations

from collections.abc import Callable

from naas_abi.apps.nexus.apps.api.app.services.coordination.adapters.secondary.bus_broadcast import (  # noqa: E501
    TOPIC,
    BusBroadcast,
)
from naas_abi.apps.nexus.apps.api.app.services.coordination.invalidation import CacheInvalidation


class FakeBus:
    def __init__(self) -> None:
        self.published: list[tuple[str, str, bytes]] = []
        self._subscribers: list[tuple[str, str, Callable[[bytes], None]]] = []

    def publish(self, topic: str, routing_key: str, payload: bytes) -> None:
        self.published.append((topic, routing_key, payload))
        for sub_topic, sub_key, callback in list(self._subscribers):
            if (sub_topic, sub_key) == (topic, routing_key):
                try:
                    callback(payload)
                except StopIteration:
                    self._subscribers.remove((sub_topic, sub_key, callback))

    def subscribe(self, topic: str, routing_key: str, callback: Callable[[bytes], None]) -> None:
        self._subscribers.append((topic, routing_key, callback))


def test_messages_go_out_on_the_coordination_topic() -> None:
    bus = FakeBus()
    heard: list[bytes] = []
    BusBroadcast(bus).subscribe("invalidate.iam.offers", heard.append)

    BusBroadcast(bus).publish("invalidate.iam.offers", b"x")

    assert bus.published == [(TOPIC, "invalidate.iam.offers", b"x")]
    assert heard == [b"x"]


def test_every_process_on_the_bus_drops_its_cache() -> None:
    bus = FakeBus()

    class Process:
        def __init__(self) -> None:
            self.invalidation = CacheInvalidation(BusBroadcast(bus), sender=_Inline())
            self.offers = {"c": 1}
            self.invalidation.on("iam.offers", lambda _key: self.offers.clear())

    processes = [Process(), Process(), Process()]

    processes[0].invalidation.invalidate("iam.offers")

    assert [p.offers for p in processes] == [{}, {}, {}]


def test_a_closed_broadcast_delivers_nothing_more() -> None:
    bus = FakeBus()
    broadcast = BusBroadcast(bus)
    heard: list[bytes] = []
    broadcast.subscribe("c", heard.append)

    broadcast.close()
    BusBroadcast(bus).publish("c", b"late")
    broadcast.publish("c", b"never sent")

    assert heard == []
    assert [p for _, _, p in bus.published] == [b"late"]


def test_a_failing_handler_keeps_the_consumer() -> None:
    bus = FakeBus()
    broadcast = BusBroadcast(bus)
    heard: list[bytes] = []

    def handler(payload: bytes) -> None:
        heard.append(payload)
        raise RuntimeError("boom")

    broadcast.subscribe("c", handler)
    broadcast.publish("c", b"1")
    broadcast.publish("c", b"2")

    assert heard == [b"1", b"2"]


class _Inline:
    def submit(self, fn, *args):  # noqa: ANN001, ANN202
        fn(*args)

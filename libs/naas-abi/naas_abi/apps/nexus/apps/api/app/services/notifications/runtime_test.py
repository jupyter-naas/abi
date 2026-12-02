"""The live relay: a bus message reaches the Socket.IO room of its recipient only, with
only the expected fields; the gate follows the platform's offer."""

from __future__ import annotations

import asyncio
import json
import time

import pytest
from naas_abi.apps.nexus.apps.api.app.core.config import FeatureFlagsConfig
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.notifications import runtime
from naas_abi_core.services.bus.adapters.secondary.PythonQueueAdapter import PythonQueueAdapter
from naas_abi_core.services.notification.adapters.secondary.NotificationEngineAdapters import (
    BusLivePublisher,
)
from naas_abi_core.services.notification.NotificationPorts import Counts


class Emits:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict, str]] = []

    async def __call__(self, event: str, data: dict, room: str) -> None:
        self.calls.append((event, data, room))


def message(**values) -> bytes:
    body = {
        "recipient": "usr_ana",
        "change": "created",
        "id": "a1b2c3",
        "counts": {"open_waits": 1, "unread": 2},
        **values,
    }
    return json.dumps(body).encode()


def test_a_message_of_the_expected_form_keeps_only_its_fields() -> None:
    found = runtime.relayed(message(title="Approve the plan", link="/x"))
    assert found == (
        "usr_ana",
        {"change": "created", "id": "a1b2c3", "counts": {"open_waits": 1, "unread": 2}},
    )
    assert runtime.relayed(message(id=None))[1]["id"] is None


@pytest.mark.parametrize(
    "payload",
    [
        b"not json",
        b"[1, 2]",
        message(recipient=""),
        message(recipient="usr_ana ana"),
        message(recipient="*"),
        message(recipient=None),
        message(change="deleted"),
        message(id="../x"),
        message(id=3),
        message(counts=None),
        message(counts={"open_waits": -1, "unread": 0}),
        message(counts={"open_waits": True, "unread": 0}),
        message(counts={"open_waits": 1}),
    ],
)
def test_a_message_of_another_form_is_dropped(payload) -> None:
    assert runtime.relayed(payload) is None


def test_relay_emits_to_the_recipients_room_only() -> None:
    emits = Emits()
    loop = asyncio.new_event_loop()
    try:
        assert runtime.relay_message(loop, message(recipient="usr_ana"), emit=emits)
        assert not runtime.relay_message(loop, message(change="other"), emit=emits)
        loop.run_until_complete(asyncio.sleep(0.01))
    finally:
        loop.close()
    assert emits.calls == [
        (
            "notification",
            {"change": "created", "id": "a1b2c3", "counts": {"open_waits": 1, "unread": 2}},
            "user:usr_ana",
        )
    ]


def test_a_bus_message_from_the_service_reaches_only_its_users_room(monkeypatch, tmp_path) -> None:
    """End to end on a real bus: the core service's publisher, the bus, this relay."""
    emits = Emits()
    monkeypatch.setattr(runtime, "_relay_installed", False)
    monkeypatch.setattr(
        runtime,
        "relay_message",
        lambda loop, payload, emit=None, _relay=runtime.relay_message: _relay(
            loop, payload, emit=emits
        ),
    )
    bus = PythonQueueAdapter(persistence_path=str(tmp_path / "bus.sqlite"))

    async def scenario() -> None:
        assert runtime.start_live_relay(bus)
        await asyncio.sleep(0.1)  # the subscriber takes its cursor
        publisher = BusLivePublisher(bus)
        publisher.publish("usr_ana", "created", "item1", Counts(open_waits=1, unread=1))
        publisher.publish("usr_bob", "read", "item2", Counts(open_waits=0, unread=0))
        deadline = time.monotonic() + 3
        while len(emits.calls) < 2 and time.monotonic() < deadline:
            await asyncio.sleep(0.05)

    asyncio.run(scenario())
    rooms = {room: data for _, data, room in emits.calls}
    assert rooms == {
        "user:usr_ana": {
            "change": "created",
            "id": "item1",
            "counts": {"open_waits": 1, "unread": 1},
        },
        "user:usr_bob": {"change": "read", "id": "item2", "counts": {"open_waits": 0, "unread": 0}},
    }


@pytest.mark.asyncio
async def test_each_socket_joins_its_users_room(monkeypatch) -> None:
    from unittest.mock import AsyncMock

    from naas_abi.apps.nexus.apps.api.app.services.websocket import runtime as ws

    class Session:
        def __init__(self) -> None:
            self.data: dict = {}

        async def __aenter__(self) -> dict:
            return self.data

        async def __aexit__(self, *exc) -> bool:
            return False

    session = Session()
    enter_room = AsyncMock()
    monkeypatch.setattr(ws.sio, "session", lambda sid: session)
    monkeypatch.setattr(ws.sio, "enter_room", enter_room)

    assert await ws._accept("sid-1", "usr_ana")
    enter_room.assert_awaited_once_with("sid-1", "user:usr_ana")


def test_the_gate_follows_the_platforms_offer() -> None:
    gate = runtime.PlatformOfferGate()
    with NexusIam().installed():
        assert gate.enabled() is False
    offered = FeatureFlagsConfig(
        enabled_features=[*FeatureFlagsConfig().enabled_features, "notifications"]
    )
    with NexusIam(offered).installed():
        assert gate.enabled() is True


def test_a_message_after_the_loop_closed_is_dropped_quietly() -> None:
    import warnings

    emits = Emits()
    loop = asyncio.new_event_loop()
    loop.close()
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # no "coroutine was never awaited"
        assert runtime.relay_message(loop, message(), emit=emits)
    assert emits.calls == []


def test_organizations_and_workspaces_offer_no_notifications_switch() -> None:
    from naas_abi.apps.nexus.apps.api.app.core.feature_flags import (
        deployment_catalog,
        offer_choices,
    )

    offered = FeatureFlagsConfig(
        enabled_features=[*FeatureFlagsConfig().enabled_features, "notifications"]
    )
    with NexusIam(offered).installed():
        assert "notifications" in deployment_catalog(offered)
        assert "notifications" not in offer_choices(offered)

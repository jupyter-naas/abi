"""Each write operation of the notification service records its audit event:
ids, categories, keys and counts, never a notification's title or body, a
push endpoint or a push key. A refused call records nothing."""

from __future__ import annotations

from typing import Any

import pytest

from naas_abi_core.engine.call_context import as_service_account, use_call_context
from naas_abi_core.services.iam.IAMPorts import (
    PermissionDeniedError,
    ResourceNotFoundError,
)
from naas_abi_core.services.iam.tests.authorization_contract import (
    contract_iam,
    wire,
)
from naas_abi_core.services.iam.tests.iam_harness import IAMHarness
from naas_abi_core.services.notification.adapters.secondary.NotificationEngineAdapters import (
    MemoryVapidKeyStore,
)
from naas_abi_core.services.notification.adapters.secondary.NotificationMemoryStore import (
    NotificationMemoryStore,
)
from naas_abi_core.services.notification.NotificationPorts import (
    MENTIONS,
    NEEDS_YOU,
    OpenGate,
    Preferences,
    Switches,
)
from naas_abi_core.services.notification.NotificationService import (
    NotificationService,
)
from naas_abi_core.services.notification.ontologies.modules.NotificationEventOntology import (
    NotificationPreferencesSet,
    NotificationsClosed,
    NotificationSent,
    NotificationsRead,
    NotificationTestSent,
    NotificationWaitClosed,
    PushDeviceAdded,
    PushDeviceRemoved,
)
from naas_abi_core.services.notification.tests.notification_authorization_test import (
    via_api,
)
from naas_abi_core.services.notification.webpush import (
    b64url_encode,
    generate_vapid_keys,
)

ENDPOINT = "https://fcm.googleapis.com/fcm/send/device-endpoint-b1"


class Events:
    def __init__(self) -> None:
        self.emitted: list[Any] = []

    def emit(self, event: Any) -> None:
        self.emitted.append(event)

    def of(self, cls: type) -> list[Any]:
        return [e for e in self.emitted if type(e) is cls]


@pytest.fixture
def world():
    h = IAMHarness(contract_iam())
    events = Events()
    service = wire(
        NotificationService(
            NotificationMemoryStore(),
            gate=OpenGate(),
            vapid_store=MemoryVapidKeyStore(),
            push_runner=lambda work: work(),
        ),
        h.iam,
        events=events,
    )
    return h, service, events


def _notify(service, recipients, key="approve-1", title="Approve the plan"):
    return service.notify(
        list(recipients), NEEDS_YOU, key, title, "Its secret body", "/workspace/w1"
    )


def test_a_producer_send_and_close_are_recorded_never_the_text(world):
    h, service, events = world
    bob, carol = h.user("bob"), h.user("carol")
    with as_service_account("engine"):
        ids = _notify(service, [bob.id, carol.id])
        _notify(service, [bob.id])  # the same item again: no change, no event
        _notify(service, [bob.id], title="Approve the new plan")  # changed
        assert service.close("approve-1") == 2
        assert service.close("approve-1") == 0  # nothing open: no event
    sent = events.of(NotificationSent)
    assert [(e.user, e.notification_id) for e in sent] == [
        (bob.id, ids[0]),
        (carol.id, ids[1]),
        (bob.id, ids[0]),
    ]
    assert {(e.category, e.key, e.producer) for e in sent} == {
        (NEEDS_YOU, "approve-1", "engine")
    }
    (closed,) = events.of(NotificationsClosed)
    assert (closed.key, closed.producer, closed.count) == ("approve-1", "engine", 2)
    recorded = repr(events.emitted)
    for text in ("Approve", "secret body", "/workspace/w1"):
        assert text not in recorded


def test_each_change_of_ones_own_inbox_is_recorded(world):
    h, service, events = world
    bob = h.user("bob")
    with as_service_account("engine"):
        [item] = _notify(service, [bob.id])
    auth = b64url_encode(b"0123456789abcdef")
    p256dh = generate_vapid_keys().public_key
    with use_call_context(via_api(bob.id)):
        assert service.mark_read([item]) == 1
        assert service.mark_read([item]) == 0  # read already: no event
        service.set_preferences(
            Preferences({MENTIONS: Switches(email=False, push=False)})
        )
        test = service.send_test()
        service.close_wait(test.id)
        device = service.add_device(ENDPOINT, p256dh, auth, "Laptop")
        service.remove_device(device.id)
    (read,) = events.of(NotificationsRead)
    assert (read.user, read.count) == (bob.id, 1)
    (prefs,) = events.of(NotificationPreferencesSet)
    assert (prefs.user, prefs.categories) == (bob.id, MENTIONS)
    (tested,) = events.of(NotificationTestSent)
    assert (tested.user, tested.notification_id) == (bob.id, test.id)
    (closed,) = events.of(NotificationWaitClosed)
    assert (closed.user, closed.notification_id) == (bob.id, test.id)
    (added,) = events.of(PushDeviceAdded)
    (removed,) = events.of(PushDeviceRemoved)
    assert (added.user, added.device_id) == (bob.id, device.id)
    assert (removed.user, removed.device_id) == (bob.id, device.id)
    recorded = repr(events.emitted)
    for value in (ENDPOINT, "device-endpoint", p256dh, auth, "Laptop"):
        assert value not in recorded


def test_a_refused_call_records_nothing(world):
    h, service, events = world
    bob, carol = h.user("bob"), h.user("carol")
    with as_service_account("engine"):
        _notify(service, [carol.id])
    before = len(events.emitted)
    with use_call_context(via_api(bob.id)):
        with pytest.raises((ResourceNotFoundError, PermissionDeniedError)):
            _notify(service, [carol.id], key="spoof")
        with pytest.raises((ResourceNotFoundError, PermissionDeniedError)):
            service.close("approve-1")
    assert len(events.emitted) == before

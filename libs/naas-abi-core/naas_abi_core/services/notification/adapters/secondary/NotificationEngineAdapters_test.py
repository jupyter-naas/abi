"""The adapters on other engine services, and how the engine wires them."""

from __future__ import annotations

import json
from types import SimpleNamespace

from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
    ServicesConfiguration,
)
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.notification.adapters.secondary.NotificationDocumentStore import (
    NotificationDocumentStore,
)
from naas_abi_core.services.notification.adapters.secondary.NotificationEngineAdapters import (
    LIVE_TOPIC,
    VAPID_SECRET,
    BusLivePublisher,
    EngineEmailSender,
    SecretVapidKeyStore,
)
from naas_abi_core.services.notification.NotificationPorts import ClosedGate, Counts
from naas_abi_core.services.notification.NotificationService import (
    NotificationService,
)


class Bus:
    def __init__(self, fail: bool = False) -> None:
        self.published: list[tuple[str, str, bytes]] = []
        self.fail = fail

    def publish(self, topic, routing_key, payload):
        if self.fail:
            raise RuntimeError("broker down")
        self.published.append((topic, routing_key, payload))


class Email:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    def send(self, **values):
        self.sent.append(values)


class Directory:
    def __init__(self, principals: dict) -> None:
        self.principals = principals

    def get_principal(self, principal_id):
        if principal_id not in self.principals:
            raise KeyError(principal_id)
        return self.principals[principal_id]


class Secrets:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value


def test_the_live_message_is_small_and_has_no_text():
    bus = Bus()
    BusLivePublisher(bus).publish("user-1", "created", "n1", Counts(2, 3))
    [(topic, routing_key, payload)] = bus.published
    assert (topic, routing_key) == (LIVE_TOPIC, "user-1")
    assert json.loads(payload) == {
        "recipient": "user-1",
        "change": "created",
        "id": "n1",
        "counts": {"open_waits": 2, "unread": 3},
    }


def test_a_failed_live_update_never_raises():
    BusLivePublisher(Bus(fail=True)).publish("user-1", "read", None, Counts(0, 0))


def test_email_goes_from_the_default_sender_to_the_users_address():
    email = Email()
    sender = EngineEmailSender(
        email,
        Directory(
            {
                "u1": SimpleNamespace(kind="user", email="u1@example.com"),
                "u2": SimpleNamespace(kind="user", email=None),
                "sa": SimpleNamespace(kind="service_account", email="x@example.com"),
            }
        ),
    )
    assert sender.send("u1", "Subject", "Text")
    assert email.sent == [
        {
            "to_email": "u1@example.com",
            "subject": "Subject",
            "text_body": "Text",
            "from_email": "",
        }
    ]
    assert not sender.send("u2", "Subject", "Text")
    assert not sender.send("sa", "Subject", "Text")
    assert not sender.send("missing", "Subject", "Text")
    assert len(email.sent) == 1


def test_the_vapid_key_is_a_secret_named_after_the_service():
    secrets = Secrets()
    store = SecretVapidKeyStore(secrets)
    assert store.get() is None
    store.set("private")
    assert secrets.values == {VAPID_SECRET: "private"}
    assert VAPID_SECRET == "notification/VAPID_PRIVATE_KEY"


def test_the_default_configuration_loads_a_closed_document_service():
    service = ServicesConfiguration().notification.load()
    assert isinstance(service, NotificationService)
    assert isinstance(service.adapter, NotificationDocumentStore)
    assert isinstance(service._gate, ClosedGate) and not service.enabled()
    assert service.email_delay.total_seconds() == 15 * 60
    assert service.retention.days == 90


def test_set_services_wires_the_ports_from_the_engine():
    service = ServicesConfiguration().notification.load()
    bus, secrets = Bus(), Secrets()
    services = IEngine.Services(
        bus=bus,  # type: ignore[arg-type]
        email=Email(),  # type: ignore[arg-type]
        secret=secrets,  # type: ignore[arg-type]
        document=SimpleNamespace(for_namespace=lambda ns: SimpleNamespace()),  # type: ignore[arg-type]
        iam=Directory({}),  # type: ignore[arg-type]
    )
    service.set_services(services)
    assert isinstance(service._publisher, BusLivePublisher)
    assert isinstance(service._email, EngineEmailSender)
    assert isinstance(service._vapid_store, SecretVapidKeyStore)
    service.configure(base_url="https://nexus.example/")
    assert service.base_url == "https://nexus.example"
    assert VAPID_SECRET in secrets.values  # made at the first start
    assert service._push_subject() == "https://nexus.example"

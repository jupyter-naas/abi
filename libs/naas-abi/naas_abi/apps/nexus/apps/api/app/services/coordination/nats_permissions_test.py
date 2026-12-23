"""Who may use the coordination of the Nexus API processes on NATS (#1843).

The API processes coordinate over the engine's bus and key-value store:
``bus_broadcast.py`` publishes on topic ``nexus.coordination``, one routing key per
channel (``nexus.coordination.socketio``, ``nexus.coordination.invalidate.<channel>``),
and ``kv_slots.py`` keeps the archive slots as keys
``nexus/coordination/slots/<pool>/<slot>``. On NATS, a module's connection gets only
the subjects its approved policy names (``naas_abi_core.services.iam.broker``), while
the API processes log in as the broker's static ``engine`` user and sign their calls
as the ``engine`` account (``Engine.__api_services``).

* A module with its default manifest (``naas_abi_sdk.permissions.default_manifest``)
  gets no permission matching a coordination subject or the topic's claim checks.
  When it declares the key-value service, the broker lets it call that service: the
  broker grants at the operation level and a key travels in the request body. The
  service refuses it the slot keys, its default grant being its own keys.
* No manifest may ask for a topic under ``nexus`` (``broker.RESERVED_TOPIC_ROOTS``).
* The API processes broadcast to one another and take, renew and give back slots,
  through a real broker with the deployed authorization, IAM deciding on the
  serving side.
"""

from __future__ import annotations

import secrets
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from naas_abi.apps.nexus.apps.api.app.services.coordination.adapters.secondary.bus_broadcast import (  # noqa: E501
    TOPIC,
    BusBroadcast,
)
from naas_abi.apps.nexus.apps.api.app.services.coordination.adapters.secondary.kv_slots import (  # noqa: E501
    PREFIX,
    KeyValueSlots,
)
from naas_abi.apps.nexus.apps.api.app.services.coordination.invalidation import CHANNEL_PREFIX
from naas_abi.apps.nexus.apps.api.app.services.websocket.broadcast_manager import (
    CHANNEL as SOCKETIO,
)
from naas_abi_core.engine.call_context import (
    CallContext,
    Principal,
    as_service_account,
    use_call_context,
)
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.engine.nats_test_server import native_nats_server, nats_server_binary
from naas_abi_core.services.bus.adapters.secondary.NATSJetStreamAdapter import (
    NATSJetStreamAdapter,
)
from naas_abi_core.services.iam import broker
from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import IAMStoreMemory
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.kernel_catalogs import kernel_catalogs
from naas_abi_core.services.iam.policy import PolicyValidationError
from naas_abi_core.services.iam.tests.data_service_contract import EventLoopThread
from naas_abi_core.services.keyvalue.adapters.secondary.PythonAdapter import PythonAdapter
from naas_abi_core.services.keyvalue.iam_catalog import CATALOG as KV_CATALOG
from naas_abi_core.services.keyvalue.KeyValuePorts import KVNotFoundError
from naas_abi_core.services.keyvalue.KeyValueService import KeyValueService

pytest.importorskip("naas_abi_sdk")
from naas_abi_sdk.module import ModuleDependencies  # noqa: E402
from naas_abi_sdk.permissions import default_manifest  # noqa: E402

# Every channel in use (AGENTS.md, "Channels in use"), as the broadcast names it.
INVALIDATION_CHANNELS = (
    "iam.workspaces",
    "iam.offers",
    "iam.platform_offer",
    "iam.container_defaults",
    "graph.generation",
    "graph.scope",
    "graph.wipe",
    "ontology.caches",
)
ROUTING_KEYS = (SOCKETIO, *(CHANNEL_PREFIX + channel for channel in INVALIDATION_CHANNELS))
# The subjects the bus adapter publishes and subscribes on: those, the topic's
# claim checks (a payload above the broker's limit), and a client's literal
# wildcards, which a permission ending in a wildcard would let it name.
SUBJECTS = (
    *(NATSJetStreamAdapter._subject(TOPIC, key) for key in ROUTING_KEYS),
    NATSJetStreamAdapter._subject(TOPIC, NATSJetStreamAdapter._to_nats_pattern("#")),
    broker.topic_claim_subjects(TOPIC).replace(">", "x.0"),
    "nexus.>",
    ">",
)
# The key-value calls of the slots (``KeyValueSlots``), by the catalog's subjects.
SLOT_ACTIONS = ("SetIfNotExists", "Get", "Set", "DeleteIfValueMatches", "Exists")
KV_SUBJECTS = tuple(
    subject for action in SLOT_ACTIONS for subject in KV_CATALOG.action(action).subjects
)
# Every kernel service a module may declare; bus topics have no default.
SERVICES = (
    "bus",
    "cache",
    "dataset",
    "document",
    "email",
    "event",
    "keyvalue",
    "object_storage",
    "secret",
    "triple_store",
    "vector_store",
)
MODULE = "module/default/people"


@dataclass
class Module:
    account: str
    key: str

    @property
    def context(self) -> CallContext:
        return CallContext(principal=Principal(self.account, "service_account", MODULE))


def _iam() -> IAMService:
    iam = IAMService(IAMStoreMemory())
    iam.bootstrap()
    with as_service_account("engine"):
        for catalog in kernel_catalogs():
            iam.register_catalog(catalog)
    return iam


def _module(iam: IAMService, services: tuple[str, ...], *, topic: str | None = None) -> Module:
    """A module's account, approved with its default manifest (and a topic of its own)."""
    document = default_manifest(ModuleDependencies(services=services))
    if topic is not None:  # a module using the bus declares its topics
        document["statements"].append(
            {"effect": "Allow", "actions": ["bus:*"], "resources": [f"abi:bus:topic/{topic}"]}
        )
    with as_service_account("engine"):
        account = iam.create_service_account(MODULE)
        key = iam.create_key(account.id).value
    module = Module(account.id, key)
    if not document["statements"]:  # nothing to approve: its bootstrap only
        return module
    with use_call_context(module.context):
        iam.submit_manifest("people", "default", document)
    with as_service_account("engine"):
        iam.approve_manifest(account.id)
    return module


def _permissions(iam: IAMService, module: Module) -> broker.BrokerPermissions:
    principal, key = iam.authenticate_key(module.key)
    return iam.broker_permissions(principal, key)


def _reaching(permissions: tuple[str, ...], subjects: tuple[str, ...]) -> list[str]:
    return [p for p in permissions for s in subjects if broker.subject_matches(p, s)]


def _guarded_kv(iam: IAMService) -> KeyValueService:
    """The key-value service as the serving engine runs it: IAM decides each call."""
    kv = KeyValueService(PythonAdapter())
    kv.set_services(IEngine.Services(iam=iam))
    return kv


@pytest.mark.parametrize(
    ("services", "topic"),
    [((), None), (SERVICES, None), (SERVICES, "people.orders")],
    ids=["nothing", "every-service", "own-topic"],
)
def test_a_module_reaches_no_coordination_subject(services, topic) -> None:
    iam = _iam()
    permissions = _permissions(iam, _module(iam, services, topic=topic))

    assert _reaching(permissions.publish, SUBJECTS) == []
    assert _reaching(permissions.subscribe, SUBJECTS) == []
    assert TOPIC not in permissions.bus_topics
    # Nor the topic's queue stream, which the bus would make for it.
    stream = broker.bus_stream(TOPIC)
    assert not [p for p in permissions.publish if stream in p]


@pytest.mark.parametrize("topic", [TOPIC, "nexus", "nexus.>"])
def test_a_module_may_not_ask_for_a_topic_under_the_nexus_root(topic) -> None:
    """``nexus`` is a reserved root: no admin can approve a module onto it."""
    iam = _iam()
    with pytest.raises(PolicyValidationError):
        _module(iam, SERVICES, topic=topic)


def test_a_module_reaches_the_key_value_service_but_not_the_slot_keys() -> None:
    iam = _iam()
    bare = _permissions(iam, _module(iam, ()))
    assert _reaching(bare.publish, KV_SUBJECTS) == []

    iam = _iam()
    module = _module(iam, ("keyvalue",))
    # The broker grants at the operation level: the key travels in the body.
    permissions = _permissions(iam, module)
    assert all(_reaching(permissions.publish, (subject,)) for subject in KV_SUBJECTS)
    kv = _guarded_kv(iam)
    with as_service_account("engine"):
        held = KeyValueSlots(kv).acquire("archive", 1, 60)
    assert held is not None
    with use_call_context(module.context):
        slots = KeyValueSlots(kv)
        with pytest.raises((KVNotFoundError, PermissionDeniedError)):
            slots.acquire("archive", 2, 60)
        assert slots.held("archive", 1) == 0  # it cannot even see the taken slot
        assert not slots.renew(held, 60)
        with pytest.raises((KVNotFoundError, PermissionDeniedError)):
            slots.release(held)
        # Its own keys, which its default grant names, it may use.
        assert kv.set_if_not_exists("people/lock", b"1", ttl=60)
    with as_service_account("engine"):
        assert KeyValueSlots(kv).held("archive", 1) == 1


# -- through a real broker ----------------------------------------------------------


def _until(check: Callable[[], bool], seconds: float = 10.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.05)
    return False


@pytest.fixture
def stack(tmp_path) -> Iterator[dict[str, Any]]:
    """A broker with the deployed authorization (``.deploy/docker/nats/nats.conf``,
    ``abi dev``'s ``_nats_server_config``), the engine's auth callout, and the
    key-value service served as the serving engine serves it."""
    if nats_server_binary() is None:
        pytest.skip("nats-server is not installed")
    import nats
    from naas_abi_core.engine.nats_auth_callout import AuthCallout
    from naas_abi_core.engine.nats_nkeys import KeyPair
    from naas_abi_core.services.keyvalue.adapters.primary.keyvalue__primary_adapter__NATS import (  # noqa: E501
        KeyValuePrimaryAdapterNATS,
    )

    engine_pw, auth_pw, sys_pw = (secrets.token_urlsafe(16) for _ in range(3))
    issuer = KeyPair.create()
    config = (
        "authorization {\n  users = [\n"
        f'    {{ user: engine, password: "{engine_pw}", permissions: '
        '{ publish: { deny: ["$SYS.>"] }, subscribe: { deny: ["$SYS.>"] } } }\n'
        f'    {{ user: auth, password: "{auth_pw}", permissions: '
        '{ subscribe: "$SYS.REQ.USER.AUTH", allow_responses: true } }\n'
        "  ]\n"
        f"  auth_callout {{ issuer: {issuer.public_key}, auth_users: [engine, auth, sys] }}\n"
        "}\n"
        f'accounts {{ SYS: {{ users: [ {{ user: sys, password: "{sys_pw}" }} ] }} }}\n'
        "system_account: SYS\n"
    )
    with native_nats_server(tmp_path, config=config, jetstream=True) as url:
        host = url.removeprefix("nats://")
        engine_url = f"nats://engine:{engine_pw}@{host}"
        iam = _iam()
        loop = EventLoopThread()
        callout = AuthCallout(iam, issuer.seed, f"nats://auth:{auth_pw}@{host}")
        loop.run(callout.start())
        served = loop.run(nats.connect(engine_url))
        kv = _guarded_kv(iam)
        primary = KeyValuePrimaryAdapterNATS(kv, iam.verifier())
        loop.run(primary.start(served))
        loop.run(served.flush())
        try:
            yield {"url": url, "engine": engine_url, "iam": iam, "kv": kv, "loop": loop}
        finally:
            loop.run(primary.stop())
            loop.run(served.close())
            loop.run(callout.stop())
            loop.close()


def test_the_api_processes_broadcast_to_one_another_and_a_module_cannot(stack) -> None:
    import nats

    loop: EventLoopThread = stack["loop"]
    module = _module(stack["iam"], SERVICES)
    # Two API processes, each on its own bus connection as the engine user.
    buses = [NATSJetStreamAdapter(stack["engine"]) for _ in range(2)]
    hearing, telling = (BusBroadcast(bus) for bus in buses)
    channel = CHANNEL_PREFIX + "iam.offers"
    heard: list[bytes] = []
    hearing.subscribe(channel, heard.append)
    errors: list[str] = []

    async def collect(error: Exception) -> None:
        errors.append(str(error))

    try:
        # The subscription starts on its own thread: tell until it is heard.
        def told() -> bool:
            telling.publish(channel, b"drop")
            return b"drop" in heard

        assert _until(told)

        nc = loop.run(
            nats.connect(
                stack["url"],
                user="sa",
                password=module.key,
                error_cb=collect,
                allow_reconnect=False,
            )
        )
        subject = NATSJetStreamAdapter._subject(TOPIC, channel)
        for pattern in (f"{TOPIC}.>", subject):
            errors.clear()
            loop.run(nc.subscribe(pattern))
            loop.run(nc.flush())
            assert _until(lambda: any("ermissions" in e for e in errors)), pattern
        errors.clear()
        loop.run(nc.publish(subject, b"forged"))
        loop.run(nc.flush())
        assert _until(lambda: any("ermissions" in e for e in errors))
        telling.publish(channel, b"after")
        assert _until(lambda: b"after" in heard)
        assert b"forged" not in heard
        loop.run(nc.close())
    finally:
        hearing.close()
        telling.close()
        for bus in buses:
            bus.close()


def test_the_api_processes_share_the_archive_slots_through_the_broker(stack) -> None:
    from naas_abi_core.engine.nats_credentials import issuer_source
    from naas_abi_core.services.keyvalue.adapters.secondary.KeyValueSecondaryAdapterNATSClient import (  # noqa: E501
        KeyValueSecondaryAdapterNATSClient,
    )

    # As ``start_coordination`` wires them in each API process: the key-value
    # adapter, here the NATS client of role ``api``, signing as ``engine``.
    clients = [
        KeyValueSecondaryAdapterNATSClient(stack["engine"], issuer_source(stack["iam"], "engine"))
        for _ in range(2)
    ]
    first, second = (KeyValueSlots(client) for client in clients)
    try:
        lease = first.acquire("archive", 1, 60)
        assert lease is not None
        # The serving engine stores it under the slots' own key.
        assert stack["kv"].adapter.exists(f"{PREFIX}archive/0")
        assert second.acquire("archive", 1, 60) is None  # held across processes
        assert second.held("archive", 1) == 1
        assert first.renew(lease, 60)
        first.release(lease)
        assert second.held("archive", 1) == 0
        assert second.acquire("archive", 1, 60) is not None
    finally:
        for client in clients:
            client.close()

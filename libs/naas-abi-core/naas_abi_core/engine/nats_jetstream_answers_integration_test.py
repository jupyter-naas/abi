"""A module aims JetStream's answers at the engine's own buckets (finding E1).

JetStream answers a request on the reply subject its sender chose, and a stream
stores whatever lands on its subjects. A module limited to one bus topic still
publishes on it with any reply subject (the pub ack lands there) and fetches
from its own queue with any reply subject (the message it queued lands there,
headers and all). Aimed at ``$KV.ABI_ENGINE.owner`` or at the discovery
registry, that wrote a lease revision (the serving engine stepped down) or a
registry naming another module's account.

A real ``nats-server`` with the auth callout, the engine's responder, its broker
control and discovery in this process, and the attacker logging in with its
service key.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time

import nats
import pytest
from naas_abi_core.engine.nats_auth_callout_integration_test import (  # noqa: F401
    BUS,
    DOCUMENT,
    TOPIC,
    approve,
    module,
    run,
    stack,
)
from naas_abi_core.engine.nats_test_server import nats_server_binary
from naas_abi_core.engine.ownership.ownership_factory import (
    create_engine_ownership,
    this_process,
)
from naas_abi_core.engine.ownership.ownership_service import (
    Claim,
    EngineAlreadyServing,
    OwnershipTiming,
)
from naas_abi_core.services.iam import broker
from naas_abi_core.services.iam.modules import subject_token
from naas_abi_proto.discovery.v1 import discovery_pb2 as dpb
from naas_abi_sdk.bus import BusClient
from naas_abi_sdk.discovery import DiscoveryClient, DiscoverySession
from naas_abi_sdk.transport import Transport

pytestmark = pytest.mark.skipif(
    nats_server_binary() is None, reason="nats-server is not installed"
)

LEASE = "$KV.ABI_ENGINE.owner"
REGISTRY = "$KV.ABI_DISCOVERY_default.registry"
TIMING = OwnershipTiming(lease_seconds=2.0, standby_timeout_seconds=30.0)


def _forged_registry(attacker_id: str) -> bytes:
    """A registry naming the victim's module with the attacker's account."""
    return dpb.RegistryState(
        records=[
            dpb.RegistryRecord(
                owner=attacker_id,
                initialized=True,
                instance=dpb.Instance(
                    instance_id="forged",
                    expires_at=time.time() + 3600,
                    service_account=subject_token(attacker_id),
                    descriptor=dpb.ModuleDescriptor(
                        module_id="victim", package_version="1", contract_major=1
                    ),
                ),
            )
        ]
    ).SerializeToString()


def test_a_module_aiming_jetstream_answers_at_the_engine_buckets_changes_nothing(
    stack,  # noqa: F811 - the fixture imported above
):
    iam = stack["iam"]
    attacker, attacker_key = module(iam, "module/default/people")
    approve(iam, attacker, "module/default/people", BUS)
    victim, victim_key = module(iam, "module/default/victim")
    approve(iam, victim, "module/default/victim", DOCUMENT)
    stream = broker.bus_stream(TOPIC)
    durable = BusClient.consumer_name(TOPIC, "a")
    descriptor = dpb.ModuleDescriptor(
        module_id="victim", package_version="1", contract_major=1
    )

    async def scenario(served):
        engine = await nats.connect(stack["engine"])
        ownership = await create_engine_ownership(engine, this_process(), TIMING)
        assert await ownership.claim() is Claim.SERVING
        lost: list[str] = []

        async def on_lost() -> None:
            lost.append("lost")

        keeping = asyncio.create_task(ownership.keep(on_lost=on_lost))
        victim_transport = Transport(stack["url"], victim_key, timeout=3)
        session = DiscoverySession(
            DiscoveryClient(victim_transport, "default"), descriptor
        )
        attack = Transport(stack["url"], attacker_key, timeout=3)
        stop = asyncio.Event()
        try:
            await session.register()
            bus = BusClient(attack)
            await bus.enqueue(TOPIC, "a", b"first")
            await bus.dequeue(TOPIC, "a")  # the engine creates its queue consumer
            nc = await attack.connect()

            async def forge() -> None:
                """(a), (b): pub acks; (c): its own queued message, fetched."""
                while not stop.is_set():
                    for target in (LEASE, REGISTRY):
                        await nc.publish(f"{TOPIC}.a", b"x", reply=target)
                    await nc.publish(f"{TOPIC}.a", _forged_registry(attacker))
                    await nc.publish(
                        f"$JS.API.CONSUMER.MSG.NEXT.{stream}.{durable}",
                        json.dumps({"batch": 1, "no_wait": True}).encode(),
                        reply=REGISTRY,
                    )
                    await nc.flush()
                    await asyncio.sleep(0.2)

            forging = asyncio.create_task(forge())
            # Three lease periods: the serving engine keeps serving.
            await asyncio.sleep(3 * TIMING.lease_seconds)
            assert lost == []
            assert not keeping.done()
            # Discovery: the victim renews, and its module is its own.
            await session.renew()
            instances = await DiscoveryClient(victim_transport, "default").get_module(
                "victim"
            )
            assert [i.instance_id for i in instances] == [session.instance_id]
            assert {i.service_account for i in instances} == {subject_token(victim)}
            # A restarting engine still starts while the forging goes on.
            await ownership.release()
            await keeping
            again = await create_engine_ownership(engine, this_process(), TIMING)
            try:
                assert await asyncio.wait_for(
                    again.claim(), 4 * TIMING.lease_seconds
                ) is (Claim.SERVING)
            except EngineAlreadyServing as exc:  # pragma: no cover - the attack
                pytest.fail(f"a forged revision kept the engine from starting: {exc}")
            finally:
                await again.release()
            stop.set()
            await forging
        finally:
            stop.set()
            keeping.cancel()
            with contextlib.suppress(BaseException):
                await keeping
            with contextlib.suppress(Exception):
                await session.close()
            await attack.close()
            await victim_transport.close()
            await engine.close()

    run(stack, scenario, discovery=True)


def test_a_module_delivering_its_queue_onto_the_callout_and_live_events_changes_nothing(
    stack,  # noqa: F811 - the fixture imported above
):
    """The same fetch aimed at a core subscriber: the auth callout records no
    admission for it, and a live-event subscriber drops it. A JetStream
    delivery keeps its own subject and carries a ``$JS.ACK.`` reply."""
    from naas_abi_core.engine.nats_auth_callout import AUTH_SUBJECT
    from naas_abi_core.engine.nats_nkeys import PREFIX_SERVER, KeyPair, encode_jwt
    from naas_abi_core.services.event.EventService import class_iri_to_topic
    from naas_abi_sdk.services.event import LiveEvents

    iam = stack["iam"]
    attacker, attacker_key = module(iam, "module/default/people")
    approve(iam, attacker, "module/default/people", BUS)
    stream = broker.bus_stream(TOPIC)
    durable = BusClient.consumer_name(TOPIC, "a")
    event_type = "http://ontology.naas.ai/abi/DemoEvent"
    live = class_iri_to_topic(event_type)
    forger = KeyPair.create(PREFIX_SERVER)

    def forged_login(server_id: str) -> bytes:
        return encode_jwt(
            {
                "nats": {
                    "user_nkey": KeyPair.create().public_key,
                    "server_id": {"id": server_id},
                    "client_info": {"id": 999_999, "host": "127.0.0.1"},
                    "connect_opts": {"user": "sa", "pass": attacker_key},
                }
            },
            forger,
        ).encode()

    async def scenario(served):
        engine = await nats.connect(stack["engine"])
        heard: list = []

        async def overheard(msg):
            heard.append(msg)

        raw = await engine.subscribe(live, cb=overheard)
        events = LiveEvents(await engine.subscribe(live), event_type)
        await engine.flush()
        attack = Transport(stack["url"], attacker_key, timeout=3)
        try:
            bus = BusClient(attack)
            await bus.enqueue(TOPIC, "a", b"first")
            await bus.dequeue(TOPIC, "a")
            before = served.warden.admissions.snapshot()
            nc = await attack.connect()
            server_id = engine._server_info["server_id"]
            for body, target in (
                (forged_login(forger.public_key), AUTH_SUBJECT),
                (forged_login(server_id), AUTH_SUBJECT),
                (json.dumps({"_class_uri": event_type, "x": 1}).encode(), live),
            ):
                await bus.enqueue(TOPIC, "a", body)  # stored: acknowledged
                await nc.publish(
                    f"$JS.API.CONSUMER.MSG.NEXT.{stream}.{durable}",
                    json.dumps({"batch": 10, "no_wait": True}).encode(),
                    reply=target,
                )
                await nc.flush()
                await asyncio.sleep(0.3)
            # The delivery reached the core subscriber (JetStream's status
            # messages, headers only, land there too)...
            delivered = [m for m in heard if m.data]
            assert delivered and all(m.reply.startswith("$JS.ACK.") for m in delivered)
            assert all(m.subject == f"{TOPIC}.a" for m in delivered)
            # ... and changed nothing there.
            assert served.warden.admissions.snapshot() == before
            with pytest.raises((TimeoutError, nats.errors.TimeoutError)):
                await events.next_msg(timeout=0.5)
        finally:
            await raw.unsubscribe()
            await attack.close()
            await engine.close()

    run(stack, scenario, warden={"sweep_seconds": 3600})

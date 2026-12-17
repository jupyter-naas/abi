import asyncio
import json
from contextlib import asynccontextmanager
from dataclasses import asdict
from uuid import uuid4

import nats
import pytest
from naas_abi_core.engine.nats_test_server import native_nats_server, nats_server_binary
from naas_abi_core.engine.ownership.adapters.secondary.lease_jetstream import (
    JetStreamLease,
)
from naas_abi_core.engine.ownership.ownership_ports import UNKNOWN_HOLDER
from naas_abi_core.engine.ownership.ownership_service import StandbyTimedOut
from naas_abi_core.engine.ownership.tests.lease__secondary_adapter__generic_test import (
    GenericLeaseAdapterTest,
    holder,
)


@pytest.fixture(scope="module")
def broker(tmp_path_factory):
    if nats_server_binary() is None:
        pytest.skip("nats-server is not installed")
    with native_nats_server(tmp_path_factory.mktemp("lease"), jetstream=True) as url:
        yield url


KEY = b"k" * 32
# What JetStream writes on a reply subject a module chose: a pub ack.
PUB_ACK = b'{"stream":"naas-abi-demo","seq":7}'


class TestJetStreamLease(GenericLeaseAdapterTest):
    @pytest.fixture(autouse=True)
    def _broker(self, broker):
        self.url = broker

    @asynccontextmanager
    async def open_lease(self):
        nc = await nats.connect(self.url)
        try:
            # A bucket per test: each starts on an empty store.
            yield await JetStreamLease.open(
                nc, bucket=f"ABI_ENGINE_{uuid4().hex}", seal_key=KEY
            )
        finally:
            await nc.close()

    async def forge(self, lease):
        await lease.bucket.put(lease.key, PUB_ACK)

    def test_two_connections_share_one_lease(self):
        async def scenario(_):
            bucket = f"ABI_ENGINE_{uuid4().hex}"
            first, second = await nats.connect(self.url), await nats.connect(self.url)
            try:
                a = await JetStreamLease.open(first, bucket=bucket, seal_key=KEY)
                b = await JetStreamLease.open(second, bucket=bucket, seal_key=KEY)
                await a.create(holder("a"))

                assert (await b.read()).holder == holder("a")
            finally:
                await first.close()
                await second.close()

        self.run(scenario)

    def test_a_foreign_value_reads_as_an_unknown_holder(self):
        async def scenario(lease):
            await lease.bucket.put(lease.key, b"not json")

            record = await lease.read()

            assert record.holder.instance_id == ""
            assert record.revision > 0
            assert not record.sealed

        self.run(scenario)

    def test_a_holder_sealed_with_another_key_is_unsealed(self):
        """One sealed with another key (an engine of another broker login)
        names nobody, nor does a holder whose seal was altered."""

        async def scenario(lease):
            bucket = f"ABI_ENGINE_{uuid4().hex}"
            nc = await nats.connect(self.url)
            try:
                mine = await JetStreamLease.open(nc, bucket=bucket, seal_key=KEY)
                other = await JetStreamLease.open(nc, bucket=bucket, seal_key=b"o" * 32)
                await other.create(holder("a"))
                assert not (await mine.read()).sealed
                tampered = {**asdict(holder("a")), "seal": "00" * 32}
                await mine.bucket.put(mine.key, json.dumps(tampered).encode())
                assert (await mine.read()).holder == UNKNOWN_HOLDER
                incomplete = {
                    k: v for k, v in asdict(holder("a")).items() if k != "pid"
                }
                await mine.bucket.put(mine.key, json.dumps(incomplete).encode())
                assert not (await mine.read()).sealed
            finally:
                await nc.close()

        self.run(scenario)

    def test_a_holder_an_earlier_release_wrote_is_a_live_engine(self):
        """An engine of the release before seals writes its holder with no
        ``seal``: during a rolling upgrade it still serves, so its record
        counts as an engine's write. What a module aims at the key (a pub ack,
        an empty acknowledgement) is never a complete holder."""

        async def scenario(lease):
            legacy = json.dumps(asdict(holder("old", "r1")), sort_keys=True).encode()
            await lease.bucket.put(lease.key, legacy)

            record = await lease.read()

            assert record.sealed and record.holder == holder("old", "r1")
            await lease.bucket.put(lease.key, PUB_ACK)
            assert not (await lease.read()).sealed

        self.run(scenario)

    def test_a_new_engine_never_takes_over_an_earlier_release_that_renews(self):
        """Rolling upgrade: the old engine (no seals) keeps renewing. A new
        engine of no rollout fails; one of another rollout stands by."""
        from naas_abi_core.engine.ownership.ownership_service import (
            Claim,
            EngineAlreadyServing,
            EngineOwnership,
            OwnershipTiming,
        )

        timing = OwnershipTiming(lease_seconds=0.6, standby_timeout_seconds=1.5)

        async def scenario(lease):
            old = holder("old", "r1")
            stop = asyncio.Event()

            async def renew_as_the_earlier_release():
                while not stop.is_set():
                    value = json.dumps(asdict(old), sort_keys=True).encode()
                    await lease.bucket.put(lease.key, value)
                    await asyncio.sleep(timing.lease_seconds / 4)

            renewing = asyncio.create_task(renew_as_the_earlier_release())
            try:
                await asyncio.sleep(0.05)
                with pytest.raises(EngineAlreadyServing):
                    await EngineOwnership(lease, holder("new"), timing).claim()
                standby = EngineOwnership(lease, holder("new", "r2"), timing)
                assert await standby.claim() is Claim.STANDBY
                with pytest.raises(StandbyTimedOut):
                    await standby.wait_for_lease()
                assert (await lease.read()).holder == old
            finally:
                stop.set()
                await renewing

        self.run(scenario)

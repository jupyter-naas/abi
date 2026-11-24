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

    def test_a_holder_written_without_the_engines_key_is_unsealed(self):
        """A copy of an engine's value, or one sealed with another key (an
        engine of another broker login, an earlier release's), names nobody."""

        async def scenario(lease):
            bucket = f"ABI_ENGINE_{uuid4().hex}"
            nc = await nats.connect(self.url)
            try:
                mine = await JetStreamLease.open(nc, bucket=bucket, seal_key=KEY)
                other = await JetStreamLease.open(nc, bucket=bucket, seal_key=b"o" * 32)
                await other.create(holder("a"))
                assert not (await mine.read()).sealed
                legacy = json.dumps(asdict(holder("a")), sort_keys=True).encode()
                await mine.bucket.put(mine.key, legacy)
                assert (await mine.read()).holder == UNKNOWN_HOLDER
            finally:
                await nc.close()

        self.run(scenario)

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from naas_abi_core.engine.nats_seal import seal
from naas_abi_core.services.discovery.adapters.secondary.discovery_jetstream import (
    JetStreamRegistry,
)
from naas_abi_core.services.discovery.discovery_ports import RevisionConflict
from nats.js.errors import KeyWrongLastSequenceError, NotFoundError

KEY = b"k" * 32
# What JetStream writes on a reply subject a module chose: a pub ack.
PUB_ACK = b'{"stream":"naas-abi-demo","seq":7}'


def _registry():
    js, bucket = AsyncMock(), AsyncMock()
    return js, bucket, JetStreamRegistry(js, bucket, "test", seal_key=KEY)


def test_leader_reads_and_cas_conflicts_are_not_replayed():
    async def scenario():
        js, bucket, registry = _registry()
        sealed = seal(KEY, "registry:test", b"snapshot")
        js.get_msg.return_value = SimpleNamespace(data=sealed, seq=7)
        assert await registry.read() == (b"snapshot", 7)
        assert js.get_msg.call_args.kwargs["direct"] is False
        bucket.update.side_effect = KeyWrongLastSequenceError()
        with pytest.raises(RevisionConflict):
            await registry.compare_and_swap(b"new", 7)
        bucket.update.assert_awaited_once_with(
            "registry", seal(KEY, "registry:test", b"new"), last=7
        )
        js.get_msg.side_effect = NotFoundError()
        assert await registry.read() == (b"", 0)

    asyncio.run(scenario())


def test_a_revision_the_engine_did_not_write_is_read_as_the_last_sealed_state():
    """A module aimed a JetStream answer at the registry's key: its revision
    moved, its content is none of the engine's. The next write replaces it."""

    async def scenario():
        js, _, registry = _registry()
        js.get_msg.return_value = SimpleNamespace(
            data=seal(KEY, "registry:test", b"snapshot"), seq=7
        )
        assert await registry.read() == (b"snapshot", 7)
        for forged in (
            PUB_ACK,
            b"",
            b"snapshot",
            seal(b"o" * 32, "registry:test", b"x"),
        ):
            js.get_msg.return_value = SimpleNamespace(data=forged, seq=8)
            assert await registry.read() == (b"snapshot", 8)
        await registry.compare_and_swap(b"after", 8)
        js.get_msg.return_value = SimpleNamespace(data=PUB_ACK, seq=10)
        assert await registry.read() == (b"after", 10)

    asyncio.run(scenario())


def test_a_process_that_never_read_a_sealed_state_starts_from_an_empty_one():
    async def scenario():
        js, _, registry = _registry()
        js.get_msg.return_value = SimpleNamespace(data=PUB_ACK, seq=3)
        assert await registry.read() == (b"", 3)

    asyncio.run(scenario())

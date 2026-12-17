import asyncio
from types import SimpleNamespace

import pytest
from naas_abi_core.engine import nats_auth, nats_overflow
from naas_abi_core.engine.nats_auth import InvalidServiceTokenError
from naas_abi_core.engine.nats_overflow import OverflowHost
from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.engine.nats_transfer import OPERATIONS, TransferError
from naas_abi_proto.transfer.v1 import transfer_pb2 as pb

SECRET = TEST_TOKENS.verifier


def headers(identity="caller"):
    return {"Nats-Auth-Token": TEST_TOKENS.token(identity)}


class LoopbackNC:
    """A connection whose overflow subjects reach the host, as over the broker."""

    max_payload = 64 * 1024

    def __init__(self, host):
        self.host = host
        self.subjects = []

    async def request(self, subject, payload, headers=None, timeout=None):
        self.subjects.append(subject)
        operation = subject.rsplit(".", 1)[1]
        request = OPERATIONS[operation][0].FromString(payload)
        response = OPERATIONS[operation][1]()
        try:
            caller = SECRET.verify(headers["Nats-Auth-Token"]).subject
            response = await self.host._execute(operation, request, caller, headers)
        except TransferError as exc:
            response.error.code, response.error.message = exc.code, str(exc)
        return SimpleNamespace(data=response.SerializeToString(), headers=None)


async def read_all(host, transfer_id, caller):
    data, sequence = bytearray(), 0
    while True:
        reply = await host._execute(
            "read", pb.ReadRequest(id=transfer_id, sequence=sequence), caller
        )
        if reply.done:
            return bytes(data)
        if reply.pending:
            await asyncio.sleep(0.01)
            continue
        data.extend(reply.data)
        sequence += 1


def test_a_parked_reply_is_read_by_its_caller_only_then_released():
    async def scenario():
        host = OverflowHost(SECRET, chunk_bytes=1024)
        reply = bytes(range(256)) * 20

        transfer_id = await host.park(headers("caller"), reply)

        assert host.parked_bytes == len(reply)
        with pytest.raises(TransferError, match="another caller"):
            await host._execute("read", pb.ReadRequest(id=transfer_id), "someone-else")
        assert await read_all(host, transfer_id, "caller") == reply
        await host._execute("close", pb.CloseRequest(id=transfer_id), "caller")
        assert host.parked_bytes == 0
        await host.stop()

    asyncio.run(scenario())


def test_parking_respects_the_value_cap_the_memory_budget_and_capacity():
    async def scenario():
        host = OverflowHost(
            SECRET,
            max_value_bytes=10,
            max_parked_bytes=15,
            max_sessions=2,
            max_caller_sessions=2,
        )

        with pytest.raises(TransferError) as too_large:
            await host.park(headers(), b"x" * 11)
        await host.park(headers(), b"x" * 10)
        with pytest.raises(TransferError) as over_budget:
            await host.park(headers(), b"x" * 6)
        await host.park(headers("other"), b"x" * 5)
        with pytest.raises(TransferError) as at_capacity:
            await host.park(headers(), b"x")

        assert too_large.value.code == "PAYLOAD_TOO_LARGE"
        assert over_budget.value.code == at_capacity.value.code == "RESOURCE_EXHAUSTED"
        await host.stop()
        assert host.parked_bytes == 0

    asyncio.run(scenario())


def test_one_caller_cannot_take_every_parked_reply_byte():
    async def scenario():
        host = OverflowHost(SECRET, max_value_bytes=10, max_parked_bytes=40)
        await host.park(headers("busy"), b"x" * 10)
        with pytest.raises(TransferError, match="this caller") as refused:
            await host.park(headers("busy"), b"x")
        # The budget the busy caller could not take is still everyone else's.
        for identity in ("api", "engine", "other"):
            await host.park(headers(identity), b"x" * 10)
        assert refused.value.code == "RESOURCE_EXHAUSTED"
        assert host.parked_bytes == 40
        await host.stop()
        assert host.parked_bytes == 0

    asyncio.run(scenario())


def test_an_abandoned_parked_reply_expires_and_frees_its_budget():
    async def scenario():
        host = OverflowHost(SECRET, idle_seconds=0.05)
        host.reaper = asyncio.create_task(host._expire())
        await host.park(headers(), b"never read")
        await asyncio.sleep(1.2)
        assert host.sessions == {} and host.parked_bytes == 0
        await host.stop()

    asyncio.run(scenario())


def test_an_invalid_token_cannot_park():
    async def scenario():
        host = OverflowHost(SECRET)
        with pytest.raises(InvalidServiceTokenError):
            await host.park({"Nats-Auth-Token": "forged"}, b"reply")
        assert host.sessions == {}

    asyncio.run(scenario())


def test_the_service_reads_an_upload_with_the_callers_token_then_closes_it():
    async def scenario():
        host = OverflowHost(SECRET, chunk_bytes=1024)
        host._nc = LoopbackNC(host)
        request = bytes(range(256)) * 30
        opened = await host._execute(
            "open", pb.OpenRequest(operation="request"), "caller"
        )
        for sequence, offset in enumerate(range(0, len(request), opened.chunk_bytes)):
            await host._execute(
                "write",
                pb.WriteRequest(
                    id=opened.id,
                    sequence=sequence,
                    data=request[offset : offset + opened.chunk_bytes],
                ),
                "caller",
            )

        assert await host.fetch(opened.id, headers("caller")) == request
        assert host.sessions == {}  # consumed: the caller's own close is a no-op
        with pytest.raises(TransferError, match="another caller"):
            other = await host._execute(
                "open", pb.OpenRequest(operation="request"), "caller"
            )
            await host.fetch(other.id, headers("someone-else"))
        await host.stop()

    asyncio.run(scenario())


def test_the_process_host_is_installed_and_removed():
    host = OverflowHost(SECRET)
    nats_overflow.install(host)
    try:
        assert nats_overflow.current() is host
    finally:
        nats_overflow.uninstall(host)
    assert nats_overflow.current() is None


# -- host tokens: the engine's own only (finding E7) ----------------------------------


ENGINE_HOST = "01m875gf2vhtg1jnf8dm0tpfsg"
MODULE_HOST = "01m875gf2nqng2st5wk436v7z9"


def _host_token(caller: str, host: str) -> dict:
    """``caller``'s identity addressed to ``host`` (``abi:host:<host>``)."""
    return {
        "Nats-Auth-Token": TEST_TOKENS.token(
            caller, audience=nats_auth.host_audience(host)
        )
    }


def test_a_host_token_is_taken_only_when_the_engine_is_the_host_it_names():
    """Only the engine forwards host tokens here: those its own hosts received.
    A token another host received (one a module host B read from a request
    of A) is refused, wherever it is presented."""

    async def scenario():
        host = OverflowHost(SECRET, own_host=lambda: ENGINE_HOST)
        assert await host.park(_host_token("caller", ENGINE_HOST), b"reply")
        with pytest.raises(InvalidServiceTokenError, match="host"):
            await host.park(_host_token("caller", MODULE_HOST), b"reply")
        # Over NATS: the same check, as a refusal.
        msg = SimpleNamespace(
            headers=_host_token("caller", MODULE_HOST),
            data=pb.OpenRequest(operation="request").SerializeToString(),
            reply="",
        )
        await host._handle("open", msg)
        assert len(host.sessions) == 1  # the engine's parked reply only
        # Its own token, the caller's abi:nats one, as ever.
        assert await host.park(headers("caller"), b"reply")
        await host.stop()

    asyncio.run(scenario())


def test_a_host_without_an_engine_account_takes_no_host_token():
    async def scenario():
        host = OverflowHost(SECRET, own_host=lambda: None)
        with pytest.raises(InvalidServiceTokenError):
            await host.park(_host_token("caller", ENGINE_HOST), b"reply")
        await host.stop()

    asyncio.run(scenario())

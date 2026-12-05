"""The machine transport: the ``AgentTransport`` contract with the fake ACP
agent on a node in this process, over a real ``nats-server``; what goes to a
node; a lost node; the routing. Needs ``nats-server`` on ``PATH``."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import nats
import pytest

from naas_abi_core.services.agent_session.adapters.secondary.AgentTransportInMemoryAdapter import (
    AgentTransportInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.AgentTransportMachineAdapter import (
    LOST_STATUS,
    AgentTransportMachineAdapter,
    AgentTransportRoutingAdapter,
    check_no_secret,
    credential_names,
)
from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
    MachineNetworkPolicyStaticAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import LaunchSpec
from naas_abi_core.services.agent_session.MachinePorts import (
    Machine,
    StoredMachineNotFound,
)
from naas_abi_core.services.agent_session.tests.agent_session_transport__generic_test import (
    TIMEOUT,
    GenericAgentTransportTest,
    Rpc,
)
from naas_abi_core.services.agent_session.tests.machine_node import (
    FAKE_AGENT_ARGS,
    FAKE_AGENT_COMMAND,
    LoopThread,
    MachineNode,
)
from naas_abi_core.services.iam.tests.authorization_contract import nats_server

TOKEN = "NODE1"
POLICY = b'{"allowed": [{"host": "api.example.com"}]}'


def _machine(owner: str = "alice") -> Machine:
    return Machine(
        id="m-1",
        owner=owner,
        name="Laptop",
        account_id="sa_1",
        account_name="machine/laptop-abc123",
        subject_token=TOKEN,
        os="linux",
        arch="x86_64",
        node_version="test",
        created_at=datetime(2026, 12, 3, tzinfo=UTC),
    )


class Rig:
    """A nats-server, the engine's NATS loop and connection, a node, and the
    transport attached to them."""

    def __init__(self, url: str, root: Path, **transport_options) -> None:
        self.url = url
        self.online = True
        self.machine = _machine()
        self.engine = LoopThread("test-engine-nats")
        self.nc = self.engine.run(nats.connect(url))
        self.node = MachineNode(url, TOKEN, "alice", root / "node").start()
        options: dict[str, Any] = {
            "check_seconds": 0.05,
            "status_seconds": 0.05,
            "call_timeout": 5,
        }
        options.update(transport_options)
        self.transport = AgentTransportMachineAdapter(**options)
        self.transport.bind_machines(self._lookup, lambda machine_id: self.online)
        self.transport.attach(self.nc, self.engine.loop)

    def _lookup(self, machine_id: str) -> Machine:
        if machine_id != self.machine.id:
            raise StoredMachineNotFound(machine_id)
        return self.machine

    def close(self) -> None:
        self.node.close()
        self.engine.run(self.nc.close())
        self.engine.stop()


def fake_spec(owner: str = "alice", session_id: str = "s1", **changes) -> LaunchSpec:
    values: dict = {
        "command": FAKE_AGENT_COMMAND,
        "args": FAKE_AGENT_ARGS,
        "env": {"AGENT_SETTING": "on"},
        "owner": owner,
        "session_id": session_id,
        "machine_id": "m-1",
    }
    values.update(changes)
    return LaunchSpec(**values)


@pytest.fixture
def rig(tmp_path):
    with nats_server() as url:
        rig = Rig(url, tmp_path)
        try:
            yield rig
        finally:
            rig.close()


class TestMachineTransport(GenericAgentTransportTest):
    HAS_PROCESSES = True

    @pytest.fixture
    def transport(self, rig):
        self.rig = rig
        return rig.transport

    def spec(self, owner: str = "alice", session_id: str = "s1") -> LaunchSpec:
        return fake_spec(owner, session_id)

    def state_dir(self, transport, owner, session_id):
        return self.rig.node.folder(owner, session_id) / "state"


# -- what goes to a node -------------------------------------------------------------


def test_the_open_carries_the_launch_and_no_secret(tmp_path):
    with nats_server() as url:
        rig = Rig(
            url,
            tmp_path,
            network_policy=MachineNetworkPolicyStaticAdapter(POLICY),
        )
        try:

            async def run() -> None:
                connection = await rig.transport.open(
                    fake_spec(
                        cwd="work",
                        placement={
                            "image": "ghcr.io/example/agent@sha256:" + "a" * 64,
                            "credentials": "ANTHROPIC_API_KEY, OPENAI_API_KEY",
                        },
                    )
                )
                await connection.close()

            asyncio.run(run())
            opened = rig.node.opens[-1]
            assert opened.session_id == "s1" and opened.owner == "alice"
            assert opened.command == FAKE_AGENT_COMMAND
            assert list(opened.args) == list(FAKE_AGENT_ARGS)
            assert dict(opened.env) == {"AGENT_SETTING": "on"}
            assert opened.cwd == "work"
            assert opened.image.endswith("@sha256:" + "a" * 64)
            assert opened.network_policy == POLICY
            assert list(opened.credentials) == ["ANTHROPIC_API_KEY", "OPENAI_API_KEY"]
            assert opened.direct is False
            # Names of credentials only: no value, no key, no token anywhere.
            assert b"abi_sk_" not in opened.SerializeToString()
        finally:
            rig.close()


@pytest.mark.parametrize(
    "env",
    [
        {"ANTHROPIC_API_KEY": "a value"},
        {"ABI_SESSION_KEY": "a value"},
        {"GITHUB_TOKEN": "a value"},
        {"DB_PASSWORD": "a value"},
        {"SOMETHING": "abi_sk" + "_0123456789"},
    ],
)
def test_a_launch_spec_with_a_secret_is_refused_before_the_node(env):
    with pytest.raises(ValueError, match="secret"):
        check_no_secret(fake_spec(env=env))


def test_non_secret_values_pass():
    check_no_secret(
        fake_spec(env={"ANTHROPIC_BASE_URL": "https://api.example.com", "KEYMAP": "us"})
    )
    assert credential_names({}) == []
    with pytest.raises(ValueError):
        credential_names({"credentials": "bad name"})


def test_no_open_reaches_the_node_with_a_secret(rig):
    async def run() -> None:
        with pytest.raises(ValueError):
            await rig.transport.open(fake_spec(env={"OPENAI_API_KEY": "x"}))

    asyncio.run(run())
    assert rig.node.opens == []


def test_direct_mode_goes_to_the_node_and_comes_back(rig):
    rig.node.allow_direct = True

    async def run() -> str:
        connection = await rig.transport.open(fake_spec(direct=True))
        try:
            assert connection.direct is True
            return connection.cwd
        finally:
            await connection.close()

    cwd = asyncio.run(run())
    assert cwd == str(rig.node.folder("alice", "s1", direct=True))
    assert rig.node.opens[-1].direct is True
    assert rig.node.opens[-1].network_policy == b""  # no sandbox: no policy


def test_a_node_that_refuses_direct_mode_fails_the_open(rig):
    async def run() -> None:
        with pytest.raises(ConnectionError, match="DIRECT_NOT_ALLOWED"):
            await rig.transport.open(fake_spec(direct=True))

    asyncio.run(run())


def test_an_offline_or_unknown_machine_or_another_owner_is_refused(rig):
    async def run() -> None:
        rig.online = False
        with pytest.raises(ConnectionError, match="offline"):
            await rig.transport.open(fake_spec())
        rig.online = True
        with pytest.raises(ConnectionError, match="removed"):
            await rig.transport.open(fake_spec(machine_id="m-2"))
        with pytest.raises(PermissionError):
            await rig.transport.open(fake_spec(owner="bob"))

    asyncio.run(run())
    assert rig.node.opens == []


# -- a lost node -----------------------------------------------------------------------


def test_a_quiet_agent_is_not_a_lost_node(rig):
    async def run() -> None:
        connection = await rig.transport.open(fake_spec())
        try:
            rpc = Rpc(connection)
            session_id = await rpc.open_session()
            await asyncio.sleep(1.0)  # no output: 20 heartbeat checks
            assert connection.exit_status is None and not connection.lost
            answer = await rpc.prompt(session_id, "still there")
            assert answer["result"]["stopReason"] == "end_turn"
        finally:
            await connection.close()

    asyncio.run(run())


def test_no_heartbeat_ends_the_read_and_says_the_node_is_lost(rig):
    async def run() -> None:
        connection = await rig.transport.open(fake_spec())
        try:
            rpc = Rpc(connection)
            await rpc.open_session()
            rig.online = False  # the engine saw no heartbeat for 30 s
            assert await asyncio.wait_for(connection.wait(), TIMEOUT) == LOST_STATUS
            assert connection.lost
            assert "lost" in connection.stderr_tail()
            assert await asyncio.wait_for(connection.read(), TIMEOUT) == b""
            with pytest.raises(ConnectionError):
                await connection.write(b"{}\n")
        finally:
            await connection.close()

    asyncio.run(run())


def test_a_node_that_started_again_has_lost_the_process(rig):
    async def run() -> None:
        connection = await rig.transport.open(fake_spec(session_id="s9"))
        try:
            rpc = Rpc(connection)
            await rpc.open_session()
            rig.node.lose()
            rig.node.come_back()  # its heartbeat goes on: the process is gone
            assert await asyncio.wait_for(connection.wait(), TIMEOUT) == LOST_STATUS
            assert connection.lost
        finally:
            await connection.close()

    asyncio.run(run())
    # The session's folder stays for the next open (session/load).
    assert (rig.node.folder("alice", "s9") / "state").is_dir()


def test_close_session_removes_the_folder_on_the_node(rig):
    async def run() -> None:
        connection = await rig.transport.open(fake_spec(session_id="s5"))
        await Rpc(connection).open_session()
        await connection.close()
        await rig.transport.close_session(rig.machine, "s5")

    asyncio.run(run())
    assert not rig.node.folder("alice", "s5").exists()
    assert rig.node.closed_sessions == ["s5"]


def test_without_a_link_an_open_fails_and_a_release_waits(tmp_path):
    transport = AgentTransportMachineAdapter()
    transport.bind_machines(lambda machine_id: _machine(), lambda machine_id: True)

    async def run() -> None:
        with pytest.raises(ConnectionError, match="NATS"):
            await transport.open(fake_spec())

    asyncio.run(run())
    assert transport.release(_machine(), "s1") is False


# -- routing -------------------------------------------------------------------------


def test_routing_sends_a_machine_session_to_the_node_and_others_to_the_default(
    rig, tmp_path
):
    default = AgentTransportInMemoryAdapter(state_root=str(tmp_path / "hosted"))
    routing = AgentTransportRoutingAdapter(default, rig.transport)

    async def run() -> None:
        hosted = await routing.open(
            LaunchSpec(command="fake-acp-agent", owner="alice", session_id="h1")
        )
        await hosted.close()
        on_machine = await routing.open(fake_spec(session_id="m1"))
        await on_machine.close()

    asyncio.run(run())
    assert [o.session_id for o in rig.node.opens] == ["m1"]
    assert routing.on_machines is rig.transport

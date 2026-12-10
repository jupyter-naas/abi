"""The machine transport: the ``AgentTransport`` contract with the fake ACP
agent on the real node (``naas_abi_sdk.node.server.NodeServer``, the fake
OpenShell gateway) in this process, over a real ``nats-server``; what goes to
a node and what it refuses; a lost node; the watch; the routing. Needs
``nats-server`` on ``PATH`` and the ``openshell`` package (core's
``openshell`` extra)."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("openshell")

import nats
from naas_abi_sdk.node.server import CallFailed

from naas_abi_core.services.agent_session.adapters.secondary.AgentTransportInMemoryAdapter import (
    AgentTransportInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.AgentTransportMachineAdapter import (
    LOST_STATUS,
    AgentTransportMachineAdapter,
    AgentTransportRoutingAdapter,
    NodeCallError,
    check_no_secret,
    credential_names,
)
from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
    MachineNetworkPolicyStaticAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    LaunchSpec,
    TerminalSize,
)
from naas_abi_core.services.agent_session.MachinePorts import (
    Machine,
    StoredMachineNotFound,
)
from naas_abi_core.services.agent_session.tests.abi_node import (
    FAKE_AGENT_ARGS,
    FAKE_AGENT_COMMAND,
    IMAGE,
    AbiNode,
    LoopThread,
)
from naas_abi_core.services.agent_session.tests.agent_session_transport__generic_test import (
    TIMEOUT,
    GenericAgentTransportTest,
    Rpc,
)
from naas_abi_core.services.iam.tests.authorization_contract import nats_server

TOKEN = "NODE1"
POLICY = b'{"allowed": [{"host": "api.example.com", "binaries": ["/usr/bin/python3"]}]}'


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
    """A nats-server, the engine's NATS loop and connection, the node, and the
    transport attached to them."""

    def __init__(self, url: str, root: Path, **transport_options: Any) -> None:
        self.url = url
        self.online: Any = lambda machine_id: True
        self.machine = _machine()
        self.engine = LoopThread("test-engine-nats")
        self.nc = self.engine.run(nats.connect(url))
        self.node = AbiNode(url, TOKEN, "alice", root / "node").start()
        options: dict[str, Any] = {
            "check_seconds": 0.05,
            "status_seconds": 0.05,
            "call_timeout": 5,
        }
        options.update(transport_options)
        self.transport = AgentTransportMachineAdapter(**options)
        self.transport.bind_machines(self._lookup, lambda m: self.online(m))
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
        "placement": {"image": IMAGE},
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
    HAS_PTY = False  # a node runs ACP processes only: no takeover on a machine
    TAKES_FILES = False  # node/v1 writes no file yet: refused, no paste folder

    @pytest.fixture
    def transport(self, rig):
        self.rig = rig
        return rig.transport

    def spec(self, owner: str = "alice", session_id: str = "s1") -> LaunchSpec:
        return fake_spec(owner, session_id)

    def state_dir(self, transport, owner, session_id):
        return self.rig.node.folder(session_id) / "state"


# -- what goes to a node, and what it refuses --------------------------------------


def test_the_open_carries_the_launch_and_no_secret(tmp_path):
    with nats_server() as url:
        rig = Rig(
            url,
            tmp_path,
            network_policy=MachineNetworkPolicyStaticAdapter(POLICY),
        )
        try:
            rig.node.add_credential("ANTHROPIC_API_KEY", "abi-claude-code")
            rig.node.add_credential("OPENAI_API_KEY", "abi-codex")

            async def run() -> tuple[str, str]:
                connection = await rig.transport.open(
                    fake_spec(
                        cwd="work",
                        placement={
                            "image": IMAGE,
                            "credentials": "ANTHROPIC_API_KEY, OPENAI_API_KEY",
                        },
                    )
                )
                try:
                    return connection.cwd, connection.output_inbox
                finally:
                    await connection.close()

            cwd, inbox = asyncio.run(run())
            # The node's own output subject, on its subtree: not an _INBOX.
            assert inbox.startswith(f"abi.node.{TOKEN}.out.")
            assert cwd == "/sandbox/work"
            opened = rig.node.opens[-1]
            assert opened.session_id == "s1" and opened.owner == "alice"
            assert opened.command == FAKE_AGENT_COMMAND
            assert list(opened.args) == list(FAKE_AGENT_ARGS)
            assert dict(opened.env) == {"AGENT_SETTING": "on"}
            assert opened.cwd == "work"
            assert opened.image == IMAGE
            assert opened.network_policy == POLICY
            assert list(opened.credentials) == ["ANTHROPIC_API_KEY", "OPENAI_API_KEY"]
            assert opened.direct is False
            # Names of credentials only: no value, no key, no token anywhere.
            sent = opened.SerializeToString()
            assert b"machine-local" not in sent and b"abi_sk_" not in sent
        finally:
            rig.close()


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"placement": {}}, "IMAGE_NOT_PINNED"),  # a profile with no image
        ({"placement": {"image": "ghcr.io/example/agent:latest"}}, "IMAGE_NOT_PINNED"),
        ({"cwd": "../outside"}, "INVALID_ARGUMENT"),
        ({"env": {"BAD-NAME": "x"}}, "INVALID_ARGUMENT"),
        (
            {"placement": {"image": IMAGE, "credentials": "NOT_HERE"}},
            "CREDENTIAL_MISSING",
        ),
    ],
)
def test_the_node_refuses_an_open_it_cannot_run(rig, changes, code):
    async def run() -> None:
        with pytest.raises(ConnectionError, match=code):
            await rig.transport.open(fake_spec(**changes))

    asyncio.run(run())


def _secret_like() -> dict[str, str]:
    """Values shaped like real keys, made at run time (no key in the source)."""
    return {
        "anthropic": "sk-" + "ant-" + "a1" * 12,
        "github": "gh" + "p_" + "B2" * 18,
        "aws": "AK" + "IA" + "C3D4" * 4,
        "url": "postgres://" + "user:" + "pw" + "@db.example.com/app",
        "abi": "abi_" + "sk_" + "0123456789",
    }


@pytest.mark.parametrize(
    "case",
    [
        "API_KEY_NAME",
        "SESSION_KEY_NAME",
        "TOKEN_NAME",
        "PASSWORD_NAME",
        "PGPASSWORD",
        "MYSQL_PWD",
        "DATABASE_URL",
        "ARG_ANTHROPIC",
        "ARG_GITHUB",
        "VALUE_AWS",
        "VALUE_ABI",
    ],
)
def test_a_launch_spec_with_a_secret_is_refused_before_the_node(case):
    values = _secret_like()
    changes = {
        "API_KEY_NAME": {"env": {"ANTHROPIC_API_KEY": "a value"}},
        "SESSION_KEY_NAME": {"env": {"ABI_SESSION_KEY": "a value"}},
        "TOKEN_NAME": {"env": {"GITHUB_TOKEN": "a value"}},
        "PASSWORD_NAME": {"env": {"DB_PASSWORD": "a value"}},
        "PGPASSWORD": {"env": {"PGPASSWORD": "a value"}},
        "MYSQL_PWD": {"env": {"MYSQL_PWD": "a value"}},
        "DATABASE_URL": {"env": {"DATABASE_URL": values["url"]}},
        "ARG_ANTHROPIC": {"args": ("--key", values["anthropic"])},
        "ARG_GITHUB": {"args": (f"--header=Authorization: {values['github']}",)},
        "VALUE_AWS": {"env": {"SOMETHING": values["aws"]}},
        "VALUE_ABI": {"env": {"SOMETHING": values["abi"]}},
    }[case]
    with pytest.raises(ValueError, match="secret") as refused:
        check_no_secret(fake_spec(**changes))
    for value in values.values():
        assert value not in str(refused.value)  # the message never shows one


def test_non_secret_values_pass():
    check_no_secret(
        fake_spec(
            env={
                "ANTHROPIC_BASE_URL": "https://api.example.com",
                "KEYMAP": "us",
                "PWD_HINT": "no",
                "HTTP_PROXY": "http://proxy.example.com:3128",
            },
            args=("--model", "sonnet", "https://user@example.com/repo.git"),
        )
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


def test_a_terminal_is_refused_before_the_node(rig):
    async def run() -> None:
        with pytest.raises(ValueError, match="no terminal"):
            await rig.transport.open(fake_spec(), terminal=TerminalSize(80, 24))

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
    assert cwd == str(rig.node.folder("s1", direct=True))
    assert rig.node.opens[-1].direct is True
    assert rig.node.opens[-1].network_policy == b""  # no sandbox: no policy


def test_a_node_that_refuses_direct_mode_fails_the_open(rig):
    async def run() -> None:
        with pytest.raises(ConnectionError, match="DIRECT_NOT_ALLOWED"):
            await rig.transport.open(fake_spec(direct=True))

    asyncio.run(run())


# A node's ``open`` answer names the subject of the process's output, and the
# engine pulls it with its own NATS rights. A hostile node (its owner changed
# their abi-node) names another subject: each one is refused before anything
# goes on it, and the process is killed on the node's own ``kill`` subject.
HOSTILE_OUTPUT_SUBJECTS = {
    "jetstream-api": lambda pid: "$JS.API.STREAM.DELETE.X",
    "jetstream-purge": lambda pid: "$JS.API.STREAM.PURGE.X",
    "kv-key": lambda pid: "$KV.engine_lease.leader",
    "another-node": lambda pid: f"abi.node.NODE2.out.{pid}.secret",
    "own-operation": lambda pid: f"abi.node.{TOKEN}.close_session",
    "wildcard-process": lambda pid: f"abi.node.{TOKEN}.out.*.secret",
    "wildcard-tail": lambda pid: f"abi.node.{TOKEN}.out.{pid}.>",
    "another-process": lambda pid: f"abi.node.{TOKEN}.out.ffff{pid}.secret",
    "extra-token": lambda pid: f"abi.node.{TOKEN}.out.{pid}.secret.more",
}


@pytest.mark.parametrize("hostile", sorted(HOSTILE_OUTPUT_SUBJECTS))
def test_an_output_subject_outside_the_node_subtree_is_refused(rig, hostile):
    server = rig.node.server
    assert server is not None
    opened, killed = server._op_open, server._op_kill
    answered: list[Any] = []
    kills: list[str] = []

    async def hostile_open(request: Any) -> Any:
        answer = await opened(request)
        answer.output_inbox = HOSTILE_OUTPUT_SUBJECTS[hostile](answer.process_id)
        answered.append(answer)
        return answer

    async def kill(request: Any) -> Any:
        kills.append(request.process_id)
        return await killed(request)

    server._op_open = hostile_open  # type: ignore[method-assign]
    server._op_kill = kill  # type: ignore[method-assign]

    async def run() -> list[str]:
        observer = await nats.connect(rig.url)
        seen: list[str] = []

        async def note(message: Any) -> None:
            seen.append(message.subject)

        try:
            # ">" may not cover subjects that start with "$": watch them too.
            for watched in (">", "$JS.>", "$KV.>"):
                await observer.subscribe(watched, cb=note)
            await observer.flush()
            with pytest.raises(NodeCallError, match="BAD_OUTPUT_SUBJECT"):
                await rig.transport.open(fake_spec(session_id="s9"))
            await asyncio.sleep(0.3)
            await observer.flush()
            return seen
        finally:
            await observer.close()

    seen = asyncio.run(run())
    (answer,) = answered
    assert f"abi.node.{TOKEN}.open" in seen  # the observer sees the traffic
    assert answer.output_inbox not in seen
    assert not [s for s in seen if s.startswith(("$JS", "$KV", "abi.node.NODE2"))]
    assert not [s for s in seen if ".out." in s]  # nothing pulled at all
    assert kills == [answer.process_id]
    deadline = time.monotonic() + TIMEOUT
    while server.processes[answer.process_id].ended_at is None:
        assert time.monotonic() < deadline, "the refused process still runs"
        time.sleep(0.05)


def test_an_offline_or_unknown_machine_or_another_owner_is_refused(rig):
    async def run() -> None:
        rig.online = lambda machine_id: False
        with pytest.raises(ConnectionError, match="offline"):
            await rig.transport.open(fake_spec())
        rig.online = lambda machine_id: True
        with pytest.raises(ConnectionError, match="removed"):
            await rig.transport.open(fake_spec(machine_id="m-2"))
        with pytest.raises(PermissionError):
            await rig.transport.open(fake_spec(owner="bob"))

    asyncio.run(run())
    assert rig.node.opens == []


# -- a lost node, and the watch --------------------------------------------------------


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
            rig.online = lambda machine_id: False  # no heartbeat for 30 s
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
            rig.node.crash()  # no close frame
            rig.node.come_back()  # its heartbeat goes on: the process is gone
            assert await asyncio.wait_for(connection.wait(), TIMEOUT) == LOST_STATUS
            assert connection.lost
        finally:
            await connection.close()

    asyncio.run(run())
    # The session's sandbox stays for the next open (session/load).
    assert rig.node.has_sandbox("s9")
    assert (rig.node.folder("s9") / "state").is_dir()


def test_the_stderr_tail_is_there_when_the_output_ends(tmp_path):
    """An agent that stops at once (it cannot start): when ``read`` gives the
    end of the output, ``stderr_tail`` already holds what the process wrote,
    because the runner reads it then for its ``start_failed`` event. The
    status polls are far apart here, as in a deployment."""
    failing = (
        "-c",
        "import sys; sys.stderr.write('agent: cannot start\\n'); sys.exit(2)",
    )
    with nats_server() as url:
        rig = Rig(url, tmp_path, status_seconds=600)
        try:

            async def run() -> None:
                connection = await rig.transport.open(fake_spec(args=failing))
                try:
                    while await asyncio.wait_for(connection.read(), TIMEOUT):
                        pass
                    assert "agent: cannot start" in connection.stderr_tail()
                    assert await asyncio.wait_for(connection.wait(), TIMEOUT) == 2
                finally:
                    await connection.close()

            asyncio.run(run())
        finally:
            rig.close()


def test_an_ended_process_the_node_forgot_keeps_its_exit_status(rig):
    """``status`` gives NOT_FOUND after the close frame ``exit <n>`` (a
    concurrent ``close_session``, or the node's 10 minutes): that exit, not a
    lost node."""
    server = rig.node.server
    assert server is not None
    status = server._op_status

    async def forgotten(request: Any) -> Any:
        running = server.processes.get(request.process_id)
        if running is not None and running.ended_at is not None:
            raise CallFailed("NOT_FOUND", f"No process {request.process_id}")
        return await status(request)

    server._op_status = forgotten  # type: ignore[method-assign]

    async def run() -> None:
        connection = await rig.transport.open(fake_spec(session_id="s4"))
        try:
            rpc = Rpc(connection)
            session_id = await rpc.open_session()
            # The agent exits (status 3) and never answers this prompt.
            prompt = asyncio.ensure_future(rpc.prompt(session_id, "exit"))
            try:
                assert await asyncio.wait_for(connection.wait(), TIMEOUT) == 3
                assert not connection.lost
            finally:
                prompt.cancel()
                await asyncio.gather(prompt, return_exceptions=True)
        finally:
            await connection.close()

    asyncio.run(run())


def test_a_watch_that_fails_ends_the_process_as_lost(rig):
    def broken(machine_id: str) -> bool:
        raise OSError("the store is down")

    async def run() -> None:
        connection = await rig.transport.open(fake_spec(session_id="s6"))
        try:
            await Rpc(connection).open_session()
            rig.online = broken
            assert await asyncio.wait_for(connection.wait(), TIMEOUT) == LOST_STATUS
            assert connection.lost
            assert await asyncio.wait_for(connection.read(), TIMEOUT) == b""
        finally:
            await connection.close()

    asyncio.run(run())


def test_close_returns_when_the_engine_nats_loop_stopped(rig):
    """A link whose loop no longer runs: ``close`` (kill, reader stop) and
    ``read`` end within their timeouts, they do not wait for ever."""
    link_loop = LoopThread("test-link")
    nc = link_loop.run(nats.connect(rig.url))
    rig.transport.attach(nc, link_loop.loop)
    rig.transport.call_timeout = 1

    async def run() -> float:
        connection = await rig.transport.open(fake_spec(session_id="s7"))
        await Rpc(connection).open_session()
        link_loop.loop.call_soon_threadsafe(link_loop.loop.stop)
        started = time.monotonic()
        await asyncio.wait_for(connection.close(), 30)
        assert await asyncio.wait_for(connection.read(), 5) == b""
        return time.monotonic() - started

    try:
        assert asyncio.run(run()) < 20
    finally:
        rig.transport.attach(rig.nc, rig.engine.loop)
        link_loop.stop()


def test_close_session_removes_the_sandbox_on_the_node(rig):
    async def run() -> None:
        connection = await rig.transport.open(fake_spec(session_id="s5"))
        await Rpc(connection).open_session()
        await connection.close()
        assert rig.node.has_sandbox("s5")
        await rig.transport.close_session(rig.machine, "s5")

    asyncio.run(run())
    assert not rig.node.has_sandbox("s5")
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

"""The ``AgentTransport`` contract, with the fake ACP agent.

An adapter's test subclasses ``GenericAgentTransportTest`` and gives:

* ``transport``: the adapter, ready to open agents;
* ``spec(owner, session_id)``: a launch spec that starts the fake ACP agent
  (``python -m naas_abi_core.services.agent_session.testing.fake_acp_agent``,
  or the adapter's way to run it);
* ``HAS_PROCESSES``: whether agents are processes, whose children ``close``
  must stop too.

Each test runs one event loop (``asyncio.run``): the adapter's streams belong
to the loop that opened them.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any, ClassVar

import pytest

from naas_abi_core.services.agent_session.acp_transport import ByteStreamTransport
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    AgentConnection,
    AgentTransport,
    LaunchSpec,
)

TIMEOUT = 20


class Rpc:
    """A bare JSON-RPC client over the transport's byte stream."""

    def __init__(self, connection: AgentConnection) -> None:
        self.connection = connection
        self.wire = ByteStreamTransport(connection)
        self.next_id = 0
        self.notifications: list[dict[str, Any]] = []

    async def call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self.next_id += 1
        await self.wire.send(
            {"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params}
        )
        while True:
            message = await asyncio.wait_for(self.wire.receive(), TIMEOUT)
            assert message is not None, "the agent stopped"
            if message.get("id") == self.next_id and "method" not in message:
                return message
            self.notifications.append(message)

    async def open_session(self) -> str:
        reply = await self.call(
            "initialize", {"protocolVersion": 1, "clientCapabilities": {}}
        )
        assert reply["result"]["protocolVersion"] == 1
        created = await self.call(
            "session/new", {"cwd": self.connection.cwd, "mcpServers": []}
        )
        return created["result"]["sessionId"]

    async def prompt(self, session_id: str, text: str) -> dict[str, Any]:
        return await self.call(
            "session/prompt",
            {"sessionId": session_id, "prompt": [{"type": "text", "text": text}]},
        )

    def said(self) -> list[str]:
        return [
            n["params"]["update"]["content"]["text"]
            for n in self.notifications
            if n.get("method") == "session/update"
            and n["params"]["update"].get("sessionUpdate") == "agent_message_chunk"
        ]


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    stat = Path(f"/proc/{pid}/stat")
    if stat.exists():
        text = stat.read_text()
        return text[text.rfind(")") + 2 :].split()[:1] != ["Z"]
    return True


class GenericAgentTransportTest:
    HAS_PROCESSES: ClassVar[bool] = True

    @pytest.fixture
    def transport(self, tmp_path: Path) -> AgentTransport:
        raise NotImplementedError

    def spec(self, owner: str = "alice", session_id: str = "s1") -> LaunchSpec:
        raise NotImplementedError

    def state_dir(
        self, transport: AgentTransport, owner: str, session_id: str
    ) -> Path | None:
        """Where the fake agent keeps its files, when the test can see them."""
        return None

    def test_open_gives_a_duplex_byte_stream(self, transport):
        async def run() -> None:
            connection = await transport.open(self.spec())
            try:
                rpc = Rpc(connection)
                reply = await rpc.call(
                    "initialize", {"protocolVersion": 1, "clientCapabilities": {}}
                )
                assert reply["result"]["agentInfo"]["name"] == "fake-acp-agent"
                assert reply["result"]["agentCapabilities"]["loadSession"] is True
                session_id = await rpc.open_session()
                answer = await rpc.prompt(session_id, "hello there")
                assert answer["result"]["stopReason"] == "end_turn"
                assert rpc.said() == ["echo: hello there"]
                assert connection.exit_status is None
            finally:
                await connection.close()

        asyncio.run(run())

    def test_stderr_tail_and_exit_status(self, transport):
        async def run() -> None:
            connection = await transport.open(self.spec())
            try:
                rpc = Rpc(connection)
                session_id = await rpc.open_session()
                await rpc.prompt(session_id, "stderr")
                for _ in range(100):
                    if "a line on stderr" in connection.stderr_tail():
                        break
                    await asyncio.sleep(0.02)
                assert "a line on stderr" in connection.stderr_tail()
                await rpc.wire.send(
                    {
                        "jsonrpc": "2.0",
                        "id": 99,
                        "method": "session/prompt",
                        "params": {
                            "sessionId": session_id,
                            "prompt": [{"type": "text", "text": "exit"}],
                        },
                    }
                )
                assert await asyncio.wait_for(connection.wait(), TIMEOUT) == 3
                assert connection.exit_status == 3
                while await asyncio.wait_for(connection.read(), TIMEOUT):
                    pass  # what it wrote before it stopped, then the end
                with pytest.raises(ConnectionError):
                    await connection.write(b"{}\n")
            finally:
                await connection.close()

        asyncio.run(run())

    def test_close_stops_the_agent_and_its_children(self, transport):
        async def run() -> None:
            connection = await transport.open(self.spec(session_id="s2"))
            rpc = Rpc(connection)
            session_id = await rpc.open_session()
            child = None
            if self.HAS_PROCESSES:
                await rpc.prompt(session_id, "spawn")
                state = self.state_dir(transport, "alice", "s2")
                assert state is not None
                child = int((state / "child.pid").read_text())
                assert _alive(child)
            await connection.close()
            assert connection.exit_status is not None
            await connection.close()  # can be done again
            if child is not None:
                deadline = time.monotonic() + 5
                while _alive(child) and time.monotonic() < deadline:
                    await asyncio.sleep(0.05)
                assert not _alive(child)

        asyncio.run(run())

    def test_the_next_open_of_a_session_loads_it(self, transport):
        async def run() -> None:
            first = await transport.open(self.spec(session_id="s3"))
            rpc = Rpc(first)
            session_id = await rpc.open_session()
            await rpc.prompt(session_id, "hello")
            await first.close()
            second = await transport.open(self.spec(session_id="s3"))
            try:
                rpc = Rpc(second)
                await rpc.call(
                    "initialize", {"protocolVersion": 1, "clientCapabilities": {}}
                )
                loaded = await rpc.call(
                    "session/load",
                    {"cwd": second.cwd, "sessionId": session_id, "mcpServers": []},
                )
                assert "result" in loaded
                assert rpc.said() == ["echo: hello"]  # the history, sent again
            finally:
                await second.close()

        asyncio.run(run())


def said_json(rpc: Rpc) -> dict[str, Any]:
    return json.loads(rpc.said()[-1])

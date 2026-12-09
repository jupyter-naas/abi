"""The ``AgentTransport`` contract, with the fake ACP agent.

An adapter's test subclasses ``GenericAgentTransportTest`` and gives:

* ``transport``: the adapter, ready to open agents;
* ``spec(owner, session_id)``: a launch spec that starts the fake ACP agent
  (``python -m naas_abi_core.services.agent_session.testing.fake_acp_agent``,
  or the adapter's way to run it);
* ``HAS_PROCESSES``: whether agents are processes, whose children ``close``
  must stop too;
* ``HAS_PTY``: whether ``open`` takes a terminal size (a process on a PTY:
  the fake agent's TUI mode, ``tui_spec``).
* ``TAKES_FILES``: whether it writes a person's files (``put_file``); else it
  must refuse them, with no paste folder;
* ``file_target(owner, session_id)``: the session whose files a test writes
  (its placement, for a transport whose agents run in a sandbox);
* ``local_path(path)``: where the test reads a path that the agent sees (the
  same path, unless the sandbox's root is a folder of the test).

Each test runs one event loop (``asyncio.run``): the adapter's streams belong
to the loop that opened them.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ClassVar

import pytest

from naas_abi_core.services.agent_session.acp_transport import ByteStreamTransport
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    AgentConnection,
    AgentTransport,
    FileTarget,
    FileWriteError,
    InvalidContentError,
    LaunchSpec,
    TerminalSize,
)
from naas_abi_core.services.agent_session.paste_files import (
    PASTES_FOLDER,
    clean_name,
    file_id_ok,
    file_uri,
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

    async def prompt(
        self, session_id: str, text: str, links: list[dict[str, Any]] | None = None
    ) -> dict[str, Any]:
        return await self.call(
            "session/prompt",
            {
                "sessionId": session_id,
                "prompt": [{"type": "text", "text": text}, *(links or [])],
            },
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


async def read_until(
    connection: AgentConnection, text: str, seen: bytearray | None = None
) -> bytearray:
    """Read a terminal's output until ``text`` is in it (``seen`` keeps what
    was read before)."""
    seen = bytearray() if seen is None else seen
    deadline = time.monotonic() + TIMEOUT
    while text.encode() not in seen:
        left = deadline - time.monotonic()
        assert left > 0, f"{text!r} not in the terminal's output: {bytes(seen)!r}"
        data = await asyncio.wait_for(connection.read(), left)
        assert data, f"the terminal ended before {text!r}: {bytes(seen)!r}"
        seen.extend(data)
    return seen


async def _pieces(*pieces: bytes) -> AsyncIterator[bytes]:
    for piece in pieces:
        yield piece


async def _cut(data: bytes) -> AsyncIterator[bytes]:
    """A stream that stops before its end."""
    yield data
    raise RuntimeError("the upload stopped")


class GenericAgentTransportTest:
    HAS_PROCESSES: ClassVar[bool] = True
    HAS_PTY: ClassVar[bool] = True
    TAKES_FILES: ClassVar[bool] = True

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

    def tui_spec(self, owner: str, session_id: str, acp_session_id: str) -> LaunchSpec:
        """The fake agent's TUI on the ACP session ``acp_session_id``."""
        spec = self.spec(owner, session_id)
        return replace(spec, args=(*spec.args, "--tui", acp_session_id))

    async def _acp_session(self, transport: AgentTransport, session_id: str) -> str:
        """An ACP session with one turn (``hello``); its agent stopped."""
        connection = await transport.open(self.spec(session_id=session_id))
        try:
            rpc = Rpc(connection)
            acp_id = await rpc.open_session()
            await rpc.prompt(acp_id, "hello")
            return acp_id
        finally:
            await connection.close()

    def _needs_pty(self) -> None:
        if not self.HAS_PTY:
            pytest.skip("This transport opens no terminal")

    def file_target(self, owner: str = "alice", session_id: str = "s1") -> FileTarget:
        return FileTarget(owner=owner, session_id=session_id)

    def local_path(self, path: str) -> Path:
        return Path(path)

    # -- a person's files ---------------------------------------------------------------

    def test_put_file_writes_a_file_that_the_agent_reads(self, transport):
        data = os.urandom(1024 * 1024 + 17)
        name = clean_name("notes de réunion (v2).txt", "text/plain", datetime.now(UTC))
        target = self.file_target(session_id="s5")

        async def run() -> tuple[str, list[str]]:
            if not self.TAKES_FILES:
                assert transport.paste_folder(target) is None
                with pytest.raises(InvalidContentError):
                    await transport.put_file(target, name=name, chunks=_pieces(data))
                return "", []
            path = await transport.put_file(
                target, name=name, chunks=_pieces(data[:1000], data[1000:])
            )
            connection = await transport.open(self.spec(session_id="s5"))
            try:
                rpc = Rpc(connection)
                session_id = await rpc.open_session()
                link = {
                    "type": "resource_link",
                    "uri": file_uri(str(self.local_path(path))),
                    "name": name,
                }
                await rpc.prompt(session_id, "files", [link])
                return path, rpc.said()
            finally:
                await connection.close()

        path, said = asyncio.run(run())
        if not self.TAKES_FILES:
            return
        folder = transport.paste_folder(target)
        assert folder is not None and path.startswith(folder + "/")
        file_id, _, rest = path[len(folder) + 1 :].partition("/")
        assert file_id_ok(file_id) and rest == name
        assert said == [f"{name} {len(data)} {hashlib.sha256(data).hexdigest()}"]
        local = self.local_path(path)
        assert local.read_bytes() == data
        assert oct(local.stat().st_mode & 0o777) == oct(0o600)

    def test_put_file_keeps_each_name_in_the_paste_folder(self, transport):
        if not self.TAKES_FILES:
            return
        target = self.file_target(session_id="s6")
        now = datetime(2026, 12, 7, 10, 30, 5, tzinfo=UTC)
        names = [
            clean_name(raw, kind, now)
            for raw, kind in (
                ("my report.pdf", "application/pdf"),
                ("../../etc/passwd", None),
                ("a/b/c.txt", "text/plain"),
                (".bashrc", None),
                ("café ☕.md", "text/markdown"),
                ("image.png", "image/png"),
            )
        ]
        assert names == [
            "my-report.pdf",
            "etc-passwd",
            "a-b-c.txt",
            "bashrc",
            "caf---.md",
            "pasted-20261207-103005.png",
        ]

        async def run() -> list[str]:
            return [
                await transport.put_file(target, name=name, chunks=_pieces(b"x"))
                for name in names
            ]

        paths = asyncio.run(run())
        folder = transport.paste_folder(target)
        assert folder is not None
        for path, name in zip(paths, names, strict=True):
            assert path.startswith(folder + "/") and path.endswith("/" + name)
            assert path.count("/") == folder.count("/") + 2
        assert len({p.rsplit("/", 2)[1] for p in paths}) == len(paths)

        async def bad() -> None:
            await transport.put_file(target, name="a/b", chunks=_pieces(b"x"))

        with pytest.raises(FileWriteError):
            asyncio.run(bad())

    def test_a_stream_that_stops_leaves_nothing(self, transport):
        if not self.TAKES_FILES:
            return
        target = self.file_target(session_id="s7")

        async def run() -> None:
            await transport.put_file(
                target, name="cut.bin", chunks=_cut(os.urandom(4096))
            )

        with pytest.raises(RuntimeError, match="the upload stopped"):
            asyncio.run(run())
        folder = transport.paste_folder(target)
        assert folder is not None
        local = self.local_path(folder)
        left = [p for p in local.rglob("*")] if local.exists() else []
        assert not [p for p in left if p.is_file()]
        assert not any(".part-" in p.name for p in left)

    def test_remove_files_removes_the_folder_and_can_be_done_again(self, transport):
        target = self.file_target(session_id="s8")

        async def run() -> str | None:
            path = None
            if self.TAKES_FILES:
                path = await transport.put_file(
                    target, name="a.txt", chunks=_pieces(b"hello")
                )
            await transport.remove_files(target)
            await transport.remove_files(target)  # no harm
            return path

        path = asyncio.run(run())
        if path is None:
            return
        folder = transport.paste_folder(target)
        assert folder is not None and f"/{PASTES_FOLDER}" in folder
        assert not self.local_path(path).exists()
        assert not self.local_path(folder).exists()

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

    # -- a process on a PTY (``open(spec, terminal=...)``) -------------------------

    def test_a_terminal_runs_the_tui_on_the_same_session(self, transport):
        """Output, input, the size, the exit status; the TUI's turn is in the
        history that the next ``session/load`` sends."""
        self._needs_pty()

        async def run() -> None:
            acp_id = await self._acp_session(transport, "t1")
            tui = await transport.open(
                self.tui_spec("alice", "t1", acp_id), terminal=TerminalSize(100, 30)
            )
            try:
                seen = await read_until(tui, "> ")
                await tui.write(b"/size\r")
                seen = await read_until(tui, "30 100", seen)
                await tui.write(b"/term\r")  # a TUI has a terminal type
                seen = await read_until(tui, "term=xterm-256color", seen)
                await tui.write(b"a turn in the terminal\r")
                await read_until(tui, "echo: a turn in the terminal", seen)
                await tui.write(b"/exit 4\r")
                assert await asyncio.wait_for(tui.wait(), TIMEOUT) == 4
                assert tui.exit_status == 4
                while await asyncio.wait_for(tui.read(), TIMEOUT):
                    pass
            finally:
                await tui.close()
            again = await transport.open(self.spec(session_id="t1"))
            try:
                rpc = Rpc(again)
                await rpc.call(
                    "initialize", {"protocolVersion": 1, "clientCapabilities": {}}
                )
                await rpc.call(
                    "session/load",
                    {"cwd": again.cwd, "sessionId": acp_id, "mcpServers": []},
                )
                assert rpc.said() == ["echo: hello", "echo: a turn in the terminal"]
            finally:
                await again.close()

        asyncio.run(run())

    def test_resize_changes_the_terminal_size_and_the_tui_draws_again(self, transport):
        self._needs_pty()

        async def run() -> None:
            acp_id = await self._acp_session(transport, "t2")
            tui = await transport.open(
                self.tui_spec("alice", "t2", acp_id), terminal=TerminalSize(80, 24)
            )
            try:
                seen = await read_until(tui, "> ")
                await tui.resize(120, 40)
                seen = await read_until(tui, "[redraw 40 120]", seen)
                await tui.write(b"/size\r")
                await read_until(tui, "40 120", seen)
            finally:
                await tui.close()
            assert tui.exit_status is not None

        asyncio.run(run())

    def test_close_stops_the_tui_and_its_children(self, transport):
        self._needs_pty()

        async def run() -> None:
            acp_id = await self._acp_session(transport, "t3")
            tui = await transport.open(
                self.tui_spec("alice", "t3", acp_id), terminal=TerminalSize(80, 24)
            )
            await read_until(tui, "> ")
            child = None
            if self.HAS_PROCESSES:
                await tui.write(b"spawn\r")
                await read_until(tui, "\r\n> ")
                state = self.state_dir(transport, "alice", "t3")
                assert state is not None
                pid_file = state / "child.pid"
                deadline = time.monotonic() + TIMEOUT
                while not pid_file.exists() and time.monotonic() < deadline:
                    await asyncio.sleep(0.02)
                child = int(pid_file.read_text())
                assert _alive(child)
            await tui.close()
            assert tui.exit_status is not None
            await tui.close()  # can be done again
            assert await asyncio.wait_for(tui.read(), TIMEOUT) == b""
            if child is not None:
                deadline = time.monotonic() + 5
                while _alive(child) and time.monotonic() < deadline:
                    await asyncio.sleep(0.05)
                assert not _alive(child)

        asyncio.run(run())

    def test_a_process_with_no_terminal_takes_no_resize(self, transport):
        async def run() -> None:
            connection = await transport.open(self.spec(session_id="t4"))
            try:
                with pytest.raises(NotImplementedError):
                    await connection.resize(100, 30)
            finally:
                await connection.close()

        asyncio.run(run())


def said_json(rpc: Rpc) -> dict[str, Any]:
    return json.loads(rpc.said()[-1])

"""Agents in this process (tests): each ``open`` runs an agent coroutine on the
caller's event loop, joined to the connection by a byte pipe in each way.

``agent`` is called with the launch spec and the agent's end of the pipe (an
``AgentConnection`` too: it reads what the client writes, and the reverse). The
default agent is the fake ACP agent, with its history in
``<state_root>/<owner>/<session>``, so ``session/load`` works on the next open.

Opened with a terminal size, the agent's end has ``terminal`` (the size) and
calls ``on_resize`` at each ``resize``; the default agent is then the fake
agent's TUI mode (``--tui <ACP session id>`` in the spec's arguments).

A person's files go to ``<files_root>/<owner>/<session>/.pastes/<file id>/<name>``
on this host's disk (``files_root``: a new temporary folder by default), where
the fake agent reads them. ``get_file`` reads a regular file of
``<files_root>/<owner>/<session>``, as the local-process transport does.
"""

from __future__ import annotations

import asyncio
import re
import tempfile
import threading
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from pathlib import Path

from naas_abi_core.services.agent_session.adapters.secondary.local_paste_files import (
    put_local_file,
    read_local_file,
    remove_local_files,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    AgentConnection,
    AgentTransport,
    FileTarget,
    LaunchSpec,
    SandboxFile,
    TerminalSize,
)
from naas_abi_core.services.agent_session.paste_files import PASTES_FOLDER

STDERR_TAIL_BYTES = 4096
_SAFE_SEGMENT = re.compile(r"[A-Za-z0-9._@:-]{1,128}")


class AgentExit(Exception):
    """Raised by an in-process agent to stop with an exit status."""

    def __init__(self, status: int) -> None:
        super().__init__(status)
        self.status = status


class _Pipe:
    """One way of a byte pipe; ``b""`` after ``close``."""

    def __init__(self) -> None:
        self._queue: asyncio.Queue[bytes] = asyncio.Queue()
        self.closed = False

    def put(self, data: bytes) -> None:
        if self.closed:
            raise ConnectionError("The pipe is closed")
        if data:
            self._queue.put_nowait(data)

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            self._queue.put_nowait(b"")

    async def get(self) -> bytes:
        data = await self._queue.get()
        if not data:
            self._queue.put_nowait(b"")  # every later read sees the end too
        return data


class AgentEnd(AgentConnection):
    """The agent's end: reads the client's bytes, writes its own, and stderr."""

    def __init__(
        self,
        inbound: _Pipe,
        outbound: _Pipe,
        cwd: str,
        terminal: TerminalSize | None = None,
    ) -> None:
        self._inbound, self._outbound, self._cwd = inbound, outbound, cwd
        self.stderr = bytearray()
        # The terminal's size (a process opened with one), and what runs at
        # each resize (the agent sets it).
        self.terminal = terminal
        self.on_resize: Callable[[], None] | None = None

    @property
    def cwd(self) -> str:
        return self._cwd

    async def read(self) -> bytes:
        return await self._inbound.get()

    async def write(self, data: bytes) -> None:
        self._outbound.put(data)

    def write_nowait(self, data: bytes) -> None:
        if not self._outbound.closed:
            self._outbound.put(data)

    def write_stderr(self, text: str) -> None:
        self.stderr.extend(text.encode())
        del self.stderr[:-STDERR_TAIL_BYTES]

    def stderr_tail(self) -> str:
        return self.stderr.decode("utf-8", errors="replace")

    @property
    def exit_status(self) -> int | None:
        return None

    async def wait(self) -> int:
        return 0

    async def close(self) -> None:
        self._outbound.close()

    def close_all(self) -> None:
        self._outbound.close()
        self._inbound.close()


class _InMemoryConnection(AgentConnection):
    def __init__(
        self, to_agent: _Pipe, from_agent: _Pipe, agent_end: AgentEnd, cwd: str
    ) -> None:
        self._to_agent, self._from_agent = to_agent, from_agent
        self._agent_end = agent_end
        self._cwd = cwd
        self._status: int | None = None
        self.task: asyncio.Task[None] | None = None

    def _finished(self, status: int) -> None:
        if self._status is None:
            self._status = status
        self._from_agent.close()
        self._to_agent.close()

    @property
    def cwd(self) -> str:
        return self._cwd

    async def read(self) -> bytes:
        return await self._from_agent.get()

    async def write(self, data: bytes) -> None:
        if self._status is not None:
            raise ConnectionError("The agent has stopped")
        self._to_agent.put(data)

    def stderr_tail(self) -> str:
        if self._agent_end.terminal is not None:
            return ""  # a terminal's output is never kept
        return self._agent_end.stderr_tail()

    async def resize(self, cols: int, rows: int) -> None:
        end = self._agent_end
        if end.terminal is None:
            raise NotImplementedError("This agent process has no terminal")
        size = TerminalSize(cols, rows)
        if size != end.terminal:
            end.terminal = size
            if end.on_resize is not None and self._status is None:
                end.on_resize()  # SIGWINCH: only when the size changes

    @property
    def exit_status(self) -> int | None:
        return self._status

    async def wait(self) -> int:
        if self.task is not None:
            await asyncio.wait({self.task})  # raises only when the waiter is cancelled
        return self._status if self._status is not None else 0

    async def close(self) -> None:
        self._to_agent.close()
        task = self.task
        if task is not None and not task.done():
            task.cancel()
            await asyncio.wait({task})
        self._finished(-15)


AgentFactory = Callable[[LaunchSpec, AgentEnd], Awaitable[None]]


def fake_agent(state_root: str) -> AgentFactory:
    async def run(spec: LaunchSpec, end: AgentEnd) -> None:
        from naas_abi_core.services.agent_session.testing.fake_acp_agent import (
            serve,
            serve_tui,
        )

        state = Path(state_root) / (spec.owner or "-") / (spec.session_id or "-")
        if end.terminal is not None:
            # A TUI has a terminal type, as on the other transports.
            env = {"TERM": "xterm-256color", **spec.env}
            await serve_tui(end, state_dir=str(state), args=spec.args, env=env)
            return
        await serve(end, state_dir=str(state), in_process=True, env=dict(spec.env))

    return run


class AgentTransportInMemoryAdapter(AgentTransport):
    def __init__(
        self,
        agent: AgentFactory | None = None,
        *,
        state_root: str | None = None,
        files_root: str | None = None,
    ) -> None:
        if agent is None:
            if state_root is None:
                raise ValueError("Give an agent, or a state_root for the fake agent")
            agent = fake_agent(state_root)
        self._agent = agent
        self._files_root = Path(files_root) if files_root is not None else None
        self._files_lock = threading.Lock()
        self.opened: list[LaunchSpec] = []
        self.connections: list[AgentConnection] = []
        self.terminals: list[TerminalSize | None] = []  # each open's size

    async def open(
        self, spec: LaunchSpec, *, terminal: TerminalSize | None = None
    ) -> AgentConnection:
        to_agent, from_agent = _Pipe(), _Pipe()
        cwd = spec.cwd or "/sandbox"
        end = AgentEnd(to_agent, from_agent, cwd, terminal)
        connection = _InMemoryConnection(to_agent, from_agent, end, cwd)

        async def run() -> None:
            try:
                await self._agent(spec, end)
            except AgentExit as stop:
                connection._finished(stop.status)
            except asyncio.CancelledError:
                connection._finished(-15)
                raise
            except Exception as exc:  # noqa: BLE001 - a crash is an exit status
                end.write_stderr(f"{type(exc).__name__}: {exc}\n")
                connection._finished(1)
            else:
                connection._finished(0)

        connection.task = asyncio.ensure_future(run())
        self.opened.append(spec)
        self.terminals.append(terminal)
        self.connections.append(connection)
        return connection

    # -- a person's files -------------------------------------------------------------

    def _folder(self, target: FileTarget) -> Path:
        with self._files_lock:
            if self._files_root is None:
                self._files_root = Path(tempfile.mkdtemp(prefix="agent-session-files-"))
        parts = (target.owner or "-", target.session_id or "-")
        for part in parts:
            if not _SAFE_SEGMENT.fullmatch(part) or part in (".", ".."):
                raise ValueError(f"Invalid id for a folder name: {part!r}")
        return self._files_root.resolve().joinpath(*parts)

    def paste_folder(self, target: FileTarget) -> str | None:
        return str(self._folder(target) / PASTES_FOLDER)

    async def put_file(
        self, target: FileTarget, *, name: str, chunks: AsyncIterator[bytes]
    ) -> str:
        return str(await put_local_file(self._folder(target), name, chunks))

    async def remove_files(self, target: FileTarget) -> None:
        await asyncio.to_thread(remove_local_files, self._folder(target))

    def session_folder(self, target: FileTarget) -> Path:
        """The session's folder on this host: where ``get_file`` reads."""
        return self._folder(target)

    def get_file(
        self, target: FileTarget, path: str, *, max_bytes: int
    ) -> AbstractAsyncContextManager[SandboxFile]:
        return read_local_file(self._folder(target), path, max_bytes=max_bytes)

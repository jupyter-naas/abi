"""Direct mode: an agent process that runs as the user, with no sandbox.

Only on a node started with ``--allow-direct``, and only for an ``open`` that
asks for it (the engine asks only when the organisation allows it too). The
process runs with the user's environment (``HOME``, logins, ``PATH``), the
call's variables on top and the values of the machine-local credentials it
names, in its own session and process group, in the session's working folder
``<state>/sessions/<session>/`` (made 0700; ``cwd`` is relative to it).
``kill`` sends TERM to the group, then KILL after a grace time; the end of the
process does the same to what it left in its group.
"""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import os
import pty
import shutil
import signal
import struct
import termios
from collections.abc import Mapping, Sequence
from pathlib import Path

from naas_abi_sdk.node.state import private_dir
from naas_abi_sdk.openshell.client import ProcessOutput, label_value

# The file in a session's folder that names its session.
SESSION_FILE = ".abi-session"
KILL_GRACE_SECONDS = 5.0


class ProcessClosedError(Exception):
    """The process's stdin or terminal is closed."""


def relative_folder(cwd: str) -> Path:
    """``cwd`` as a path inside a session's folder: relative, with no ``..``."""
    path = Path(cwd or ".")
    if path.is_absolute() or ".." in path.parts or "\0" in cwd:
        raise ValueError("cwd is relative to the session's folder, with no '..'")
    return path


class DirectProcess:
    """A local process as a byte stream: the same calls as a sandbox's
    (``write``, ``close_stdin``, ``resize``, ``read``, ``kill``, ``exit_code``)."""

    def __init__(self) -> None:
        self._process: asyncio.subprocess.Process | None = None
        self._master: int | None = None
        self._output: asyncio.Queue[ProcessOutput | None] = asyncio.Queue()
        self._read_all = False
        self._stdin_closed = False
        self._exit_code: int | None = None
        self._done = asyncio.Event()
        self._tasks: list[asyncio.Task] = []

    @classmethod
    async def start(
        cls,
        argv: Sequence[str],
        *,
        env: Mapping[str, str],
        cwd: Path,
        tty: bool = False,
        cols: int = 0,
        rows: int = 0,
    ) -> DirectProcess:
        self = cls()
        if tty:
            master, slave = pty.openpty()
            if cols and rows:
                fcntl.ioctl(
                    slave, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0)
                )
            try:
                self._process = await asyncio.create_subprocess_exec(
                    *argv,
                    env=dict(env),
                    cwd=str(cwd),
                    stdin=slave,
                    stdout=slave,
                    stderr=slave,
                    start_new_session=True,
                )
            finally:
                os.close(slave)
            self._master = master
            os.set_blocking(master, False)
            self._tasks.append(asyncio.create_task(self._pump_tty()))
        else:
            self._process = await asyncio.create_subprocess_exec(
                *argv,
                env=dict(env),
                cwd=str(cwd),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
            )
            self._tasks.append(asyncio.create_task(self._pump_pipes()))
        return self

    @property
    def pid(self) -> int:
        assert self._process is not None
        return self._process.pid

    @property
    def exit_code(self) -> int | None:
        return self._exit_code

    @property
    def done(self) -> bool:
        return self._done.is_set()

    async def _pump_pipes(self) -> None:
        assert self._process is not None
        process = self._process

        async def pump(stream: asyncio.StreamReader | None, kind: str) -> None:
            if stream is None:
                return
            while data := await stream.read(65536):
                await self._output.put(ProcessOutput(kind, data=data))  # type: ignore[arg-type]

        pumps = asyncio.gather(
            pump(process.stdout, "stdout"), pump(process.stderr, "stderr")
        )
        code = await process.wait()
        # A child left in the group may hold stdout open: it goes now.
        self._signal_group(signal.SIGKILL)
        try:
            await asyncio.wait_for(pumps, 2.0)
        except asyncio.TimeoutError:
            pumps.cancel()
        await self._finish(code)

    async def _pump_tty(self) -> None:
        assert self._process is not None and self._master is not None
        loop = asyncio.get_running_loop()
        master = self._master
        readable = asyncio.Event()
        loop.add_reader(master, readable.set)
        waiter = asyncio.ensure_future(self._process.wait())
        try:
            while True:
                try:
                    data = os.read(master, 65536)
                except BlockingIOError:
                    data = None
                except OSError:
                    data = b""  # EIO: every slave end is closed
                if data:
                    await self._output.put(ProcessOutput("stdout", data=data))
                    continue
                if data == b"":
                    break
                readable.clear()
                ready = asyncio.ensure_future(readable.wait())
                done, _ = await asyncio.wait(
                    {ready, waiter}, return_when=asyncio.FIRST_COMPLETED
                )
                if ready not in done:
                    ready.cancel()
                    # Exited: take what is left, then stop.
                    with contextlib.suppress(OSError):
                        while chunk := os.read(master, 65536):
                            await self._output.put(ProcessOutput("stdout", data=chunk))
                    break
        finally:
            loop.remove_reader(master)
        await self._finish(await waiter)

    async def _finish(self, code: int) -> None:
        # What the process left in its group goes with it.
        self._signal_group(signal.SIGKILL)
        self._exit_code = 128 - code if code < 0 else code  # a signal: 128 + n
        await self._output.put(ProcessOutput("exit", exit_code=self._exit_code))
        await self._output.put(None)
        if self._master is not None:
            with contextlib.suppress(OSError):
                os.close(self._master)
            self._master = None
        self._done.set()

    def _signal_group(self, sig: int) -> None:
        if self._process is None:
            return
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(self._process.pid, sig)

    async def write(self, data: bytes) -> None:
        if self._done.is_set() or self._stdin_closed:
            raise ProcessClosedError("The process's stdin is closed")
        if self._master is not None:
            view = memoryview(bytes(data))
            while view:
                try:
                    written = os.write(self._master, view)
                except BlockingIOError:
                    await asyncio.sleep(0.01)
                    continue
                view = view[written:]
            return
        assert self._process is not None and self._process.stdin is not None
        try:
            self._process.stdin.write(bytes(data))
            await self._process.stdin.drain()
        except (BrokenPipeError, ConnectionResetError):
            raise ProcessClosedError("The process's stdin is closed") from None

    async def close_stdin(self) -> None:
        if self._stdin_closed:
            return
        self._stdin_closed = True
        if self._master is not None:
            with contextlib.suppress(OSError):
                os.write(self._master, b"\x04")  # EOF at the start of a line
            return
        if self._process is not None and self._process.stdin is not None:
            with contextlib.suppress(Exception):
                self._process.stdin.close()

    async def resize(self, cols: int, rows: int) -> None:
        if self._done.is_set() or self._master is None:
            raise ProcessClosedError("The process has no terminal")
        fcntl.ioctl(
            self._master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0)
        )
        self._signal_group(signal.SIGWINCH)

    async def read(self) -> ProcessOutput | None:
        if self._read_all:
            return None
        item = await self._output.get()
        if item is None:
            self._read_all = True
        return item

    async def kill(self) -> None:
        """TERM to the process group, KILL after the grace time. Safe twice."""
        if self._done.is_set():
            return
        self._signal_group(signal.SIGTERM)
        try:
            await asyncio.wait_for(self._done.wait(), KILL_GRACE_SECONDS)
        except asyncio.TimeoutError:
            self._signal_group(signal.SIGKILL)
            await self._done.wait()


class DirectSessions:
    """The working folders of direct sessions, under ``sessions_dir``."""

    def __init__(self, sessions_dir: Path) -> None:
        self.sessions_dir = sessions_dir

    def folder(self, session_id: str) -> Path:
        return self.sessions_dir / label_value(session_id)

    async def open(
        self,
        session_id: str,
        argv: Sequence[str],
        *,
        env: Mapping[str, str],
        cwd: str,
        tty: bool,
        cols: int,
        rows: int,
    ) -> tuple[DirectProcess, str]:
        """Start ``argv`` in the session's folder; returns it and its folder."""
        base = private_dir(self.sessions_dir)
        folder = self.folder(session_id)
        # NodeServer takes one open of a session at a time; exist_ok is a
        # second guard against two first opens.
        folder.mkdir(mode=0o700, exist_ok=True)
        marker = folder / SESSION_FILE
        if not marker.exists():
            marker.write_text(session_id)
        workdir = folder / relative_folder(cwd)
        workdir.mkdir(parents=True, exist_ok=True)
        assert workdir.resolve().is_relative_to(base.resolve())
        environment = dict(os.environ)
        environment.update(env)
        process = await DirectProcess.start(
            argv, env=environment, cwd=workdir, tty=tty, cols=cols, rows=rows
        )
        return process, str(workdir)

    def close_session(self, session_id: str) -> bool:
        folder = self.folder(session_id)
        if not folder.exists():
            return False
        shutil.rmtree(folder)
        return True

    def sessions(self) -> list[str]:
        if not self.sessions_dir.is_dir():
            return []
        found = []
        for folder in sorted(self.sessions_dir.iterdir()):
            marker = folder / SESSION_FILE
            if marker.is_file():
                found.append(marker.read_text().strip())
        return found

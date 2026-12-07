"""Agents as local processes on the engine host: single-user development and
tests only.

The agent runs as the engine's own OS user, with no sandbox. So the adapter
refuses to start without ``single_user_development: true``. Each agent gets:

- the allow-listed environment (``utils/process_environment``) plus the launch
  spec's values, never the engine's own environment or provider keys;
- a working folder ``<root>/<owner>/<session>`` and a home
  ``<root>/<owner>/<session>/.home``, the same for each start of one session
  (``session/load`` finds what the agent stored there);
- its own process group. ``close`` stops the group and every process that
  descends from the agent, also one that left the group
  (a tool child can outlive its agent).

A person's files go to ``<root>/<owner>/<session>/.pastes/<file id>/<name>``
(``local_paste_files``: no symlink below the session's folder is followed).
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import signal
from collections import deque
from collections.abc import AsyncIterator
from pathlib import Path

from naas_abi_core.services.agent_session.adapters.secondary.local_paste_files import (
    put_local_file,
    remove_local_files,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    AgentConnection,
    AgentTransport,
    FileTarget,
    LaunchSpec,
)
from naas_abi_core.services.agent_session.paste_files import PASTES_FOLDER
from naas_abi_core.utils.process_environment import allowed_environment

SINGLE_USER_ONLY = (
    "The local_process agent transport runs agents on the engine host, as the "
    "engine's own OS user, with no sandbox: it is for single-user development "
    "only. Set single_user_development: true to use it."
)
STDERR_TAIL_BYTES = 4096
READ_CHUNK = 64 * 1024
_SAFE_SEGMENT = re.compile(r"^[A-Za-z0-9._@:-]{1,128}$")


def _segment(value: str, what: str) -> str:
    if not _SAFE_SEGMENT.match(value) or value in (".", ".."):
        raise ValueError(f"Invalid {what} for a folder name: {value!r}")
    return value


def _descendants(root_pid: int) -> list[int]:
    """The processes that descend from ``root_pid`` (Linux ``/proc``; empty
    elsewhere), deepest last."""
    children: dict[int, list[int]] = {}
    proc = Path("/proc")
    if not proc.is_dir():
        return []
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text()
        except OSError:
            continue
        # pid (comm) state ppid ...: comm can hold spaces and parentheses.
        fields = stat[stat.rfind(")") + 2 :].split()
        if len(fields) > 1:
            children.setdefault(int(fields[1]), []).append(int(entry.name))
    found: list[int] = []
    frontier = [root_pid]
    while frontier:
        pid = frontier.pop()
        for child in children.get(pid, []):
            found.append(child)
            frontier.append(child)
    return found


class _LocalProcess(AgentConnection):
    def __init__(self, process: asyncio.subprocess.Process, cwd: str) -> None:
        self._process = process
        self._cwd = cwd
        self._stderr: deque[bytes] = deque()
        self._stderr_size = 0
        self._stderr_task = asyncio.ensure_future(self._drain_stderr())
        self._closed = False

    @property
    def cwd(self) -> str:
        return self._cwd

    @property
    def pid(self) -> int:
        return self._process.pid

    async def _drain_stderr(self) -> None:
        stream = self._process.stderr
        assert stream is not None
        while chunk := await stream.read(4096):
            self._stderr.append(chunk)
            self._stderr_size += len(chunk)
            while self._stderr_size > STDERR_TAIL_BYTES and len(self._stderr) > 1:
                self._stderr_size -= len(self._stderr.popleft())

    async def read(self) -> bytes:
        stream = self._process.stdout
        assert stream is not None
        try:
            return await stream.read(READ_CHUNK)
        except (ConnectionError, OSError):
            return b""

    async def write(self, data: bytes) -> None:
        stdin = self._process.stdin
        if stdin is None or stdin.is_closing() or self._process.returncode is not None:
            raise ConnectionError("The agent process has stopped")
        try:
            stdin.write(data)
            await stdin.drain()
        except (BrokenPipeError, ConnectionResetError) as exc:
            raise ConnectionError("The agent process has stopped") from exc

    def stderr_tail(self) -> str:
        return b"".join(self._stderr)[-STDERR_TAIL_BYTES:].decode(
            "utf-8", errors="replace"
        )

    @property
    def exit_status(self) -> int | None:
        return self._process.returncode

    async def wait(self) -> int:
        status = await self._process.wait()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(self._stderr_task, timeout=1)
        return status

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        process = self._process
        stdin = process.stdin
        if stdin is not None and not stdin.is_closing():
            stdin.close()
        # Every descendant, read before the agent stops (its children then
        # move to another parent).
        tree = _descendants(process.pid) if process.returncode is None else []
        for sig, grace in ((signal.SIGTERM, 2.0), (signal.SIGKILL, 2.0)):
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(process.pid, sig)
            for pid in tree:
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.kill(pid, sig)
            try:
                await asyncio.wait_for(process.wait(), timeout=grace)
            except TimeoutError:
                continue
            if sig is signal.SIGTERM and not any(_alive(pid) for pid in tree):
                break
        with contextlib.suppress(Exception):
            await asyncio.wait_for(self._stderr_task, timeout=1)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # A zombie is stopped: it waits for its parent to read its status.
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return True
    return stat[stat.rfind(")") + 2 :].split()[:1] != ["Z"]


class AgentTransportLocalProcessAdapter(AgentTransport):
    def __init__(self, *, root: str, single_user_development: bool = False) -> None:
        if not single_user_development:
            raise ValueError(SINGLE_USER_ONLY)
        self._root = Path(root).expanduser().resolve()
        self._root.mkdir(parents=True, exist_ok=True)

    def folder(self, owner: str, session_id: str) -> Path:
        """The session's working folder: ``<root>/<owner>/<session>``."""
        return (
            self._root / _segment(owner, "owner") / _segment(session_id, "session id")
        )

    async def open(self, spec: LaunchSpec) -> AgentConnection:
        folder = self.folder(spec.owner, spec.session_id)
        home = folder / ".home"
        home.mkdir(parents=True, exist_ok=True)
        cwd = folder
        if spec.cwd:
            cwd = (folder / spec.cwd).resolve()
            if folder != cwd and folder not in cwd.parents:
                raise ValueError("The launch spec's cwd leaves the session's folder")
            cwd.mkdir(parents=True, exist_ok=True)
        # The launch's values, then the profile's secrets from the local
        # credential adapter (development only: the real values).
        env = allowed_environment(home=str(home), extra={**spec.env, **spec.secret_env})
        env.setdefault("TMPDIR", str(home / "tmp"))
        Path(env["TMPDIR"]).mkdir(parents=True, exist_ok=True)
        process = await asyncio.create_subprocess_exec(
            spec.command,
            *spec.args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(cwd),
            env=env,
            start_new_session=True,  # its own process group, stopped as one
            limit=READ_CHUNK,
        )
        return _LocalProcess(process, str(cwd))

    # -- a person's files -------------------------------------------------------------

    def paste_folder(self, target: FileTarget) -> str | None:
        return str(self.folder(target.owner, target.session_id) / PASTES_FOLDER)

    async def put_file(
        self, target: FileTarget, *, name: str, chunks: AsyncIterator[bytes]
    ) -> str:
        folder = self.folder(target.owner, target.session_id)
        return str(await put_local_file(folder, name, chunks))

    async def remove_files(self, target: FileTarget) -> None:
        folder = self.folder(target.owner, target.session_id)
        await asyncio.to_thread(remove_local_files, folder)

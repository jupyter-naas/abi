"""A session's pasted files on this host's disk: the local-process transport
(development) and the in-memory one (tests).

The session's folder ``<root>/<owner>/<session>`` belongs to the agent, which
runs as the engine's own OS user. So below it nothing is trusted: each folder
is opened from its parent (``dir_fd``) with ``O_NOFOLLOW``, and a symlink that
the agent planted at ``.pastes``, at a file's folder or at the file's name is
never followed. Folders are ``0700``, files ``0600``. A file is written to a
hidden ``.part-<random>`` file in its own new folder, then renamed: a stream
that stops before its end leaves nothing.
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import os
import secrets
import shutil
from collections.abc import AsyncIterator
from pathlib import Path

from naas_abi_core.services.agent_session.AgentSessionPorts import FileWriteError
from naas_abi_core.services.agent_session.paste_files import (
    PASTES_FOLDER,
    new_file_id,
)

_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_FILE_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC


def _refused(exc: OSError) -> FileWriteError:
    """The error of a write, with no path and no data: its errno name only."""
    reason = errno.errorcode.get(exc.errno or 0, type(exc).__name__)
    return FileWriteError(
        f"The file was not written in the session's folder ({reason})"
    )


def _subfolder(parent: int, name: str, *, new: bool = False) -> int:
    """Open the folder ``name`` of ``parent`` (made ``0700`` when missing; with
    ``new``, it must not exist). A symlink there is refused (``ELOOP`` or
    ``ENOTDIR``), never followed."""
    try:
        os.mkdir(name, 0o700, dir_fd=parent)
    except FileExistsError:
        if new:
            raise
    return os.open(name, _DIR_FLAGS, dir_fd=parent)


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view) :]


async def put_local_file(
    session_folder: Path, name: str, chunks: AsyncIterator[bytes]
) -> Path:
    """Write ``chunks`` to ``<session_folder>/.pastes/<file id>/<name>``; its
    path. ``name`` is a clean name (no ``/``)."""
    if "/" in name or name in ("", ".", ".."):
        raise FileWriteError("The name of a file is one clean name")
    file_id = new_file_id()
    part = f".part-{secrets.token_hex(6)}"
    fds: list[int] = []
    try:
        session_folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        fds.append(os.open(session_folder, _DIR_FLAGS))
        fds.append(_subfolder(fds[-1], PASTES_FOLDER))
        fds.append(_subfolder(fds[-1], file_id, new=True))
        folder = fds[-1]
        fd = os.open(part, _FILE_FLAGS, 0o600, dir_fd=folder)
    except OSError as exc:
        for opened in reversed(fds):
            os.close(opened)
        raise _refused(exc) from None
    try:
        try:
            async for chunk in chunks:
                if chunk:
                    await asyncio.to_thread(_write_all, fd, chunk)
        finally:
            os.close(fd)
        os.rename(part, name, src_dir_fd=folder, dst_dir_fd=folder)
    except BaseException as exc:
        # Nothing stays of a file that did not end: its part, its folder.
        with contextlib.suppress(OSError):
            os.unlink(part, dir_fd=folder)
        with contextlib.suppress(OSError):
            os.rmdir(file_id, dir_fd=fds[-2])
        if isinstance(exc, OSError):
            raise _refused(exc) from None
        raise
    finally:
        for opened in reversed(fds):
            os.close(opened)
    return session_folder / PASTES_FOLDER / file_id / name


def remove_local_files(session_folder: Path) -> None:
    """Remove ``<session_folder>/.pastes``. A symlink there is removed itself,
    never what it points at. Can be done again."""
    pastes = session_folder / PASTES_FOLDER
    if pastes.is_symlink():
        pastes.unlink()
    elif pastes.exists():
        # rmtree does not follow a symlink below it (``avoids_symlink_attacks``
        # on Linux): it removes the link.
        shutil.rmtree(pastes)

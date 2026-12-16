"""Files that ABI reads from a session's sandbox, at a path its agent gives
(``AgentSessionService.read_file``; see ``AGENTS.md``, "Files that ABI reads").

The agent names a file as it sees it: an absolute path. This module checks the
path's form (no I/O): each transport then checks where the path goes, with
the symlinks resolved. The bytes come from the transport
(``AgentTransport.get_file``) and go to a temporary file of the engine
(``spool``), held in memory up to ``SPOOL_MEMORY_BYTES``, with their sha256:
the caller reads them at its own pace, and no sandbox process waits for it.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import tempfile
from collections.abc import Callable, Iterator
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import IO, Self

from naas_abi_core.services.agent_session.AgentSessionPorts import (
    AgentSessionError,
    FileReadError,
    InvalidContentError,
    SandboxFile,
)
from naas_abi_core.services.agent_session.paste_files import FILE_CHUNK_BYTES

# The longest path an agent may give (Linux's PATH_MAX).
MAX_PATH_BYTES = 4096
# A read file stays in memory up to this size, then goes to a temporary file.
SPOOL_MEMORY_BYTES = 1024 * 1024

NOT_A_PATH = "A file's path is an absolute path in the sandbox, with no '..'"
OUTSIDE = "A file is read only under {roots}"
NO_FILE = "There is no file at that path in the sandbox"
NOT_REGULAR = "That path is not a regular file"
CHANGED = "The file changed while it was read"


def checked_read_path(path: object) -> str:
    """The path as given, when its form is one of a file to read: absolute,
    no ``..`` part, no NUL, not a folder's form (``/`` at the end), at most
    ``MAX_PATH_BYTES``. Else ``InvalidContentError``, without the path."""
    if not isinstance(path, str) or not path.startswith("/") or path.endswith("/"):
        raise InvalidContentError(NOT_A_PATH)
    if "\x00" in path or len(path.encode("utf-8", "surrogatepass")) > MAX_PATH_BYTES:
        raise InvalidContentError(NOT_A_PATH)
    if ".." in path.split("/"):
        raise InvalidContentError(NOT_A_PATH)
    return path


def under(path: str, roots: tuple[str, ...]) -> bool:
    """Whether ``path`` is strictly below one of ``roots`` (by its text)."""
    return any(path.startswith(root.rstrip("/") + "/") for root in roots)


def file_name(path: str) -> str:
    """The last part of a checked path: the name of the file."""
    return path.rsplit("/", 1)[-1]


@dataclass
class SessionFile:
    """A file that ABI read from a session's sandbox: its name (the last part
    of the path the agent gave), its size, its sha256 and its bytes, on the
    engine. Close it (or use it in a ``with``) when it is read."""

    name: str
    size: int
    sha256: str
    data: IO[bytes]

    def chunks(self, piece: int = FILE_CHUNK_BYTES) -> Iterator[bytes]:
        """Its bytes from the start, in pieces of at most ``piece`` bytes."""
        self.data.seek(0)
        while chunk := self.data.read(piece):
            yield chunk

    def read(self) -> bytes:
        """All its bytes (a small file)."""
        self.data.seek(0)
        return self.data.read()

    def close(self) -> None:
        self.data.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


async def spool(
    open_file: Callable[[], AbstractAsyncContextManager[SandboxFile]],
) -> SessionFile:
    """Read the file that ``open_file()`` opens (``AgentTransport.get_file``)
    to its end, into a temporary file of the engine. A file that gives more or less
    than its size is ``FileReadError``; any other failure that is not an
    ``AgentSessionError`` is ``FileReadError`` by its type only."""
    data = tempfile.SpooledTemporaryFile(max_size=SPOOL_MEMORY_BYTES)
    digest = hashlib.sha256()
    try:
        async with open_file() as file:
            got = 0
            async for chunk in file.chunks:
                got += len(chunk)
                if got > file.size:
                    raise FileReadError(CHANGED)
                digest.update(chunk)
                await asyncio.to_thread(data.write, chunk)
            if got != file.size:
                raise FileReadError(CHANGED)
            name = file.name
    except AgentSessionError:
        data.close()
        raise
    except Exception as exc:  # noqa: BLE001 - its type only: no backend text
        data.close()
        raise FileReadError(
            f"The sandbox did not give the file ({type(exc).__name__})"
        ) from None
    except BaseException:
        with contextlib.suppress(Exception):
            data.close()
        raise
    data.seek(0)
    return SessionFile(name=name, size=got, sha256=digest.hexdigest(), data=data)

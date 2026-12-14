"""The prepared archives in object storage: ``naas_abi/.exports/<user_id>/<job_id>.zip``.

A system path (``.exports``): in no view but System Files, hidden there unless
system files are shown, read-only over HTTP, never archived again. Its owner
reaches their zip through ``/api/files/archives/{id}/download`` alone.

The zip is written by Nexus's ``api`` service account (nobody else may write
there), streamed from the archive's chunks with ``put_object_stream``: the
storage pulls the bytes as it writes them, so the zip is never held whole. The
chunks themselves are read in the context the write was called in (the person
the archive is for): the folder is read with their rights, the zip written with
Nexus's.
"""

from __future__ import annotations

import contextvars
import io
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from typing import BinaryIO

from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.port import ArchiveExportsPort
from naas_abi.apps.nexus.apps.api.app.services.files.drives.utils.drive_roots import (
    EXPORTS_ROOT,
)
from naas_abi.apps.nexus.apps.api.app.services.files.files__schema import InvalidPathError
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.object_storage.ObjectStoragePort import Exceptions
from naas_abi_core.services.object_storage.ObjectStorageService import ObjectStorageService


def _segment(value: str, what: str) -> str:
    if not value or "/" in value or value.startswith(".") or value != value.strip():
        raise InvalidPathError(f"Invalid {what} for an archive")
    return value


class ChunksReader(io.RawIOBase):
    """A readable file over an iterator of byte chunks, holding at most the rest
    of one chunk. Each chunk is produced in ``context`` (``contextvars``), not in
    the reader's caller's."""

    def __init__(self, chunks: Iterator[bytes], context: contextvars.Context | None = None):
        super().__init__()
        self._chunks = chunks
        self._context = context
        self._rest = b""
        self._done = False
        self.written = 0
        self.largest_held = 0

    def readable(self) -> bool:
        return True

    def _next(self) -> bytes | None:
        if self._context is not None:
            return self._context.run(next, self._chunks, None)
        return next(self._chunks, None)

    def readinto(self, buffer) -> int:  # type: ignore[override]
        while not self._rest and not self._done:
            chunk = self._next()
            if chunk is None:
                self._done = True
            else:
                self._rest = bytes(chunk)
                self.largest_held = max(self.largest_held, len(self._rest))
        if not self._rest:
            return 0
        size = min(len(buffer), len(self._rest))
        buffer[:size] = self._rest[:size]
        self._rest = self._rest[size:]
        self.written += size
        return size

    def close(self) -> None:
        close = getattr(self._chunks, "close", None)
        if close is not None and not self.closed:
            if self._context is not None:
                self._context.run(close)
            else:
                close()
        super().close()


class ObjectStorageArchiveExports(ArchiveExportsPort):
    def __init__(self, storage: ObjectStorageService, root: str = EXPORTS_ROOT) -> None:
        self.storage = storage
        self.root = root.strip("/")

    def key_for(self, user_id: str, job_id: str) -> str:
        return f"{self.root}/{_segment(user_id, 'user')}/{_segment(job_id, 'job')}.zip"

    def _split(self, key: str) -> tuple[str, str]:
        if not key.startswith(f"{self.root}/"):
            raise InvalidPathError("Not an archive of the exports")
        prefix, name = key.rsplit("/", 1)
        return prefix, name

    def write(self, key: str, chunks: Iterator[bytes]) -> int:
        prefix, name = self._split(key)
        # The folder is read as whoever asked for the archive; the zip is Nexus's.
        reader = ChunksReader(chunks, contextvars.copy_context())
        try:
            with as_service_account("api"):
                self.storage.put_object_stream(prefix, name, io.BufferedReader(reader))
        finally:
            reader.close()
        return reader.written

    @contextmanager
    def open(self, key: str) -> Iterator[BinaryIO]:
        prefix, name = self._split(key)
        with ExitStack() as stack:
            # Opened (and authorized) as ``api``; read outside it: a response reads
            # its chunks each in a context of its own, where none is set.
            with as_service_account("api"):
                stream = stack.enter_context(self.storage.get_object_stream(prefix, name))
            yield stream

    def size(self, key: str) -> int:
        prefix, name = self._split(key)
        with as_service_account("api"):
            return self.storage.get_object_metadata(prefix, name).file_size_bytes

    def delete(self, key: str) -> None:
        prefix, name = self._split(key)
        with as_service_account("api"):
            try:
                self.storage.delete_object(prefix, name)
            except Exceptions.ObjectNotFound:
                pass

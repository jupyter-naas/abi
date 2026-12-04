"""What the folder archive route holds while a zip streams, and for how long.

An archive is built while the client downloads it: the response streams for as
long as the zip takes. ``ArchiveSlots`` bounds how many are in flight, per
person (``files.archive.max_per_user``, 1) and for the whole API process
(``files.archive.max_concurrent``, 4), so downloads never take the worker
threads other requests need. Past either bound the request gets 429 at once
(``archive_busy``, with ``Retry-After``): nothing waits holding a thread.

``ArchiveResponse`` holds the slot for the life of the stream, not of the
request handler: it is given back when the zip ends, fails, or the client goes
away.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator

import anyio
from fastapi.responses import JSONResponse, StreamingResponse
from naas_abi.apps.nexus.apps.api.app.core import config as nexus_config
from naas_abi.apps.nexus.apps.api.app.core.content_disposition import content_disposition
from naas_abi_core import logger
from starlette.types import Receive, Scope, Send

ARCHIVE_BUSY = "archive_busy"
RETRY_AFTER_SECONDS = 10


class ArchiveSlot:
    """One archive in flight. ``release`` gives it back, once."""

    def __init__(self, slots: ArchiveSlots, user_id: str) -> None:
        self._slots = slots
        self._user_id = user_id
        self._released = False

    def release(self) -> None:
        self._slots._release(self)


class ArchiveSlots:
    def __init__(self, *, max_concurrent: int, max_per_user: int) -> None:
        if max_concurrent < 1 or max_per_user < 1:
            raise ValueError("max_concurrent and max_per_user are positive")
        self.max_concurrent = max_concurrent
        self.max_per_user = max_per_user
        self._lock = threading.Lock()
        self._per_user: dict[str, int] = {}
        self.in_flight = 0

    def claim(self, user_id: str) -> ArchiveSlot | None:
        """A slot for ``user_id``, or None when they, or the process, are at the cap."""
        with self._lock:
            if self.in_flight >= self.max_concurrent:
                return None
            if self._per_user.get(user_id, 0) >= self.max_per_user:
                return None
            self.in_flight += 1
            self._per_user[user_id] = self._per_user.get(user_id, 0) + 1
            return ArchiveSlot(self, user_id)

    def held_by(self, user_id: str) -> int:
        with self._lock:
            return self._per_user.get(user_id, 0)

    def _release(self, slot: ArchiveSlot) -> None:
        with self._lock:
            if slot._released:
                return
            slot._released = True
            self.in_flight -= 1
            left = self._per_user.get(slot._user_id, 0) - 1
            if left > 0:
                self._per_user[slot._user_id] = left
            else:
                self._per_user.pop(slot._user_id, None)


_SLOTS: ArchiveSlots | None = None
_SLOTS_LOCK = threading.Lock()


def archive_slots() -> ArchiveSlots:
    """The process's slots, sized from ``files.archive`` on first use."""
    global _SLOTS
    with _SLOTS_LOCK:
        if _SLOTS is None:
            archive = nexus_config.settings.files.archive
            _SLOTS = ArchiveSlots(
                max_concurrent=archive.max_concurrent, max_per_user=archive.max_per_user
            )
        return _SLOTS


def archive_busy(slots: ArchiveSlots, user_id: str) -> JSONResponse:
    """429 for an archive refused a slot: why (``scope``: ``user``, theirs is
    still building; ``server``, the process is at its cap) and when to try again."""
    if slots.held_by(user_id) >= slots.max_per_user:
        scope = "user"
        detail = (
            "A folder download of yours is already being prepared. "
            "Wait for it to finish, then try again."
        )
    else:
        scope = "server"
        detail = "Too many folder downloads are being prepared right now. Try again shortly."
    return JSONResponse(
        status_code=429,
        content={"detail": detail, "code": ARCHIVE_BUSY, "scope": scope},
        headers={"Retry-After": str(RETRY_AFTER_SECONDS)},
    )


class ArchiveResponse(StreamingResponse):
    """A zip streamed from a synchronous iterator (Starlette reads it in a
    worker thread, a chunk at a time), with its slot held until the stream
    ends, fails or the client disconnects. ``content_length``: a zip already
    built (a prepared archive, S2), whose size is known."""

    def __init__(
        self,
        chunks: Iterator[bytes],
        *,
        filename: str,
        on_close: Callable[[], None],
        content_length: int | None = None,
    ) -> None:
        headers = {"Content-Disposition": content_disposition("attachment", filename)}
        if content_length is not None:
            headers["Content-Length"] = str(content_length)
        super().__init__(chunks, media_type="application/zip", headers=headers)
        self._chunks = chunks
        self._on_close = on_close

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            try:
                # Closing the generator closes an open object stream: storage
                # I/O, so in a worker thread, even when the request was cancelled.
                with anyio.CancelScope(shield=True):
                    await anyio.to_thread.run_sync(self._close_chunks)
            finally:
                self._on_close()

    def _close_chunks(self) -> None:
        close = getattr(self._chunks, "close", None)
        if close is None:
            return
        try:
            close()
        except ValueError:
            pass  # still running in a worker thread: closed when collected
        except Exception as exc:  # noqa: BLE001 - the stream is over either way
            logger.warning(f"Folder archive: closing the stream failed: {exc!r}")

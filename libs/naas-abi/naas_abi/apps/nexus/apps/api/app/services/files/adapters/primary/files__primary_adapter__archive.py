"""What the folder archive route holds while a zip streams, and for how long.

An archive is built while the client downloads it: the response streams for as
long as the zip takes. ``ArchiveSlots`` bounds how many are in flight, per
person (``files.archive.max_per_user``, 1) and for the whole deployment
(``files.archive.max_concurrent``, 4), so downloads never take the worker
threads other requests need. Past either bound the request gets 429 at once
(``archive_busy``, with ``Retry-After``): nothing waits holding a thread.

The slots are leases of the coordination's ``SlotsPort`` (#1795): on the engine's
key-value store, every API process counts against the same bounds; a lease lapses
after ``LEASE_SECONDS`` unless the stream renews it, so a process that dies gives
its slots back. In one process (no shared store) they are held in memory.

``ArchiveResponse`` holds the slot for the life of the stream, not of the
request handler: it is given back when the zip ends, fails, or the client goes
away.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator

import anyio
from fastapi.responses import JSONResponse, StreamingResponse
from naas_abi.apps.nexus.apps.api.app.core import config as nexus_config
from naas_abi.apps.nexus.apps.api.app.core.content_disposition import content_disposition
from naas_abi.apps.nexus.apps.api.app.services.coordination import runtime as coordination
from naas_abi.apps.nexus.apps.api.app.services.coordination.adapters.secondary.memory_slots import (  # noqa: E501
    MemorySlots,
)
from naas_abi.apps.nexus.apps.api.app.services.coordination.port import Lease, SlotsPort
from naas_abi_core import logger
from starlette.types import Receive, Scope, Send

ARCHIVE_BUSY = "archive_busy"
RETRY_AFTER_SECONDS = 10
# A slot is a lease of this long, renewed while its zip streams (at most every
# ``RENEW_SECONDS``): a process that dies frees its slots within it.
LEASE_SECONDS = 300
RENEW_SECONDS = 60
SERVER_POOL = "files.archive/server"
USER_POOL = "files.archive/user/"


class ArchiveSlot:
    """One archive in flight: its person's lease and the deployment's. ``release``
    gives them back, once; ``kept`` renews them while a stream is read."""

    def __init__(self, slots: ArchiveSlots, user_id: str, leases: tuple[Lease, Lease]) -> None:
        self._slots = slots
        self._user_id = user_id
        self._leases = leases
        self._released = False
        self._renewed_at = time.monotonic()

    def release(self) -> None:
        self._slots._release(self)

    def renew(self) -> None:
        """Keep the leases (a long stream), at most every ``RENEW_SECONDS``."""
        now = time.monotonic()
        if self._released or now - self._renewed_at < RENEW_SECONDS:
            return
        self._renewed_at = now
        for lease in self._leases:
            try:
                if not self._slots.store.renew(lease, LEASE_SECONDS):
                    logger.warning(f"Folder archive: the slot {lease.pool} lapsed while streaming")
            except Exception as exc:  # noqa: BLE001 - the stream goes on; the lease lapses
                logger.warning(f"Folder archive: the slot could not be renewed: {exc!r}")

    def kept(self, chunks: Iterator[bytes]) -> Iterator[bytes]:
        """``chunks``, renewing the slot as they are read; closing it closes them."""
        try:
            for chunk in chunks:
                self.renew()
                yield chunk
        finally:
            close = getattr(chunks, "close", None)
            if close is not None:
                close()


class ArchiveSlots:
    def __init__(
        self, *, max_concurrent: int, max_per_user: int, store: SlotsPort | None = None
    ) -> None:
        if max_concurrent < 1 or max_per_user < 1:
            raise ValueError("max_concurrent and max_per_user are positive")
        self.max_concurrent = max_concurrent
        self.max_per_user = max_per_user
        self.store: SlotsPort = store if store is not None else MemorySlots()
        self._lock = threading.Lock()

    @property
    def in_flight(self) -> int:
        """Archives streaming now, in every process sharing the store."""
        return self.store.held(SERVER_POOL, self.max_concurrent)

    def claim(self, user_id: str) -> ArchiveSlot | None:
        """A slot for ``user_id``, or None when they, or the deployment, are at the cap."""
        mine = self.store.acquire(USER_POOL + user_id, self.max_per_user, LEASE_SECONDS)
        if mine is None:
            return None
        server = self.store.acquire(SERVER_POOL, self.max_concurrent, LEASE_SECONDS)
        if server is None:
            self.store.release(mine)
            return None
        return ArchiveSlot(self, user_id, (mine, server))

    def held_by(self, user_id: str) -> int:
        return self.store.held(USER_POOL + user_id, self.max_per_user)

    def _release(self, slot: ArchiveSlot) -> None:
        with self._lock:
            if slot._released:
                return
            slot._released = True
        for lease in slot._leases:
            try:
                self.store.release(lease)
            except Exception as exc:  # noqa: BLE001 - the lease lapses on its own
                logger.warning(f"Folder archive: the slot could not be given back: {exc!r}")


_SLOTS: ArchiveSlots | None = None
_SLOTS_LOCK = threading.Lock()


def archive_slots() -> ArchiveSlots:
    """The deployment's slots, sized from ``files.archive`` on first use, on the
    coordination's store (shared once the lifespan started it)."""
    global _SLOTS
    with _SLOTS_LOCK:
        if _SLOTS is None:
            archive = nexus_config.settings.files.archive
            _SLOTS = ArchiveSlots(
                max_concurrent=archive.max_concurrent,
                max_per_user=archive.max_per_user,
                store=coordination.slots(),
            )
        return _SLOTS


def archive_busy(slots: ArchiveSlots, user_id: str) -> JSONResponse:
    """429 for an archive refused a slot: why (``scope``: ``user``, theirs is
    still building; ``server``, the deployment is at its cap) and when to try again."""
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

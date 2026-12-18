"""Folder sizes for the routes: cached, computed a few at a time (#1786 S3).

``FolderStatsService.stats`` answers from the cache when it can; otherwise it lists
the folder (``FilesService.folder_stats``) in a worker thread and keeps the answer
``ttl_seconds``. One per API process (``runtime.py``):

* **single-flight**: requests for a folder whose listing is under way wait for it,
  so a folder is listed once however many ask at the same time;
* **bounded**: at most ``max_concurrent`` listings run at once in the process; the
  others wait on the event loop, holding no worker thread.

The cache is read and written in worker threads too (a key-value service is
network I/O): nothing here blocks the event loop. A cache that fails is a miss.

A write during a listing can leave its answer, counted before the write, in the
cache until the TTL: the write dropped the entry before the listing put it back.
"""

from __future__ import annotations

import asyncio
import weakref
from dataclasses import dataclass, field

from fastapi.concurrency import run_in_threadpool
from naas_abi.apps.nexus.apps.api.app.services.files.files__schema import FolderStats
from naas_abi.apps.nexus.apps.api.app.services.files.folder_stats.port import (
    FolderStatsCachePort,
)
from naas_abi.apps.nexus.apps.api.app.services.files.service import FilesService
from naas_abi_core import logger


@dataclass
class _LoopState:
    """What the service coordinates on one event loop: asyncio primitives are bound
    to the loop they first wait on (an API process has one; tests make several)."""

    slots: asyncio.Semaphore
    flights: dict[str, asyncio.Future[FolderStats]] = field(default_factory=dict)


class FolderStatsService:
    def __init__(
        self, cache: FolderStatsCachePort, *, ttl_seconds: int, max_concurrent: int
    ) -> None:
        if max_concurrent < 1 or ttl_seconds < 1:
            raise ValueError("max_concurrent and ttl_seconds are positive")
        self.cache = cache
        self.ttl_seconds = ttl_seconds
        self.max_concurrent = max_concurrent
        self._states: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, _LoopState] = (
            weakref.WeakKeyDictionary()
        )

    def _state(self) -> _LoopState:
        loop = asyncio.get_running_loop()
        state = self._states.get(loop)
        if state is None:
            state = _LoopState(slots=asyncio.Semaphore(self.max_concurrent))
            self._states[loop] = state
        return state

    async def stats(self, files: FilesService, path: str, *, refresh: bool = False) -> FolderStats:
        """The size of the folder at ``path`` (a storage path the caller was
        authorized on). ``refresh``: list it again rather than read the cache."""
        key = FilesService.normalize_relative_path(path, allow_empty=True)
        if not refresh:
            cached = await run_in_threadpool(self._cached, key)
            if cached is not None:
                return cached

        state = self._state()
        flight = state.flights.get(key)
        if flight is None:
            # Its own task: a request that goes away (the client left) stops waiting,
            # never the listing the others wait for.
            flight = asyncio.ensure_future(self._compute(state, files, key))
            state.flights[key] = flight
            flight.add_done_callback(lambda done: self._landed(state, key, done))
        return await asyncio.shield(flight)

    async def _compute(self, state: _LoopState, files: FilesService, key: str) -> FolderStats:
        async with state.slots:
            stats = await run_in_threadpool(files.folder_stats, key)
        await run_in_threadpool(self._keep, key, stats)
        return stats

    @staticmethod
    def _landed(state: _LoopState, key: str, done: asyncio.Future[FolderStats]) -> None:
        if state.flights.get(key) is done:
            del state.flights[key]
        if not done.cancelled():
            done.exception()  # retrieved: no warning when nobody waits any more

    def _cached(self, key: str) -> FolderStats | None:
        try:
            return self.cache.get(key)
        except Exception as exc:  # noqa: BLE001 - a broken cache is a miss
            logger.warning(f"Folder sizes: cache read failed for {key!r}: {exc!r}")
            return None

    def _keep(self, key: str, stats: FolderStats) -> None:
        try:
            self.cache.put(key, stats, self.ttl_seconds)
        except Exception as exc:  # noqa: BLE001 - the answer stands, uncached
            logger.warning(f"Folder sizes: cache write failed for {key!r}: {exc!r}")

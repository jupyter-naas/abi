"""The workspace dictionary, built once and kept while its ontologies stay the same.

Building it parses every visible ontology file and resolves BFO buckets beyond their
imports: seconds on a large catalog, for an answer that rarely changes. An entry is
kept per catalog scope (the ontology refs the caller reads) and is served while:

- every local file it was built from keeps its modification time and size (an edited
  or replaced file builds it again, in any process);
- it is younger than ``TTL`` (ontologies that are named graphs, not files, change
  without a file to watch);
- nothing dropped it: a cache refresh (``/cache/clear``), a BFO bucket refresh, a
  refresh heard from another API process (``ontology.caches``), or a caller asking
  for a fresh one (``fresh=true``, after an edit made in Nexus).
"""

from __future__ import annotations

import asyncio
import os
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Iterable
from typing import Any

TTL = 600.0
ENTRIES = 8

Fingerprint = tuple[tuple[str, int, int], ...]


def fingerprint(paths: Iterable[str]) -> Fingerprint:
    """Each path's modification time and size; (-1, -1) for one that is no local file
    (a remote or created ontology) or cannot be read."""
    seen: list[tuple[str, int, int]] = []
    for path in sorted(set(paths)):
        try:
            stat = os.stat(path)
            seen.append((path, stat.st_mtime_ns, stat.st_size))
        except (OSError, ValueError):
            seen.append((path, -1, -1))
    return tuple(seen)


class DictionaryCache:
    def __init__(
        self, ttl: float = TTL, entries: int = ENTRIES, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.ttl = ttl
        self.entries = entries
        self.clock = clock
        self._items: OrderedDict[tuple[str, ...], tuple[Fingerprint, float, dict[str, Any]]] = (
            OrderedDict()
        )
        self._locks: dict[tuple[str, ...], asyncio.Lock] = {}

    def clear(self, _key: str | None = None) -> None:
        self._items.clear()

    def _fresh(self, scope: tuple[str, ...], seen: Fingerprint) -> dict[str, Any] | None:
        item = self._items.get(scope)
        if item is None:
            return None
        built_from, built_at, value = item
        if built_from != seen or self.clock() - built_at > self.ttl:
            self._items.pop(scope, None)
            return None
        self._items.move_to_end(scope)
        return value

    async def get(
        self,
        scope: Iterable[str],
        paths: Iterable[str],
        build: Callable[[], Awaitable[dict[str, Any]]],
        *,
        fresh: bool = False,
    ) -> dict[str, Any]:
        """The dictionary of ``scope``, built by ``build`` when none is kept for these
        files; callers asking at once share one build."""
        key = tuple(scope)
        paths = list(paths)
        if not fresh:
            kept = self._fresh(key, fingerprint(paths))
            if kept is not None:
                return kept
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            seen = fingerprint(paths)
            if not fresh:
                kept = self._fresh(key, seen)
                if kept is not None:
                    return kept
            value = await build()
            self._items[key] = (seen, self.clock(), value)
            self._items.move_to_end(key)
            while len(self._items) > self.entries:
                self._items.popitem(last=False)
            return value


DICTIONARY_CACHE = DictionaryCache()


def _listen() -> None:
    from naas_abi.apps.nexus.apps.api.app.services.coordination.runtime import INVALIDATION

    # The ontology caches' channel: a refresh made in another API process.
    INVALIDATION.on("ontology.caches", DICTIONARY_CACHE.clear)


_listen()

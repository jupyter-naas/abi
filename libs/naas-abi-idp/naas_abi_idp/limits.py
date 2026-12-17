"""Rate limits kept in the provider's own documents.

A counter is one document, so counting an attempt and refusing the next are one
compare-and-set: parallel guesses cannot all slip under the limit. Sign-in
guesses are counted *before* they are judged and given back on success, so a
burst of parallel requests spends the same budget as a sequence.
"""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable

from naas_abi_idp.models import RATE_LIMITS
from naas_abi_idp.ports import DocumentStore, RateLimited

_ATTEMPTS = 8  # compare-and-set retries under contention


class RateLimiter:
    def __init__(
        self,
        store: DocumentStore,
        window_seconds: int,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._store, self._window, self._clock = store, window_seconds, clock

    @staticmethod
    def _id(key: str) -> str:
        return hashlib.sha256(key.encode()).hexdigest()

    def consume(
        self,
        key: str,
        limit: int,
        window: int | None = None,
        *,
        busy_allows: bool = False,
    ) -> int:
        """Count one attempt of ``key``; ``RateLimited`` when ``limit`` attempts
        already happened in the window (``window`` seconds, else the limiter's).
        Returns the attempts left.

        A counter changed by others on every try (contended past the retries)
        refuses, unless ``busy_allows``: a counter that everyone shares (one per
        address) must not let a flood of requests refuse the next caller, who
        did nothing; it lets the attempt through uncounted."""
        id = self._id(key)
        window = window or self._window
        for _ in range(_ATTEMPTS):
            now = self._clock()
            doc = self._store.get(RATE_LIMITS, id)
            events = [
                t for t in (doc.data["events"] if doc else []) if now - t < window
            ]
            if len(events) >= limit:
                raise RateLimited(max(1, int(events[0] + window - now) + 1))
            events.append(now)
            data: dict = {"events": events}
            if window != self._window:
                # Kept with the counter, so ``purge`` keeps it as long.
                data["window"] = window
            written = (
                self._store.replace(doc, RATE_LIMITS, data)
                if doc is not None
                else self._store.create(RATE_LIMITS, id, data)
            )
            if written is not None:
                return limit - len(events)
        if busy_allows:
            return limit
        raise RateLimited(window)  # contended past the retries: refuse

    def check(self, key: str, limit: int, window: int | None = None) -> None:
        """``RateLimited`` when ``limit`` attempts of ``key`` already happened in
        the window; counts nothing (``consume`` counts a failure afterwards)."""
        window = window or self._window
        doc = self._store.get(RATE_LIMITS, self._id(key))
        now = self._clock()
        events = [t for t in (doc.data["events"] if doc else []) if now - t < window]
        if len(events) >= limit:
            raise RateLimited(max(1, int(events[0] + window - now) + 1))

    def refund(self, key: str) -> None:
        """Give back the newest attempt of ``key`` (a sign-in that succeeded)."""
        id = self._id(key)
        for _ in range(_ATTEMPTS):
            doc = self._store.get(RATE_LIMITS, id)
            if doc is None or not doc.data["events"]:
                return
            data = {**doc.data, "events": doc.data["events"][:-1]}
            if self._store.replace(doc, RATE_LIMITS, data) is not None:
                return

    def reset(self, key: str) -> None:
        self._store.delete(RATE_LIMITS, self._id(key))

    def purge(self, now: float | None = None) -> int:
        """Delete the counters with no attempt left in their window."""
        now = self._clock() if now is None else now
        removed, after = 0, None
        while True:
            page = self._store.find(RATE_LIMITS, limit=200, after=after)
            for doc in page.items:
                window = doc.data.get("window") or self._window
                if all(now - t >= window for t in doc.data["events"]):
                    removed += self._store.delete(
                        RATE_LIMITS, doc.id, version=doc.version
                    )
            after = page.cursor
            if after is None:
                return removed

"""A session's events as Server-Sent Events (``text/event-stream``).

Each event is one SSE message::

    id: <seq>
    event: <kind>
    data: <the event as one line of JSON>

The start point is the ``Last-Event-ID`` header (what a browser's ``EventSource``
sends when it connects again), else the ``after_seq`` query, else 0. The core
``EventStream`` gives the stored events after it, then the live ones, with no gap
and no duplicate; it ends after the last event of a closed (or failed) session.

The server sets no time limit. With no event for ``KEEP_ALIVE_SECONDS``, a comment
line keeps the connection open through proxies. ``EventStream.read`` blocks, so each
read runs in a worker thread for at most ``READ_SECONDS``: the event loop never
waits, and a client that goes away frees its thread within that time. Each stream
has a limiter of its own (one thread at a time), so open streams never take the
threads of the shared pool that the other routes use; ``MAX_OPEN_STREAMS`` bounds
them in each process. Closing the stream closes the subscription only: the turn
goes on.
"""

from __future__ import annotations

import json
import threading
import time
import weakref
from collections.abc import AsyncIterator
from typing import Any

import anyio
from fastapi import HTTPException
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    SessionEvent,
    SessionEventStream,
)

# A comment line after this many seconds with no event.
KEEP_ALIVE_SECONDS = 15.0
# The longest one blocking read waits, in its worker thread.
READ_SECONDS = 1.0
# The open streams of one process, at most.
MAX_OPEN_STREAMS = 256
# The largest ``seq`` a client can name (the document store keeps 64-bit integers).
MAX_SEQ = 2**63 - 1

# Headers that stop proxy buffering and caching: the events must arrive one by one.
SSE_HEADERS = {
    "Cache-Control": "no-cache, no-transform",
    "X-Accel-Buffering": "no",
}


def event_json(event: SessionEvent) -> dict[str, Any]:
    """An event as the routes give it (the page of events, and each SSE ``data``)."""
    return {
        "session_id": event.session_id,
        "seq": event.seq,
        "at": event.at.isoformat(),
        "kind": event.kind.value,
        "turn_id": event.turn_id,
        "data": event.data,
    }


def sse_message(event: SessionEvent) -> str:
    """One SSE message. ``json.dumps`` escapes line breaks inside strings, so the
    data is one line."""
    data = json.dumps(event_json(event), separators=(",", ":"), default=str)
    return f"id: {event.seq}\nevent: {event.kind.value}\ndata: {data}\n\n"


def start_seq(last_event_id: str | None, after_seq: int | None) -> int:
    """The ``seq`` after which the stream starts: ``Last-Event-ID``, else
    ``after_seq``, else 0. A ``Last-Event-ID`` that is not a ``seq`` is a 422."""
    if last_event_id is not None and last_event_id.strip() != "":
        value = last_event_id.strip()
        if not value.isascii() or not value.isdigit() or int(value) > MAX_SEQ:
            raise HTTPException(status_code=422, detail="Last-Event-ID is not an event id")
        return int(value)
    return after_seq or 0


class OpenStreams:
    """The count of open streams in this process, bounded."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.count = 0

    def take(self, limit: int) -> bool:
        with self._lock:
            if self.count >= limit:
                return False
            self.count += 1
            return True

    def give_back(self) -> None:
        with self._lock:
            self.count = max(0, self.count - 1)


OPEN_STREAMS = OpenStreams()


class SseBody:
    """The SSE body of one ``EventStream``, which holds one place in ``OPEN_STREAMS``.

    ``release`` closes the stream and gives the place back, once. The body calls it
    when it ends, when the client goes away, or on an error; a body that never
    started (the client went away before the first byte) calls it when it is
    collected."""

    def __init__(self, stream: SessionEventStream, last: str | None = None) -> None:
        """``last``: a message sent once the stream ended (not when the client went
        away), so that a client knows not to connect again."""
        self._stream = stream
        self._last = last
        self._lock = threading.Lock()
        self._released = False

    def release(self) -> None:
        with self._lock:
            if self._released:
                return
            self._released = True
        try:
            self._stream.close()
        finally:
            OPEN_STREAMS.give_back()

    def events(self) -> AsyncIterator[str]:
        body = self._events()
        weakref.finalize(body, self.release)
        return body

    async def _events(self) -> AsyncIterator[str]:
        stream = self._stream
        try:
            limiter = anyio.CapacityLimiter(1)
            yield ": open\n\n"  # the headers and a first byte go out at once
            quiet_since = time.monotonic()
            while not stream.ended:
                event = await anyio.to_thread.run_sync(stream.read, READ_SECONDS, limiter=limiter)
                if event is not None:
                    yield sse_message(event)
                    quiet_since = time.monotonic()
                elif not stream.ended and time.monotonic() - quiet_since >= KEEP_ALIVE_SECONDS:
                    yield ": keep-alive\n\n"
                    quiet_since = time.monotonic()
            if self._last is not None:
                yield self._last
        finally:
            self.release()

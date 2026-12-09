"""A terminal tab of a remote serving engine (``attach_terminal`` over NATS).

The client holds the tab's input as app.v1 frames on a stream inbox of its own
connection (``FrameSource``), which the engine pulls; it pulls the TUI's
output from the engine's inbox (``FrameReader``). The frames and their control
messages are those of ``agent_session.proto`` ("Terminal takeover"). Bytes
pass through memory only: never a log line or an error text.

``send`` returns False when the last status said that this tab is not the
writer (the engine drops such input anyway), and waits while 1 MiB of input
waits for the engine. ``give_back`` is the client's ``give_back`` call.
``close`` detaches the tab; a stream dropped without ``close`` is closed when
it is garbage collected.
"""

from __future__ import annotations

import asyncio
import contextlib
import threading
import weakref
from collections.abc import Callable
from concurrent.futures import TimeoutError as FutureTimeoutError
from typing import Any

from naas_abi_proto.agent_session.v1 import agent_session_pb2 as pb
from naas_abi_sdk.app_frames import NORMAL, FrameReader, FrameSource, PeerGone
from naas_abi_sdk.messages import is_stream_inbox

from naas_abi_core.services.agent_session.adapters.agent_session_nats_contract import (
    TERMINAL_ENDED,
    TERMINAL_RESIZE,
    TERMINAL_STATUS,
    TERMINAL_TAKE_KEYBOARD,
    read_terminal_control,
    terminal_control,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    TERMINAL_MESSAGE_BYTES,
    InvalidContentError,
    TerminalEnded,
    TerminalMessage,
    TerminalSize,
    TerminalStatus,
    TerminalStream,
)

# A receive with no timeout waits in steps of this (the loop's calls have one).
RECEIVE_STEP_SECONDS = 30.0
# How long a close waits for the engine to take the end of the input.
CLOSE_SECONDS = 2.0
# Why a stream ended when the engine closed it with no ``ended`` message.
ENDED_ERROR = "error"
ENDED_DETACHED = "detached"


async def _shut(source: FrameSource, reader: FrameReader) -> None:
    await reader.stop()
    source.send_close(NORMAL, ENDED_DETACHED)
    with contextlib.suppress(asyncio.TimeoutError):
        await asyncio.wait_for(source.settled(), CLOSE_SECONDS)
    await source.stop()


def _shut_later(rpc: Any, source: FrameSource, reader: FrameReader) -> None:
    """At garbage collection: close on the client's loop, with no wait."""
    loop = getattr(rpc, "_loop", None)
    if loop is not None and loop.is_running():
        with contextlib.suppress(RuntimeError):
            asyncio.run_coroutine_threadsafe(_shut(source, reader), loop)


class NatsTerminalStream(TerminalStream):
    """One tab of a remote engine's terminal stream (``TerminalStream``)."""

    def __init__(
        self,
        rpc: Any,
        tab_id: str,
        source: FrameSource,
        reader: FrameReader,
        give_back: Callable[[], Any],
    ) -> None:
        self.id = tab_id
        self.ended = False
        self._rpc = rpc
        self._source = source
        self._reader = reader
        self._give_back = give_back
        self._lock = threading.Lock()
        self._writer: bool | None = None  # unknown until the first status
        self._end: TerminalEnded | None = None
        self._closed = False
        self._finalizer = weakref.finalize(self, _shut_later, rpc, source, reader)

    @classmethod
    def open(
        cls,
        rpc: Any,
        session_id: str,
        size: TerminalSize,
        give_back: Callable[[], Any],
    ) -> NatsTerminalStream:
        """Attach a tab: the input's frames first, then the call (refusals
        raise as the call's), then the output's reader."""

        async def make_source() -> FrameSource:
            source = FrameSource(await rpc.connection())
            await source.start()
            return source

        source = rpc.run(make_source())
        try:
            request = pb.AttachTerminalRequest(
                session_id=session_id,
                cols=size.cols,
                rows=size.rows,
                frames_inbox=source.inbox,
            )
            response = rpc.call(
                "attach_terminal", request, pb.AttachTerminalResponse, session_id
            )
            if not is_stream_inbox(response.frames_inbox):
                raise RuntimeError("The engine gave no stream inbox for the output")
        except BaseException:
            with contextlib.suppress(Exception):
                rpc.run(source.stop(), timeout=5.0)
            raise

        async def make_reader() -> FrameReader:
            reader = FrameReader(
                source.nc,
                response.frames_inbox,
                max_message_bytes=TERMINAL_MESSAGE_BYTES,
            )
            reader.start()
            return reader

        reader = rpc.run(make_reader())
        return cls(rpc, response.tab_id, source, reader, give_back)

    # -- output ---------------------------------------------------------------

    async def _next(self, timeout: float) -> Any:
        try:
            return await asyncio.wait_for(self._reader.receive(), timeout)
        except TimeoutError:
            return None

    def _ended(self, reason: str) -> TerminalEnded:
        with self._lock:
            if self._end is None:
                self._end = TerminalEnded(reason)
            self.ended = True
            return self._end

    def receive(self, timeout: float | None = None) -> TerminalMessage | None:
        while True:
            if self._end is not None:
                return self._ended(self._end.reason)
            step = RECEIVE_STEP_SECONDS if timeout is None else max(0.0, timeout)
            received = self._rpc.run(self._next(step), timeout=step + 5.0)
            if received is None:
                if timeout is None:
                    continue
                return None
            if received.closed:
                reason = ENDED_DETACHED if received.code == NORMAL else ENDED_ERROR
                return self._ended(reason)
            if not received.text:
                return received.data
            control = read_terminal_control(received.data)
            if control is None:
                continue
            if control["type"] == TERMINAL_STATUS:
                writer = bool(control.get("writer"))
                with self._lock:
                    self._writer = writer
                return TerminalStatus(
                    state=str(control.get("state") or ""),
                    writer=writer,
                    holder=str(control.get("holder") or ""),
                )
            if control["type"] == TERMINAL_ENDED:
                return self._ended(str(control.get("reason") or ENDED_ERROR))
            # A control message this client does not know: skipped.

    # -- input ----------------------------------------------------------------

    def _send(self, data: bytes, *, text: bool = False) -> bool:
        if self._closed or self._end is not None:
            return False
        try:
            self._rpc.run(self._source.send(data, text=text))
        except (PeerGone, FutureTimeoutError):
            return False
        return True

    def send(self, data: bytes) -> bool:
        if len(data) > TERMINAL_MESSAGE_BYTES:
            raise InvalidContentError(
                f"A terminal message is at most {TERMINAL_MESSAGE_BYTES} bytes"
            )
        with self._lock:
            if self._writer is False:
                return False
        return self._send(bytes(data))

    def resize(self, cols: int, rows: int) -> None:
        size = TerminalSize(cols, rows)
        self._send(
            terminal_control(TERMINAL_RESIZE, cols=size.cols, rows=size.rows),
            text=True,
        )

    def take_keyboard(self) -> None:
        self._send(terminal_control(TERMINAL_TAKE_KEYBOARD), text=True)

    def give_back(self) -> None:
        self._give_back()

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            if self._end is None:
                self._end = TerminalEnded(ENDED_DETACHED)
        self._finalizer.detach()
        with contextlib.suppress(Exception):
            self._rpc.run(_shut(self._source, self._reader), timeout=10.0)

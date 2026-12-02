"""Bounded NATS packet transport for domain-owned streaming operations.

Inputs spool to temporary disk, within budgets: per session
(``max_upload_bytes``), per host (``max_buffered_upload_bytes``) and per caller
(a quarter of each, at least one upload). Only the operations a host declares
in ``uploads`` take one; an ``authorize`` hook checks, at ``open``, that the
caller may run such an operation on the metadata's resource before any byte is
spooled (and so for the operations named in ``checked``, which take no upload). Only an explicit start calls the domain handler; closing an incomplete
upload cannot modify its destination. No durable replay.
Each session is one SERVER span continuing the caller's trace from ``open``; the
handler runs inside it, and its real failure is recorded there, never replied.

Sessions belong to their host's owner: the engine's instance id when the engine
builds the host (``nats_sessions.owned_by``). At a handover ``stop_accepting``
ends ``open`` (a queue group) and the owner's sessions go on until they finish.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import math
import queue
import tempfile
import threading
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from functools import partial
from typing import Any
from uuid import uuid4

from google.protobuf.message import DecodeError
from naas_abi_core import logger
from naas_abi_core.engine.call_context import (
    ANONYMOUS,
    CallContext,
    service_account,
    use_call_context,
)
from naas_abi_core.engine.nats_auth import InvalidServiceTokenError
from naas_abi_core.engine.nats_identity import caller_context, for_request, refusal
from naas_abi_core.engine.nats_sessions import (
    ServicePrimary,
    SessionHost,
    flush_to_broker,
    session_owner,
    stop_delivery,
    until,
)
from naas_abi_core.services.iam.enforcement import authorization_error_code
from naas_abi_proto.transfer.v1 import transfer_pb2 as pb
from naas_abi_sdk.messages import reply, reply_allowed
from naas_abi_sdk.telemetry import ServedTransfer, serve_transfer
from nats.errors import Error as NATSError

# How long stop() waits for the broker to confirm its unsubscribes (twice at
# most: one wait to write them, one for the broker's answer).
STOP_FLUSH_SECONDS = 1

# Default upload budgets of a host: per session, and spooled at once per host.
DEFAULT_MAX_UPLOAD_BYTES = 64 * 1024 * 1024
DEFAULT_MAX_BUFFERED_UPLOAD_BYTES = 256 * 1024 * 1024
# A caller's share of a host's sessions and spooled bytes.
CALLER_SHARE = 4

OPERATIONS = {
    "open": (pb.OpenRequest, pb.OpenResponse),
    "write": (pb.WriteRequest, pb.WriteResponse),
    "start": (pb.StartRequest, pb.StartResponse),
    "read": (pb.ReadRequest, pb.ReadResponse),
    "close": (pb.CloseRequest, pb.CloseResponse),
}


class TransferError(Exception):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


@dataclass
class TransferSession:
    caller: str
    operation: str
    metadata: bytes
    chunk_bytes: int
    source: Any = None
    queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=2))
    task: Any = None
    error: Any = None
    upload_sequence: int = 0
    read_sequence: int = 0
    uploaded: int = 0
    touched: float = 0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    trace: ServedTransfer = field(default_factory=ServedTransfer)
    # Who opened it: the handler runs as this caller.
    context: CallContext = ANONYMOUS


def same_caller(first: CallContext, second: CallContext) -> bool:
    """Whether two calls come from the same actor acting for the same user."""
    return (first.principal, first.on_behalf_of) == (
        second.principal,
        second.on_behalf_of,
    )


async def stream_thread(function, *args):
    """Do not close a stream while synchronous backend code still uses it."""
    task = asyncio.create_task(asyncio.to_thread(function, *args))
    cancelled = False
    while True:
        try:
            result = await asyncio.shield(task)
            break
        except asyncio.CancelledError:
            if task.cancelled():
                raise
            cancelled = True
    if cancelled:
        raise asyncio.CancelledError()
    return result


async def thread_frames(
    produce: Callable[[Callable[[bytes], bool]], None], *, max_queued: int = 2
) -> AsyncIterator[bytes]:
    """Yield the frames ``produce(emit)`` emits, running it on its own thread.

    One dedicated thread for the whole stream, from opening the backend to
    closing it: some backends bind a result to the thread that created it
    (pyoxigraph aborts the process otherwise), so pool threads, which change
    between calls, cannot be used. ``emit`` waits while ``max_queued`` frames
    are unread and returns ``False`` once the reader is gone; ``produce`` must
    then return, which closes the backend. An exception from ``produce`` is
    raised to the reader after the frames emitted before it.
    """
    frames: queue.Queue = queue.Queue(maxsize=max_queued)
    stopped = threading.Event()

    def put(item: tuple) -> bool:
        while not stopped.is_set():
            try:
                frames.put(item, timeout=0.2)
                return True
            except queue.Full:
                continue
        return False

    def run() -> None:
        try:
            produce(lambda frame: put(("frame", frame)))
        except BaseException as exc:  # noqa: BLE001 - delivered to the reader
            put(("error", exc))
            return
        put(("end", None))

    # The producer's spans nest under the caller's (the transfer session's).
    context = contextvars.copy_context()
    threading.Thread(
        target=context.run, args=(run,), name="nats-transfer-stream", daemon=True
    ).start()
    try:
        while True:
            try:
                kind, value = await asyncio.to_thread(frames.get, True, 0.2)
            except queue.Empty:
                continue
            if kind == "frame":
                yield value
            elif kind == "error":
                raise value
            else:
                return
    finally:
        stopped.set()


async def drain_shared(subscriptions: list[Any], shared: list[Any]) -> None:
    """Drain the ``shared`` subscriptions and drop them from ``subscriptions``.

    Draining lets the messages already delivered run; the others stay.
    """
    draining, shared[:] = list(shared), []
    for sub in draining:
        subscriptions.remove(sub)
    await stop_delivery(draining)  # before draining: nothing more can arrive
    for sub in draining:
        await sub.drain()


class TransferHost(SessionHost):
    def __init__(
        self,
        prefix,
        verifier,
        handler,
        *,
        operations,
        uploads=(),
        checked=(),
        authorize=None,
        chunk_bytes=64 * 1024,
        idle_seconds=60.0,
        max_sessions=32,
        max_upload_bytes=DEFAULT_MAX_UPLOAD_BYTES,
        total_seconds=None,
        max_buffered_upload_bytes=DEFAULT_MAX_BUFFERED_UPLOAD_BYTES,
        max_caller_sessions=None,
        close_timeout_seconds=1.0,
        error_mapper=None,
        owner=None,
    ):
        """``owner``: the id in this host's session subjects; by default the
        engine's (``nats_sessions.owned_by``), else a new one.

        ``uploads``: the operations that read an upload; ``write`` is refused on
        any other. ``authorize(operation, metadata)``: run as the caller at the
        ``open`` of an upload operation, and of each operation in ``checked``,
        it raises to refuse it (the domain's own check, on the metadata's
        resource). Upload budgets are finite.
        ``max_caller_sessions``: one caller's (actor and user) share of the
        sessions, a quarter of them by default."""
        if max_upload_bytes is None or max_buffered_upload_bytes is None:
            raise ValueError("Transfer upload budgets must be finite")
        uploads, checked = set(uploads), set(checked)
        if not uploads <= set(operations):
            raise ValueError("An upload operation must be one of the operations")
        if not checked <= set(operations):
            raise ValueError("A checked operation must be one of the operations")
        if max_caller_sessions is None:
            max_caller_sessions = max(1, max_sessions // CALLER_SHARE)
        if not math.isfinite(idle_seconds) or idle_seconds <= 0:
            raise ValueError("Transfer idle timeout must be positive and finite")
        if total_seconds is not None and (
            not math.isfinite(total_seconds) or total_seconds <= 0
        ):
            raise ValueError("Transfer deadline must be positive and finite")
        if (
            chunk_bytes < 1024
            or max_sessions < 1
            or max_upload_bytes < 1
            or max_buffered_upload_bytes < 1
            or not 1 <= max_caller_sessions <= max_sessions
        ):
            raise ValueError("Invalid transfer capacity")
        if close_timeout_seconds <= 0 or not math.isfinite(close_timeout_seconds):
            raise ValueError("Close timeout must be positive and finite")
        self.close_timeout_seconds = close_timeout_seconds
        self.max_buffered_upload_bytes = max_buffered_upload_bytes
        self.buffered_upload_bytes = 0
        self.retiring: set[asyncio.Task] = set()
        self.prefix, self.verifier, self.handler = prefix, verifier, handler
        self.owner = session_owner(owner)
        self.operations, self.chunk_bytes = set(operations), chunk_bytes
        self.uploads, self.authorize = uploads, authorize
        self.checked = checked
        self.max_caller_sessions = max_caller_sessions
        # A caller's share of the spooled bytes: at least one whole upload.
        self.max_caller_buffered_bytes = max(
            max_upload_bytes, max_buffered_upload_bytes // CALLER_SHARE
        )
        self.idle_seconds, self.max_sessions = idle_seconds, max_sessions
        self.max_upload_bytes, self.total_seconds = max_upload_bytes, total_seconds
        self.error_mapper = error_mapper
        self.sessions: dict[str, TransferSession] = {}
        self.subscriptions: list[Any] = []
        self.nc: Any = None
        # ``open``, on a queue group: any owner may answer it.
        self.shared_subscriptions: list[Any] = []
        self.tasks: set[asyncio.Task] = set()
        self.reaper = None
        self.packet_bytes = 0

    async def start(self, nc):
        self.nc = nc
        self.packet_bytes = nc.max_payload  # the broker's limit, the only one
        self.chunk_bytes = min(self.chunk_bytes, self.packet_bytes // 2)
        if self.chunk_bytes < 1024:
            raise ValueError("Broker payload is too small for transfers")
        try:
            for operation in OPERATIONS:
                self.subscriptions.append(
                    await nc.subscribe(
                        f"{self.prefix}.{operation}",
                        queue=f"{self.prefix}.owners" if operation == "open" else "",
                        cb=partial(self._dispatch, operation),
                    )
                )
                if operation == "open":
                    self.shared_subscriptions.append(self.subscriptions[-1])
            for operation in OPERATIONS.keys() - {"open"}:
                self.subscriptions.append(
                    await nc.subscribe(
                        f"{self.prefix}.{self.owner}.{operation}",
                        cb=partial(self._dispatch, operation),
                    )
                )
            await flush_to_broker(nc)
            self.reaper = asyncio.create_task(self._expire())
        except BaseException:
            await self.stop()
            raise

    async def stop_accepting(self):
        """Drain ``open``: new transfers go to another owner, this one's go on."""
        await drain_shared(self.subscriptions, self.shared_subscriptions)

    async def sessions_finished(self):
        await until(lambda: not self.sessions)

    async def stop(self):
        subscribed = bool(self.subscriptions)
        for sub in self.subscriptions:
            await sub.unsubscribe()
        self.subscriptions.clear()
        if subscribed and self.nc is not None:
            # Once stop returns the broker has dropped the subjects: a request
            # finds no responder, never a host that no longer answers, unless
            # the broker did not answer within STOP_FLUSH_SECONDS (a
            # reconnecting connection must not eat the shutdown's grace).
            with contextlib.suppress(NATSError, asyncio.TimeoutError):
                await flush_to_broker(self.nc, timeout=STOP_FLUSH_SECONDS)
        self.shared_subscriptions.clear()
        if self.reaper:
            self.reaper.cancel()
            await asyncio.gather(self.reaper, return_exceptions=True)
        for task in self.tasks:
            task.cancel()
        for key in list(self.sessions):
            self._begin_close(key, "stopped")
        pending = self.tasks | self.retiring
        if pending:
            await asyncio.wait(pending, timeout=self.close_timeout_seconds)

    async def _expire(self):
        while True:
            await asyncio.sleep(min(1, self.idle_seconds))
            now = asyncio.get_running_loop().time()
            expired = [
                key
                for key, value in self.sessions.items()
                if not value.lock.locked() and now - value.touched > self.idle_seconds
            ]
            for key in expired:
                self._begin_close(key, "expired")

    def _begin_close(self, key, how):
        session = self.sessions.pop(key, None)
        if session is None:
            return None
        # The span ends with the public session, not with a blocked backend.
        session.trace.end(
            how, cancelled=session.task is not None and not session.task.done()
        )
        task = asyncio.create_task(self._retire(session))
        self.retiring.add(task)
        task.add_done_callback(self.retiring.discard)
        task.add_done_callback(self._observe_cleanup)
        return task

    @staticmethod
    def _observe_cleanup(task):
        if not task.cancelled() and task.exception():
            logger.opt(exception=task.exception()).error("Transfer cleanup failed")

    async def _retire(self, session):
        # Keep the file alive until every synchronous user has stopped. A blocked
        # backend must not hold the expiry loop or the public session slot.
        async with session.lock:
            try:
                if session.task:
                    session.task.cancel()
                    await asyncio.gather(session.task, return_exceptions=True)
            finally:
                if session.source is not None:
                    session.source.close()
                self.buffered_upload_bytes -= session.uploaded

    async def _close(self, key):
        task = self._begin_close(key, "closed")
        if task:
            done, _ = await asyncio.wait({task}, timeout=self.close_timeout_seconds)
            if not done:
                logger.warning("Transfer cleanup deferred until backend returns")

    async def _dispatch(self, operation, msg):
        if not reply_allowed(msg.reply):
            # Dropped before anything is done: the reply subject is the sender's.
            logger.warning(f"Dropped a transfer {operation} replying to {msg.reply!r}")
            return
        if operation != "open":
            try:
                transfer_id = OPERATIONS[operation][0].FromString(msg.data).id
            except DecodeError:
                transfer_id = ""
            # Compatibility subjects fan out; only the encoded owner may reply.
            if ":" in transfer_id and transfer_id.split(":", 1)[0] != self.owner:
                return
        if len(self.tasks) >= self.max_sessions * 4:
            response = OPERATIONS[operation][1]()
            response.error.code, response.error.message = (
                "RESOURCE_EXHAUSTED",
                "Transfer request capacity reached",
            )
            if msg.reply:
                await reply(msg, response.SerializeToString())
            return
        task = asyncio.create_task(self._handle(operation, msg))
        self.tasks.add(task)
        task.add_done_callback(self._finished)

    def _finished(self, task):
        self.tasks.discard(task)
        if not task.cancelled() and task.exception():
            logger.error("Transfer reply failed: {}", type(task.exception()).__name__)

    def _error(self, exc):
        if isinstance(exc, TransferError):
            return exc.code, str(exc)
        if isinstance(exc, InvalidServiceTokenError):
            return "UNAUTHENTICATED", refusal(exc, "Invalid service token")
        if isinstance(exc, asyncio.TimeoutError):
            return "DEADLINE_EXCEEDED", "Configured operation deadline exceeded"
        # The caller's authorization outcome, decided by the domain.
        code = authorization_error_code(exc)
        if code is not None:
            return code, str(exc)
        if self.error_mapper:
            mapped = self.error_mapper(exc)
            if mapped:
                return mapped
        if isinstance(exc, (ValueError, TypeError, DecodeError)):
            return "INVALID_ARGUMENT", "Invalid transfer or operation payload"
        logger.opt(exception=exc).error("Unexpected transfer failure")
        return "INTERNAL", "Streaming operation failed"

    async def _handle(self, operation, msg):
        response = OPERATIONS[operation][1]()
        caller = request = None
        try:
            context = caller_context(msg.headers, self.verifier)
            caller = context.principal.id
            if len(msg.data) > self.packet_bytes:
                raise TransferError(
                    "PAYLOAD_TOO_LARGE", "Transfer packet exceeds broker limit"
                )
            request = OPERATIONS[operation][0].FromString(msg.data)
            response = await self._execute(
                operation, request, caller, msg.headers, context
            )
        except Exception as exc:  # noqa: BLE001 - sanitize errors at transport boundary
            response.error.code, response.error.message = self._error(exc)
            # A failed chunk of the session's own caller fails its span (once:
            # a handler failure is recorded when it happens, not when read).
            session = self.sessions.get(getattr(request, "id", ""))
            if (
                session is not None
                and session.caller == caller
                and exc is not session.error
            ):
                session.trace.fail(exc, response.error.code, response.error.message)
        if msg.reply:
            await reply(msg, response.SerializeToString())

    async def _produce(self, session):
        async def consume():
            iterator = self.handler(session.operation, session.metadata, session.source)
            try:
                async for frame in iterator:
                    if not isinstance(frame, bytes):
                        raise TypeError("Transfer handlers must yield bytes")
                    for offset in range(0, max(1, len(frame)), session.chunk_bytes):
                        data = frame[offset : offset + session.chunk_bytes]
                        await session.queue.put(
                            (data, offset + session.chunk_bytes >= len(frame))
                        )
            finally:
                await iterator.aclose()

        # The handler's spans nest under the session's, and it runs as the
        # session's caller; asyncio.to_thread (and so stream_thread) and
        # thread_frames copy this context into their worker threads.
        with session.trace.activate(), use_call_context(session.context):
            try:
                if self.total_seconds is None:
                    await consume()
                else:
                    await asyncio.wait_for(consume(), self.total_seconds)
            except Exception as exc:  # noqa: BLE001 - delivered on the next read
                # Record failures even if the caller has abandoned the transfer.
                code, message = self._error(exc)
                session.trace.fail(exc, code, message)
                session.error = TransferError(code, message)

    async def _execute(self, operation, request, caller, headers=None, context=None):
        """``context``: the verified caller; by default ``caller`` acting for nobody."""
        now = asyncio.get_running_loop().time()
        if context is None:
            context = (
                CallContext(principal=service_account(caller)) if caller else ANONYMOUS
            )
        if operation == "open":
            if (
                request.operation not in self.operations
                or len(request.metadata) > 16 * 1024
            ):
                raise ValueError("Unsupported operation or oversized metadata")
            opener = for_request(context, request)
            if self.authorize is not None and (
                request.operation in self.uploads or request.operation in self.checked
            ):
                # Before any byte is spooled: may the caller run it at all?
                await asyncio.to_thread(
                    self._authorized, opener, request.operation, request.metadata
                )
            self._admit(opener)
            size = min(request.chunk_bytes or self.chunk_bytes, self.chunk_bytes)
            if size < 1024:
                raise ValueError("Chunk size is too small")
            key = f"{self.owner}:{uuid4().hex}"
            trace = serve_transfer(
                self.prefix,
                request.operation,
                headers,
                attributes={"abi.caller": caller},
            )
            trace.messages += 1
            self.sessions[key] = TransferSession(
                caller,
                request.operation,
                request.metadata,
                size,
                touched=now,
                trace=trace,
                context=opener,
            )
            return pb.OpenResponse(id=key, chunk_bytes=size)
        session = self.sessions.get(request.id)
        if session is None:
            if operation == "close":
                return pb.CloseResponse()
            raise TransferError("NOT_FOUND", "Transfer expired or closed")
        # The session runs as its opener, user included: only the same actor
        # acting for the same user may go on with it.
        if session.caller != caller or not same_caller(session.context, context):
            raise TransferError(
                "PERMISSION_DENIED", "Transfer belongs to another caller"
            )
        if operation == "close":
            session.trace.messages += 1
            await self._close(request.id)
            return pb.CloseResponse()
        # Only a request that passes its checks keeps the session alive.
        previous, session.touched = session.touched, now
        try:
            return await self._continue(operation, request, session)
        except BaseException:
            session.touched = previous
            raise

    def _authorized(self, context, operation, metadata):
        with use_call_context(context):
            self.authorize(operation, metadata)

    def _of_caller(self, context):
        return [s for s in self.sessions.values() if same_caller(s.context, context)]

    def _admit(self, context):
        """Room for one more session: on the host, and in the caller's share."""
        if (
            len(self.sessions) >= self.max_sessions
            or len(self.retiring) >= self.max_sessions
        ):
            raise TransferError(
                "RESOURCE_EXHAUSTED", "Transfer session capacity reached"
            )
        if len(self._of_caller(context)) >= self.max_caller_sessions:
            raise TransferError(
                "RESOURCE_EXHAUSTED", "Transfer session share of this caller reached"
            )

    async def _continue(self, operation, request, session):
        session.trace.messages += 1
        if session.lock.locked():
            raise TransferError(
                "CONFLICT", "Concurrent transfer operations are not allowed"
            )
        async with session.lock:
            if operation == "write":
                if session.operation not in self.uploads:
                    raise TransferError(
                        "INVALID_ARGUMENT", "This operation takes no upload"
                    )
                if session.task or request.sequence != session.upload_sequence:
                    raise TransferError("CONFLICT", "Invalid upload state or sequence")
                if len(request.data) > session.chunk_bytes:
                    raise TransferError(
                        "PAYLOAD_TOO_LARGE", "Upload chunk exceeds negotiated size"
                    )
                if session.uploaded + len(request.data) > self.max_upload_bytes:
                    raise TransferError(
                        "PAYLOAD_TOO_LARGE", "Configured total upload limit exceeded"
                    )
                if (
                    self.buffered_upload_bytes + len(request.data)
                    > self.max_buffered_upload_bytes
                ):
                    raise TransferError(
                        "RESOURCE_EXHAUSTED", "Total upload budget exhausted"
                    )
                if (
                    sum(s.uploaded for s in self._of_caller(session.context))
                    + len(request.data)
                    > self.max_caller_buffered_bytes
                ):
                    raise TransferError(
                        "RESOURCE_EXHAUSTED", "Upload budget of this caller exhausted"
                    )
                if session.source is None:
                    session.source = tempfile.TemporaryFile()
                # Reserve before yielding, including while a write is in flight.
                self.buffered_upload_bytes += len(request.data)
                session.uploaded += len(request.data)
                await stream_thread(session.source.write, request.data)
                session.trace.bytes_received += len(request.data)
                session.upload_sequence += 1
                return pb.WriteResponse()
            if operation == "start":
                if session.task:
                    raise TransferError(
                        "CONFLICT", "Transfer already started; do not replay"
                    )
                if session.source is not None:
                    session.source.seek(0)
                session.task = asyncio.create_task(self._produce(session))
                return pb.StartResponse()
            if not session.task or request.sequence != session.read_sequence:
                raise TransferError("CONFLICT", "Invalid read state or sequence")
            if session.queue.empty() and not session.task.done():
                # Event-driven long poll, bounded below the caller's RPC deadline.
                budget = min(
                    0.5, self.idle_seconds / 2, request.context.timeout_ms / 2000
                )
                if budget > 0:
                    waiting = asyncio.create_task(session.queue.get())
                    try:
                        await asyncio.wait(
                            (waiting, session.task),
                            timeout=budget,
                            return_when=asyncio.FIRST_COMPLETED,
                        )
                        if waiting.done():
                            data, end = waiting.result()
                            response = pb.ReadResponse(
                                data=data, frame_end=end, sequence=session.read_sequence
                            )
                            session.read_sequence += 1
                            session.trace.bytes_sent += len(data)
                            return response
                    finally:
                        waiting.cancel()
                        await asyncio.gather(waiting, return_exceptions=True)
            if session.queue.empty():
                if session.task.done():
                    if session.error:
                        raise session.error
                    return pb.ReadResponse(done=True, sequence=session.read_sequence)
                # Short bounded exchange even during minutes of model reasoning.
                return pb.ReadResponse(pending=True, sequence=session.read_sequence)
            data, end = session.queue.get_nowait()
            response = pb.ReadResponse(
                data=data, frame_end=end, sequence=session.read_sequence
            )
            session.read_sequence += 1
            session.trace.bytes_sent += len(data)
            return response


class ServiceWithTransfers(ServicePrimary):
    """A primary adapter: a NATS micro service whose streams use a TransferHost.

    Subclasses set ``_service`` (the started micro service, or None),
    ``_transfer`` and ``_dispatch`` (the domain's worker pool).
    """

    _transfer: TransferHost

    async def stop_accepting(self) -> None:
        """End ``open`` and the endpoints (queue groups); the calls received and
        the transfers go on."""
        await self._transfer.stop_accepting()
        await super().stop_accepting()

    async def sessions_finished(self) -> None:
        await super().sessions_finished()
        await self._transfer.sessions_finished()

    async def stop(self) -> None:
        """Deregister the service now, after the transfers."""
        await self._transfer.stop()
        await super().stop()

"""Shared transport for synchronous protobuf RPC adapters over Core NATS.

A call is attempted once. Transport failure does not prove that a remote side
effect did not happen; callers must reconcile uncertain outcomes before retrying.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import TimeoutError as FutureTimeoutError
from contextlib import contextmanager
from threading import Event as ThreadingEvent
from threading import RLock, Thread
from typing import Any, Self, TypeVar, cast

from google.protobuf.message import Message
from naas_abi_core import logger
from naas_abi_core.engine import nats_overflow
from naas_abi_core.engine.call_context import (
    CallContext,
    Principal,
    current_call_context,
    vouched_by_first_party,
)
from naas_abi_core.engine.nats_auth import (
    InvalidServiceTokenError,
    TokenSource,
    TokenVerifier,
)
from naas_abi_core.engine.nats_identity import (
    caller_context,
    refusal,
    request_envelope,
)
from naas_abi_core.engine.nats_naming import connection_name, rpc_client_role
from naas_abi_core.engine.nats_transfer import TransferError
from naas_abi_core.proto.common.v1 import common_pb2
from naas_abi_core.services.iam.agent_accounts import is_agent_account
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_proto.transfer.v1 import transfer_pb2 as transfer_pb
from naas_abi_sdk import no_responders, overflow
from naas_abi_sdk.messages import message_size
from naas_abi_sdk.telemetry import (
    TransferTrace,
    client_span,
    record_error,
    record_overflow,
    record_reply,
    transfer_span,
)
from naas_abi_sdk.transfer import transfer_subject
from nats.aio.client import Client as NATSClient
from nats.errors import MaxPayloadError, NoRespondersError
from nats.micro.request import ERROR_CODE_HEADER, ERROR_HEADER, Request

_ResponseT = TypeVar("_ResponseT", bound=Message)


# Reply header naming the CallError code of an error reply (ABI-level, not micro).
ERROR_CODE_REPLY_HEADER = "Abi-Error-Code"


class NatsRPCError(RuntimeError):
    """A transport-level RPC error, independent of a domain's error mapping."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"NATS RPC failed ({code}): {message}")


class NatsRPCPayloadTooLargeError(NatsRPCError):
    """Use streaming or a storage reference instead of replaying this call.

    ``unsent``: refused before anything left this process (the client's own
    size check), so the call can still go through the overflow upload.
    """

    def __init__(self, message: str, *, unsent: bool = False) -> None:
        self.unsent = unsent
        super().__init__("PAYLOAD_TOO_LARGE", message)


class RequestPayloadError(Exception):
    """An overflowed request body the primary could not read; reply with it."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


async def request_payload(request: Request) -> bytes:
    """The request's protobuf body, read from its overflow upload when it has one.

    Primaries call this instead of reading ``request.data``.
    """
    headers = request.headers or {}
    transfer_id = headers.get(overflow.REQUEST_HEADER)
    if not transfer_id:
        return request.data
    host = nats_overflow.current()
    if host is None:
        raise RequestPayloadError(
            "UNAVAILABLE", "This process cannot read overflowed requests"
        )
    try:
        return await host.fetch(transfer_id, headers)
    except TransferError as exc:
        raise RequestPayloadError(exc.code, str(exc)) from exc
    except TimeoutError as exc:
        raise RequestPayloadError(
            "DEADLINE_EXCEEDED", "Reading the overflowed request timed out"
        ) from exc


async def authenticate_request(
    request: Request, verifier: TokenVerifier, response_cls: Callable[..., Message]
) -> CallContext | None:
    """The verified caller of a ``nats.micro`` request (``nats_identity``).

    A refused caller is answered here, UNAUTHENTICATED and not retryable, and
    ``None`` comes back: the primary has nothing left to do.
    """
    try:
        return caller_context(request.headers, verifier)
    except InvalidServiceTokenError as exc:
        message = refusal(exc, "missing or invalid auth token")
    response = response_cls()
    _call_error(response).CopyFrom(
        common_pb2.CallError(code="UNAUTHENTICATED", message=message, retryable=False)
    )
    await respond_protobuf(request, response, response_cls)
    return None


def _call_error(response: Message) -> common_pb2.CallError:
    # Some contracts wrap CallError with typed domain details (DatasetError).
    error = cast(Any, response).error
    while not isinstance(error, common_pb2.CallError):
        error = error.error
    return error


def _error_code(response: Message) -> str:
    try:
        if not response.HasField("error"):
            return ""
    except ValueError:  # a response type without an error field
        return ""
    return _call_error(response).code


async def respond_protobuf(
    request: Request, response: Message, response_cls: Callable[..., Message]
) -> None:
    """Reply; replace an oversized reply with a small, non-retryable protobuf error.

    Error replies also carry their code in the ``Abi-Error-Code`` header (for the
    traffic view, which never reads payloads) and fail the current trace span.
    (``nats_tracing.traced_handler`` drops a request whose reply subject is
    not an inbox before it runs.)
    """
    payload = response.SerializeToString()
    code = _error_code(response)
    if code:
        record_error(code, _call_error(response).message)
    headers = {ERROR_CODE_REPLY_HEADER: code} if code else None
    try:
        # The broker's max_payload is the only limit. It counts the header
        # block, which nats-py's own check does not; a violation closes the
        # connection every primary in this process shares.
        limit = broker_limit(request)
        if limit is not None and message_size(payload, headers) > limit:
            raise MaxPayloadError()
        await request.respond(payload, headers=headers)
    except MaxPayloadError:
        if await _respond_overflow(request, payload):
            return
        error_response = response_cls()
        _call_error(error_response).CopyFrom(
            common_pb2.CallError(
                code="PAYLOAD_TOO_LARGE",
                message="Reply exceeds the payload limit; use streaming or a storage reference. "
                "The operation may already have completed; do not replay it automatically.",
                retryable=False,
            )
        )
        record_error("PAYLOAD_TOO_LARGE")
        await request.respond(
            error_response.SerializeToString(),
            headers={ERROR_CODE_REPLY_HEADER: "PAYLOAD_TOO_LARGE"},
        )


def broker_limit(request: Request) -> int | None:
    """The max_payload of the connection a request arrived on."""
    client = getattr(getattr(request, "_msg", None), "_client", None)
    limit = getattr(client, "max_payload", None)
    return limit if isinstance(limit, int) and limit > 0 else None


async def _respond_overflow(request: Request, payload: bytes) -> bool:
    """Park a reply that does not fit, for a client that can read it."""
    headers = request.headers or {}
    host = nats_overflow.current()
    if (
        host is None
        or headers.get(overflow.ACCEPT_HEADER) != "1"
        or not host.accepts(len(payload))
    ):
        return False
    try:
        transfer_id = await host.park(headers, payload)
    except (TransferError, InvalidServiceTokenError) as exc:
        logger.warning(f"Could not park an overflowing reply: {exc}")
        return False
    await request.respond(
        b"",
        headers={
            overflow.REPLY_HEADER: transfer_id,
            overflow.SIZE_HEADER: str(len(payload)),
        },
    )
    return True


def upload_chunks(pieces: Iterable[bytes], size: int) -> Iterator[bytes]:
    """``pieces`` regrouped into chunks of exactly ``size`` bytes (the last one
    shorter), read lazily: memory holds one chunk."""
    buffer = bytearray()
    for piece in pieces:
        buffer.extend(piece)
        while len(buffer) >= size:
            yield bytes(buffer[:size])
            del buffer[:size]
    if buffer:
        yield bytes(buffer)


def _check_deadline(deadline: float | None) -> None:
    if deadline is not None and time.monotonic() >= deadline:
        raise TimeoutError("The stream did not finish within its deadline")


def _stream_frames(
    exchange: Callable[[Any, Any], Any],
    transfer_id: str,
    deadline: float | None = None,
    stop: Callable[[], bool] | None = None,
) -> Iterator[bytes]:
    """The stream's frames; ``deadline`` (``time.monotonic()``) bounds the
    wait for them. ``stop``: asked before each read; true ends the frames
    there (the reader left), as if the stream were done."""
    sequence, frame = 0, bytearray()
    while True:
        _check_deadline(deadline)
        if stop is not None and stop():
            return
        reply = exchange(
            transfer_pb.ReadRequest(id=transfer_id, sequence=sequence),
            transfer_pb.ReadResponse,
        )
        if reply.sequence != sequence:
            raise NatsRPCError("INTERNAL", "Stream sequence mismatch")
        if reply.done:
            if frame:
                raise NatsRPCError("INTERNAL", "Stream ended mid-frame")
            return
        if reply.pending:
            time.sleep(0.02)
            continue
        sequence += 1
        frame.extend(reply.data)
        if reply.frame_end:
            yield bytes(frame)
            frame.clear()


def _announced_size(headers: Any) -> int:
    # Only bounds the wait; _download_async rejects a malformed size itself.
    try:
        return max(0, int(headers.get(overflow.SIZE_HEADER, "")))
    except ValueError:
        return 0


class _Reply:
    """A reassembled overflow reply, shaped like a NATS message."""

    def __init__(self, data: bytes, headers: dict[str, str] | None) -> None:
        self.data, self.headers = data, headers


class _CurrentUser:
    """Marks "the user of the current call" as a ``_call`` default."""


CURRENT_USER = _CurrentUser()


def _may_be_agent_account(context: CallContext) -> bool:
    """Whether the call's actor is, or may be, a work agent's account: its name
    has an agent account's form. A service account that is not first party and
    acts for a person, whose context carries no name (its id only), may be one:
    it counts as one, so a call without its delegation is refused, never sent
    with the engine's token (the rule of the work service's own check)."""
    principal = context.principal
    if principal.kind != "service_account":
        return is_agent_account(principal.name)
    if vouched_by_first_party(context):
        return False
    if principal.name is None:
        return context.on_behalf_of is not None
    return is_agent_account(principal.name)


class _Acting:
    """Who acts in a call, read with its user (a stream reads it once, when it
    opens, as its frames may be read in another thread or after the caller's
    context): the delegation that the actor holds for that user, if it is not
    first party, and whether the actor is a work agent's account, which calls
    with that delegation only. A credential: never printed."""

    __slots__ = ("agent", "token", "user_id")

    def __init__(self, context: CallContext) -> None:
        user = context.user
        self.token = context.delegated_token if user is not None else None
        self.user_id = user.id if user is not None else None
        self.agent = _may_be_agent_account(context)

    def __repr__(self) -> str:
        return f"_Acting(agent={self.agent}, user_id={self.user_id!r})"


class NatsRPCClient:
    """Owns one lazy connection and loop; domain subclasses own wire mappings."""

    def __init__(
        self,
        nats_url: str,
        credentials: TokenSource,
        timeout_seconds: float = 10.0,
        *,
        auth_header: str = "Nats-Auth-Token",
    ) -> None:
        """``credentials``: the engine's own tokens, or a service key's
        (``nats_credentials``). Never a signing secret."""
        self._auth_header = auth_header
        self._nats_url = nats_url
        self._credentials = credentials
        self._service_identity = credentials.identity
        self._timeout_seconds = timeout_seconds

        self._loop: asyncio.AbstractEventLoop | None = None
        self._loop_thread: Thread | None = None
        self._nc: NATSClient | None = None
        # Protect loop lifecycle and token bookkeeping, never network waits.
        # Connection initialization is serialized separately on the owning loop.
        self._call_lock = RLock()
        self._connect_lock: asyncio.Lock | None = None

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False

    def close(self) -> None:
        with self._call_lock:
            self._close_connection()
            self._stop_loop()

    # ------------------------------------------------------------------
    # Persistent background event loop, same shape as NATSJetStreamAdapter.
    # ------------------------------------------------------------------

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        if self._loop is not None and self._loop.is_running():
            return self._loop

        ready = ThreadingEvent()
        holder: dict[str, asyncio.AbstractEventLoop] = {}

        def _run() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            holder["loop"] = loop
            loop.call_soon(ready.set)
            try:
                loop.run_forever()
            finally:
                pending = asyncio.all_tasks(loop)
                for task in pending:
                    task.cancel()
                loop.run_until_complete(
                    asyncio.gather(*pending, return_exceptions=True)
                )
                loop.run_until_complete(loop.shutdown_asyncgens())
                loop.close()

        thread = Thread(
            target=_run,
            daemon=True,
            name="nats-rpc-client-loop",
        )
        thread.start()
        ready.wait()
        self._loop = holder["loop"]
        self._loop_thread = thread
        return self._loop

    def _run_coro(self, coro, timeout: float | None = None):
        with self._call_lock:
            loop = self._ensure_loop()
            future = asyncio.run_coroutine_threadsafe(coro, loop)
        try:
            return future.result(
                timeout=timeout if timeout is not None else self._timeout_seconds + 1.0
            )
        except FutureTimeoutError:
            # Cancel local waiting, not remote work that may already have committed.
            future.cancel()
            raise

    def _stop_loop(self) -> None:
        loop = self._loop
        thread = self._loop_thread
        self._loop = None
        self._loop_thread = None
        self._connect_lock = None
        if loop is not None:
            loop.call_soon_threadsafe(loop.stop)
        if thread is not None:
            thread.join(timeout=5.0)

    async def _ensure_connection_async(self) -> NATSClient:
        if self._connect_lock is None:
            self._connect_lock = asyncio.Lock()
        async with self._connect_lock:
            if self._nc is not None and not self._nc.is_closed:
                return self._nc
            nc = NATSClient()
            try:
                await nc.connect(
                    self._nats_url,
                    pending_size=0,
                    name=connection_name(
                        rpc_client_role(self._service_identity, type(self))
                    ),
                )
            except BaseException:
                await nc.close()
                raise
            self._nc = nc
            return nc

    def _close_connection(self) -> None:
        nc = self._nc
        self._nc = None
        if nc is not None and self._loop is not None and self._loop.is_running():
            try:
                self._run_coro(nc.close(), timeout=5.0)
            except Exception:  # noqa: BLE001
                # Best-effort close of a connection we're discarding anyway
                # (already stale, or being replaced by a fresh reconnect).
                logger.opt(exception=True).debug(
                    "NatsRPCClient: error closing stale connection"
                )

    # ------------------------------------------------------------------
    # Auth: the credentials renew their token at half its life.
    # ------------------------------------------------------------------

    def _current_token(
        self,
        user: Principal | None = None,
        scope: Sequence[Mapping[str, Any]] | None | _CurrentUser = CURRENT_USER,
        acting: _Acting | _CurrentUser = CURRENT_USER,
    ) -> str:
        """The token of a call: the source's own, or, for a source that carries
        users (``api``, ``engine``) and a call made for one, a delegation that
        names the user and this process as the actor. ``scope``: what limits
        the call (a key's), as the current call's by default; a stream passes
        the one it captured with its user. So is ``acting``: when the actor is
        not first party and holds a delegation for that user (a work agent's
        account for its person, made in process; a module's, as it came in),
        that delegation goes, renewed by the source at half its life, so the
        actor's side still decides over NATS: never widened to the engine's."""
        if isinstance(acting, _CurrentUser):
            acting = self._served_acting()
        if user is not None and acting.token and acting.user_id == user.id:
            return self._renewed(acting.token)
        if acting.agent:
            # Not as the engine, alone or for the person: that would widen it.
            raise PermissionDeniedError(
                message="A work agent's account calls over NATS with its "
                "delegation for its person only"
            )
        if user is None:
            return self._credentials.token_for(None, None, None)
        if isinstance(scope, _CurrentUser):
            scope = current_call_context().scope
        return self._credentials.token_for(user, None, scope)

    def _renewed(self, token: str) -> str:
        renew = getattr(self._credentials, "renew_delegation", None)
        return token if renew is None else str(renew(token))

    # ------------------------------------------------------------------
    # RPC plumbing.
    # ------------------------------------------------------------------

    def _context(self, timeout_seconds: float | None = None) -> common_pb2.CallContext:
        """The call's context; ``timeout_seconds`` as passed to ``_call``.

        The trace and the container are the current call's. Identity
        never travels here: the server reads it from the headers (``_call``).
        """
        current = current_call_context()
        return common_pb2.CallContext(
            trace_id=current.trace_id or str(uuid.uuid4()),
            timeout_ms=int(self._deadline(timeout_seconds) * 1000),
            container=current.container or "",
        )

    def _served_user(self) -> Principal | None:
        """The user the current call acts for, read when the call is made, in
        the caller's thread. Whether it travels is the credentials' decision:
        only a source allowed to carry users (``api``, ``engine``) sends a
        delegation; any other identity calls as itself."""
        return current_call_context().user

    def _served_scope(self) -> Sequence[Mapping[str, Any]] | None:
        """The limit of the current call (a scoped key's), read with the user."""
        return current_call_context().scope

    def _served_acting(self) -> _Acting:
        """Who acts in the current call (``_Acting``), read with the user."""
        return _Acting(current_call_context())

    def _deadline(self, timeout_seconds: float | None) -> float:
        return self._timeout_seconds if timeout_seconds is None else timeout_seconds

    def _call(
        self,
        subject: str,
        request: Message,
        response_cls: type[_ResponseT],
        *,
        transfer: TransferTrace | None = None,
        timeout_seconds: float | None = None,
        user: Principal | None | _CurrentUser = CURRENT_USER,
        scope: Sequence[Mapping[str, Any]] | None | _CurrentUser = CURRENT_USER,
        acting: _Acting | _CurrentUser = CURRENT_USER,
        retry_no_responders: bool = True,
    ) -> _ResponseT:
        """One request/reply. ``timeout_seconds`` replaces the client's default
        deadline for this call only (a long operation); overflow chunks keep
        the default, each being small. ``user``: the user the call acts for,
        captured once for a whole stream; by default the current call's. So is
        ``scope``, the limit that travels with it, and ``acting``, who acts
        (``_current_token``). ``retry_no_responders``
        False raises ``NoRespondersError`` at once instead of waiting out an
        engine handover: for a probe whose subject an older engine lacks."""
        payload = request.SerializeToString()
        if isinstance(user, _CurrentUser):
            user = self._served_user()
        token = self._current_token(user, scope, acting)
        call_headers = {self._auth_header: token}
        headers = dict(call_headers)
        # The span starts in the calling thread, whose context holds the parent
        # (e.g. a request handler); the trace travels in the headers.
        with client_span(
            subject, headers, size=len(payload), transfer=transfer
        ) as span:
            if transfer is not None:  # a transfer's own chunk: always small
                # Only the open goes to the serving engine's queue group; the
                # session's later calls belong to the engine that opened it.
                return self._rpc_parse(
                    self._rpc_request(
                        subject,
                        payload,
                        headers,
                        retry_no_responders=no_responders.transfer_open(subject),
                    ),
                    response_cls,
                    transfer,
                )
            headers[overflow.ACCEPT_HEADER] = "1"
            trace = TransferTrace(span)
            chunk = self._chunk_call(call_headers, request, trace)
            upload = None
            try:
                try:
                    msg = self._rpc_request(
                        subject,
                        payload,
                        headers,
                        retry_no_responders=retry_no_responders,
                        timeout_seconds=timeout_seconds,
                    )
                except NatsRPCPayloadTooLargeError as exc:
                    if not exc.unsent:
                        raise
                    upload = self._run_coro(
                        self._upload_async(chunk, payload, exc),
                        timeout=self._overflow_timeout(len(payload)),
                    )
                    msg = self._rpc_request(
                        subject,
                        b"",
                        {**headers, overflow.REQUEST_HEADER: upload},
                        timeout_seconds=timeout_seconds,
                    )
                reply_headers = msg.headers or {}
                if overflow.REPLY_HEADER in reply_headers and not (
                    ERROR_HEADER in reply_headers or ERROR_CODE_HEADER in reply_headers
                ):
                    record_reply(len(msg.data or b""))
                    data = self._run_coro(
                        self._download_async(chunk, reply_headers),
                        timeout=self._overflow_timeout(_announced_size(reply_headers)),
                    )
                    msg = _Reply(data, None)
                return self._rpc_parse(msg, response_cls, None)
            finally:
                if upload is not None:
                    self._close_overflow(chunk, upload)
                record_overflow(trace)

    def _rpc_request(
        self,
        subject: str,
        payload: bytes,
        headers: dict[str, str],
        *,
        retry_no_responders: bool = True,
        timeout_seconds: float | None = None,
    ) -> Any:
        deadline = self._deadline(timeout_seconds)
        return self._run_coro(
            asyncio.wait_for(
                self._do_request_async(
                    subject,
                    payload,
                    headers,
                    retry_no_responders=retry_no_responders,
                    timeout_seconds=deadline,
                ),
                timeout=deadline,
            ),
            timeout=deadline + 1.0,
        )

    @staticmethod
    def _rpc_parse(
        msg: Any, response_cls: type[_ResponseT], transfer: TransferTrace | None
    ) -> _ResponseT:
        record_reply(len(msg.data or b""), transfer=transfer)
        reply_headers = msg.headers or {}
        if ERROR_HEADER in reply_headers or ERROR_CODE_HEADER in reply_headers:
            code = reply_headers.get(ERROR_CODE_HEADER, "UNKNOWN")
            record_error(code)
            raise NatsRPCError(
                code, reply_headers.get(ERROR_HEADER, "remote service error")
            )

        response = response_cls()
        response.ParseFromString(msg.data)
        if response.HasField("error"):
            error = _call_error(response)
            record_error(error.code, error.message)
            if error.code == "PAYLOAD_TOO_LARGE":
                raise NatsRPCPayloadTooLargeError(error.message)
        return response

    # ------------------------------------------------------------------
    # Overflow: payloads above the broker limit travel as transfer frames
    # (naas_abi_sdk.overflow).
    # ------------------------------------------------------------------

    def _chunk_envelope(self, request: Message) -> common_pb2.CallContext:
        """The overflow chunks' ``context``: the call's own trace and container."""
        envelope = self._context()
        sent = request_envelope(request)
        if sent is not None:
            envelope.trace_id = sent.trace_id or envelope.trace_id
            envelope.container = sent.container or envelope.container
        return envelope

    def _chunk_call(
        self,
        call_headers: dict[str, str],
        call_request: Message,
        trace: TransferTrace,
    ) -> overflow.Call:
        """One overflow exchange, counted on the call's span (``trace``), sent
        as the call it belongs to: its token, its user, its trace and container.
        The envelope is built on the first chunk: most calls never overflow."""
        envelopes: list[common_pb2.CallContext] = []

        async def call(subject: str, request: Any, response_cls: Any) -> Any:
            if not envelopes:
                envelopes.append(self._chunk_envelope(call_request))
            request.context.CopyFrom(envelopes[0])
            payload = request.SerializeToString()
            headers = dict(call_headers)
            with client_span(subject, headers, size=len(payload), transfer=trace):
                msg = await asyncio.wait_for(
                    self._do_request_async(
                        subject, payload, headers, retry_no_responders=False
                    ),
                    timeout=self._timeout_seconds,
                )
            record_reply(len(msg.data or b""), transfer=trace)
            response = response_cls.FromString(msg.data)
            if response.HasField("error"):
                raise NatsRPCError(response.error.code, response.error.message)
            return response

        return call

    def _overflow_timeout(self, size: int) -> float:
        # Each exchange has its own deadline; this only bounds the sync wait.
        return self._timeout_seconds * (size // overflow.MIN_CHUNK_BYTES + 4)

    async def _upload_async(
        self,
        chunk: overflow.Call,
        payload: bytes,
        refused: NatsRPCPayloadTooLargeError,
    ) -> str:
        nc = await self._ensure_connection_async()
        limit = nc.max_payload
        if not overflow.possible(limit):
            raise refused
        try:
            return await overflow.upload(
                chunk, payload, chunk_bytes=overflow.chunk_size(limit)
            )
        except NoRespondersError:  # an engine without overflow
            raise refused from None
        except overflow.OverflowRefused as exc:
            raise NatsRPCPayloadTooLargeError(str(exc)) from exc

    async def _download_async(self, chunk: overflow.Call, reply_headers: Any) -> bytes:
        transfer_id = reply_headers[overflow.REPLY_HEADER]
        try:
            size = int(reply_headers.get(overflow.SIZE_HEADER, ""))
        except ValueError:
            await overflow.close(chunk, transfer_id)
            raise NatsRPCError(
                "INTERNAL", "Overflowed reply without a valid size"
            ) from None
        try:
            return await overflow.download(chunk, transfer_id, size)
        except overflow.OverflowRefused as exc:
            if exc.code == "PAYLOAD_TOO_LARGE":
                raise NatsRPCPayloadTooLargeError(str(exc)) from exc
            raise NatsRPCError(exc.code, str(exc)) from exc

    # ------------------------------------------------------------------
    # Streamed reads: a domain's transfer/v1 stream, read as the caller
    # iterates.
    # ------------------------------------------------------------------

    @contextmanager
    def _transfer_stream(
        self,
        prefix: str,
        operation: str,
        metadata: bytes,
        raise_error: Callable[[Any], None],
        upload: Iterable[bytes] | None = None,
        timeout_seconds: float | None = None,
        stop: Callable[[], bool] | None = None,
    ) -> Iterator[Iterator[bytes] | None]:
        """Yield the frames of one stream, or ``None`` when no host answers the
        open (an engine without it: use the unary call). ``upload`` is sent
        first, read lazily in negotiated chunks, then the stream starts.
        ``raise_error`` raises the domain's exception for an error reply.
        ``timeout_seconds`` bounds the whole stream with ``TimeoutError``
        (``None``: each exchange has the client's deadline, the stream none).
        ``stop``: asked between reads (each at most about half a second); true
        ends the frames, so a reader in another thread can leave a stream that
        sends nothing for a long time.
        Leaving closes the session, which discards an unfinished upload."""
        deadline = (
            None if timeout_seconds is None else time.monotonic() + timeout_seconds
        )
        # One span for the whole stream (totals as attributes), not one per frame.
        with transfer_span(prefix, operation) as trace:
            nc = self._run_coro(self._ensure_connection_async())
            # One trace, one user and one actor for the whole stream, captured
            # here: frames may be read from another thread, or after the
            # caller's context (which would drop a work agent's delegation and
            # send the engine's for the person, wider).
            envelope = self._context()
            served = self._served_user()
            limit = self._served_scope()
            acting = self._served_acting()

            def exchange(request: Any, response_cls: Any) -> Any:
                name = type(request).__name__.removesuffix("Request").lower()
                request.context.CopyFrom(envelope)
                response = self._call(
                    transfer_subject(prefix, name, getattr(request, "id", "")),
                    request,
                    response_cls,
                    transfer=trace,
                    user=served,
                    scope=limit,
                    acting=acting,
                )
                if response.HasField("error"):
                    raise_error(response.error)
                return response

            try:
                opened = exchange(
                    transfer_pb.OpenRequest(
                        operation=operation,
                        metadata=metadata,
                        chunk_bytes=min(1024 * 1024, nc.max_payload // 2),
                    ),
                    transfer_pb.OpenResponse,
                )
            except NoRespondersError:
                yield None
                return
            try:
                for sequence, chunk in enumerate(
                    upload_chunks(upload or (), opened.chunk_bytes)
                ):
                    _check_deadline(deadline)
                    exchange(
                        transfer_pb.WriteRequest(
                            id=opened.id, sequence=sequence, data=chunk
                        ),
                        transfer_pb.WriteResponse,
                    )
                exchange(
                    transfer_pb.StartRequest(id=opened.id), transfer_pb.StartResponse
                )
                yield _stream_frames(exchange, opened.id, deadline, stop)
            finally:
                try:
                    exchange(
                        transfer_pb.CloseRequest(id=opened.id),
                        transfer_pb.CloseResponse,
                    )
                except Exception as exc:  # noqa: BLE001 - idle expiry releases it
                    logger.warning(f"Stream cleanup failed: {type(exc).__name__}")

    def _close_overflow(self, chunk: overflow.Call, transfer_id: str) -> None:
        try:
            self._run_coro(
                overflow.close(chunk, transfer_id),
                timeout=self._timeout_seconds + 1.0,
            )
        except Exception:  # noqa: BLE001 - idle expiry releases it
            logger.opt(exception=True).warning("Could not close an overflow upload")

    async def _do_request_async(
        self,
        subject: str,
        payload: bytes,
        headers: dict[str, str],
        *,
        retry_no_responders: bool = True,
        timeout_seconds: float | None = None,
    ):
        nc = await self._ensure_connection_async()
        # nats-py's publish check only counts the body; the broker counts the
        # header block too, so check both before sending.
        limit = nc.max_payload
        if message_size(payload, headers) > limit:
            raise NatsRPCPayloadTooLargeError(
                f"Request exceeds {limit} bytes including headers; "
                "use streaming or a storage reference.",
                unsent=True,
            )
        try:
            # During an engine handover nobody may be subscribed for a moment;
            # an undelivered request is safe to send again (no_responders).
            return await no_responders.request(
                nc,
                subject,
                payload,
                headers=headers,
                timeout=self._deadline(timeout_seconds),
                retry_seconds=no_responders.RETRY_SECONDS if retry_no_responders else 0,
            )
        except MaxPayloadError as exc:
            raise NatsRPCPayloadTooLargeError(
                "Request exceeds the server payload limit; use streaming or a storage reference.",
                unsent=True,
            ) from exc

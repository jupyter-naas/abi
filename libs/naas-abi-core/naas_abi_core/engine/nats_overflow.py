"""Engine side of RPC overflow: payloads above the broker limit.

One ``OverflowHost`` per process, on ``abi.rpc.overflow``, started with the NATS
primaries. ``respond_protobuf`` parks a reply that does not fit (``park``);
``request_payload`` reads a request the client uploaded first (``fetch``). The
client side and the headers are in ``naas_abi_sdk.overflow``.
"""

from __future__ import annotations

import asyncio
import io
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from naas_abi_core.engine.nats_auth import (
    HOST_AUDIENCE_PREFIX,
    NATS_AUDIENCE,
    InvalidServiceTokenError,
    TokenClaims,
    TokenVerifier,
    host_audience,
    is_host_audience,
)
from naas_abi_core.engine.nats_identity import caller_context
from naas_abi_core.engine.nats_transfer import (
    CALLER_SHARE,
    TransferError,
    TransferHost,
    TransferSession,
    stream_thread,
)
from naas_abi_sdk import overflow
from naas_abi_sdk.telemetry import serve_transfer
from naas_abi_sdk.transfer import Transfer
from nats.errors import NoRespondersError

AUTH_HEADER = "Nats-Auth-Token"
_TRACE_HEADERS = ("traceparent", "tracestate")
_FETCH_TIMEOUT_SECONDS = 10.0


@dataclass
class _ParkedSession(TransferSession):
    parked: int = 0


class _OwnHostOnly(TokenVerifier):
    """``inner``, taking a host token (``abi:host:<sa>``) only when this
    engine is the host it names (``own_host``: its account's subject token).

    Only the engine presents host tokens here: those its own hosts received,
    for the callers they serve (parked replies, uploads it reads). A host token
    is its caller's identity, readable by the host it was sent to: presented
    by anyone else (a module host that read one), it is refused, as discovery
    refuses a token from any host but the one it names."""

    def __init__(
        self, inner: TokenVerifier, own_host: Callable[[], str | None]
    ) -> None:
        self._inner, self._own_host = inner, own_host

    def verify(self, token: str, *, at: float | None = None) -> TokenClaims:
        claims = self._inner.verify(token, at=at)
        if is_host_audience(claims.audience):
            own = self._own_host()
            if own is None or claims.audience != host_audience(own):
                raise InvalidServiceTokenError(
                    "a host token is taken from the engine's own host only"
                )
        return claims

    def for_audiences(
        self, audiences: Iterable[str], prefixes: Iterable[str] = ()
    ) -> TokenVerifier:
        return _OwnHostOnly(
            self._inner.for_audiences(audiences, prefixes), self._own_host
        )


async def _echo(operation: str, metadata: bytes, source: Any):
    """Serve the stored bytes back: a parked reply, or an upload to its service."""
    if source is None:
        return
    while True:
        data = await stream_thread(source.read, overflow.CHUNK_BYTES)
        if not data:
            return
        yield data


class OverflowHost(TransferHost):
    def __init__(
        self,
        verifier: TokenVerifier,
        *,
        max_value_bytes: int = overflow.MAX_VALUE_BYTES,
        max_parked_bytes: int = 1024 * 1024 * 1024,
        max_buffered_upload_bytes: int = 1024 * 1024 * 1024,
        chunk_bytes: int = overflow.CHUNK_BYTES,
        idle_seconds: float = 60.0,
        max_sessions: int = 64,
        max_caller_sessions: int | None = None,
        own_host: Callable[[], str | None] = lambda: None,
    ) -> None:
        """``own_host``: the subject token of the engine's account (the host
        of the engine's own module endpoints), None while unknown."""
        # An upload or a parked reply belongs to the caller (its identity binds
        # the session); the engine reading or parking one for a caller of its
        # own hosts presents the caller's host token (``abi:host:<engine>``),
        # the caller itself its own ``abi:nats`` one.
        verifier = _OwnHostOnly(
            verifier.for_audiences((NATS_AUDIENCE,), prefixes=(HOST_AUDIENCE_PREFIX,)),
            own_host,
        )
        super().__init__(
            overflow.PREFIX,
            verifier,
            _echo,
            operations=(overflow.UPLOAD_OPERATION,),
            # The upload is the request itself: its RPC authorizes it.
            uploads=(overflow.UPLOAD_OPERATION,),
            chunk_bytes=chunk_bytes,
            idle_seconds=idle_seconds,
            max_sessions=max_sessions,
            max_caller_sessions=max_caller_sessions,
            max_upload_bytes=max_value_bytes,
            max_buffered_upload_bytes=max_buffered_upload_bytes,
        )
        self.max_value_bytes = max_value_bytes
        self.max_parked_bytes = max_parked_bytes
        # A caller's share of the parked replies: at least one whole value.
        self.max_caller_parked_bytes = max(
            max_value_bytes, max_parked_bytes // CALLER_SHARE
        )
        self.parked_bytes = 0
        self._nc: Any = None

    async def start(self, nc: Any) -> None:
        await super().start(nc)
        self._nc = nc

    async def stop(self) -> None:
        uninstall(self)
        await super().stop()

    def accepts(self, size: int) -> bool:
        return size <= self.max_value_bytes

    async def park(self, headers: Mapping[str, str], data: bytes) -> str:
        """Hold a reply for the request's caller; return its transfer id."""
        context = caller_context(headers, self.verifier)
        caller = context.principal.id
        if len(data) > self.max_value_bytes:
            raise TransferError(
                "PAYLOAD_TOO_LARGE", "Reply exceeds the overflow value limit"
            )
        if self.parked_bytes + len(data) > self.max_parked_bytes:
            raise TransferError("RESOURCE_EXHAUSTED", "Overflow reply budget exhausted")
        held = sum(getattr(s, "parked", 0) for s in self._of_caller(context))
        if held + len(data) > self.max_caller_parked_bytes:
            raise TransferError(
                "RESOURCE_EXHAUSTED", "Overflow reply budget of this caller exhausted"
            )
        # A parked reply counts against the caller it is parked for.
        self._admit(context)
        key = f"{self.owner}:{uuid4().hex}"
        trace = serve_transfer(
            self.prefix, "reply", dict(headers), attributes={"abi.caller": caller}
        )
        session = _ParkedSession(
            caller,
            "reply",
            b"",
            self.chunk_bytes,
            source=io.BytesIO(data),
            touched=asyncio.get_running_loop().time(),
            trace=trace,
            parked=len(data),
            context=context,
        )
        self.parked_bytes += len(data)
        self.sessions[key] = session
        session.task = asyncio.create_task(self._produce(session))
        return key

    async def _retire(self, session: TransferSession) -> None:
        try:
            await super()._retire(session)
        finally:
            self.parked_bytes -= getattr(session, "parked", 0)

    async def fetch(self, transfer_id: str, headers: Mapping[str, str]) -> bytes:
        """Read an uploaded request with the caller's token, then release it.

        The upload may be owned by another replica: the call reached this one
        through a queue group. The caller's token keeps the session binding.
        """
        forwarded = {AUTH_HEADER: headers.get(AUTH_HEADER, "")}
        # The caller's user is in its token (a delegation): the upload belongs
        # to the actor and its user.
        forwarded.update({k: headers[k] for k in _TRACE_HEADERS if k in headers})

        async def call(subject: str, request: Any, response_type: Any) -> Any:
            request.context.timeout_ms = int(_FETCH_TIMEOUT_SECONDS * 1000)
            try:
                reply = await self._nc.request(
                    subject,
                    request.SerializeToString(),
                    headers=forwarded,
                    timeout=_FETCH_TIMEOUT_SECONDS,
                )
            except NoRespondersError as exc:
                raise TransferError(
                    "NOT_FOUND", "The overflow upload's owner is gone"
                ) from exc
            response = response_type.FromString(reply.data)
            if response.HasField("error"):
                raise TransferError(response.error.code, response.error.message)
            return response

        if self._nc is None:
            raise TransferError("UNAVAILABLE", "Overflow host is not started")
        transfer = Transfer(call, self.prefix, transfer_id, 0)
        try:
            await transfer.start()
            data = bytearray()
            async for fragment, _ in transfer.fragments():
                data.extend(fragment)
                if len(data) > self.max_value_bytes:
                    raise TransferError(
                        "PAYLOAD_TOO_LARGE", "Request exceeds the overflow value limit"
                    )
            return bytes(data)
        finally:
            await overflow.close(call, transfer_id)


_current: OverflowHost | None = None


def install(host: OverflowHost) -> None:
    """Make ``host`` this process's overflow host (the engine's NATS loader)."""
    global _current
    _current = host


def uninstall(host: OverflowHost) -> None:
    global _current
    if _current is host:
        _current = None


def current() -> OverflowHost | None:
    return _current

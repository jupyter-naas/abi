"""Serves a module's web apps on instance-addressed NATS subjects.

Nexus forwards each browser request as an ``abi.app.v1.HttpRequest`` and
returns the ``HttpResponse``. This
host authorizes the caller through discovery, then answers with a file of the
app's folder or, for any other path, the app's ASGI application, called in
process: no HTTP server, no port.

Bodies stream (naas_abi_sdk.app_streams): a large upload reaches the app's
``receive()`` chunk by chunk as the app reads it, and a large, chunked or
endless response (a download, server-sent events) leaves as the app sends it.

WebSockets: Nexus sends an ``abi.app.v1.WebSocketOpen`` on the app's ``.ws``
subject, and this host calls the ASGI app with a ``websocket`` scope. The
answer (``WebSocketAccepted``) goes once the app accepts or refuses the
socket; then the frames move as pulled batches (naas_abi_sdk.app_frames).
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import mimetypes
import re
import time
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any

from naas_abi_proto.app.v1 import app_pb2 as pb
from naas_abi_proto.discovery.v1 import discovery_pb2 as discovery_pb
from nats.errors import Error as NATSError
from nats.errors import MaxPayloadError

from naas_abi_sdk import app_frames, overflow
from naas_abi_sdk.agent_host import _token_expiry
from naas_abi_sdk.app_frames import (
    ABNORMAL,
    GOING_AWAY,
    INTERNAL_ERROR,
    MAX_MESSAGE_BYTES,
    NORMAL,
    RESTART,
    TOO_LARGE,
    FrameReader,
    FrameSource,
    PeerGone,
    Received,
)
from naas_abi_sdk.app_streams import (
    INLINE_BYTES,
    BodySource,
    BodyTooLarge,
    ReaderGone,
    chunk_bytes,
    pull_body,
)
from naas_abi_sdk.apps import AppDescriptor
from naas_abi_sdk.broker_flush import flush_to_broker
from naas_abi_sdk.concurrency import DEFAULT_LIMIT, ConcurrentCalls
from naas_abi_sdk.drives import NEXUS_PRINCIPAL, drive_facts
from naas_abi_sdk.messages import is_stream_inbox, reply, reply_allowed
from naas_abi_sdk.transport import RPCError

logger = logging.getLogger(__name__)

# Largest inline request body accepted; Nexus streams anything above
# app_streams.INLINE_BYTES.
MAX_INLINE_REQUEST_BODY = 1024 * 1024
MAX_REQUEST_BYTES = MAX_INLINE_REQUEST_BODY + 64 * 1024
# An app that neither reads its body nor answers for this long is stopped (504).
IDLE_SECONDS = 60.0
# Responses streaming at once (downloads, server-sent events) in this process.
MAX_STREAMS = 256
# Uploads streaming into this process's apps at once. They go as fast as the
# browser sends, so they have slots of their own and never hold the slots of
# other requests; one more is refused at once (Nexus tries another instance).
MAX_UPLOADS = 16
# When the host closes, a response still streaming ends with an error, which
# its reader has this long to take.
CLOSE_SECONDS = 3.0
# While the host drains, a response stream whose app sent nothing for this long
# ends with an error: an idle stream (server-sent events, a long poll) never
# ends by itself. Server-sent events end at once.
DRAIN_IDLE_SECONDS = 1.0
AUTHORIZATION_SECONDS = 5.0
MAX_AUTHORIZATIONS = 1024
# The browser assets Nexus serves for in-engine apps.
STATIC_SUFFIXES = frozenset(
    {
        ".css", ".gif", ".html", ".ico", ".jpeg", ".jpg", ".js", ".json",
        ".mjs", ".png", ".svg", ".webp", ".woff", ".woff2",
    }
)  # fmt: skip
# Connection-level headers never cross the hop (RFC 9110 section 7.6.1).
HOP_BY_HOP = frozenset(
    {
        "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
        "te", "trailer", "transfer-encoding", "upgrade", "content-length",
    }
)  # fmt: skip
# A response's Content-Length crosses: Nexus sends it, so a reader can tell a
# streamed body that ended early from a whole one.
RESPONSE_HOP_BY_HOP = HOP_BY_HOP - {"content-length"}
# WebSockets open at once in this process: one more is refused
# (MODULE_UNAVAILABLE), so that Nexus tries another instance.
MAX_SOCKETS = 256
# The handshake's headers the app may not set: the server's own.
_SOCKET_HEADERS_NOT_RETURNED = ("sec-websocket-",)

ASGIApp = Callable[[dict, Callable[[], Awaitable[dict]], Callable[[dict], Awaitable[None]]], Awaitable[None]]  # fmt: skip


def app_subject(project: str, service_account: str, instance_id: str, name: str) -> str:
    return f"abi.mod.{project}.{service_account or '-'}.{instance_id}.app.{name}.http"


def socket_subject(
    project: str, service_account: str, instance_id: str, name: str
) -> str:
    """Where Nexus opens a WebSocket to an app (``WebSocketOpen``)."""
    return f"abi.mod.{project}.{service_account or '-'}.{instance_id}.app.{name}.ws"


async def open_socket(
    transport: Any,
    project: str,
    instance_id: str,
    request: pb.WebSocketOpen,
    *,
    service_account: str,
) -> pb.WebSocketAccepted:
    """Open a WebSocket to the app ``request.app`` of one module instance
    (what Nexus does for each browser handshake). The answer comes once the
    app accepts or refuses it; RPCError on an error reply. A module whose
    SDK has no WebSocket support has no subscriber (NoRespondersError)."""
    return await transport.call(
        socket_subject(project, service_account, instance_id, request.app),
        request,
        pb.WebSocketAccepted,
    )


async def call_app(
    transport: Any,
    project: str,
    instance_id: str,
    request: pb.HttpRequest,
    *,
    service_account: str,
) -> pb.HttpResponse:
    """Send ``request`` to the app ``request.app`` of one module instance
    (what Nexus does for each browser request); RPCError on an error reply.
    The reply comes once the app starts its response: give ``transport`` a
    timeout above the longest upload (the module stops an idle app itself)."""
    return await transport.call(
        app_subject(project, service_account, instance_id, request.app),
        request,
        pb.HttpResponse,
    )


@dataclass(frozen=True)
class Caller:
    """A request's verified caller, as discovery answered it."""

    user_id: str = ""
    principal_id: str = ""
    principal_kind: str = ""
    principal_name: str = ""


@dataclass
class _Answer:
    status: int
    headers: list[tuple[str, str]] = field(default_factory=list)
    body: bytes = b""
    # The body follows from this source instead (HttpResponse.body_follows).
    stream: BodySource | None = None


def _text(status: int, message: str) -> _Answer:
    return _Answer(status, [("content-type", "text/plain")], message.encode())


# A host's account as discovery records it (its subject token): the account's own
# ULID, whose principal id is ``sa_<ULID>`` (``call_context.delegation_context``).
_OWN_ACCOUNT = re.compile(r"[0-9A-Za-z]{26}")


def _is_nexus(caller: Caller, own: str) -> bool:
    """Whether the verified actor speaks for Nexus: its service account ``api``, or a
    delegation for a user naming this host's own account (``own``: its subject token)
    as the actor. Nexus calls a module's app for a signed-in user with the latter: IAM's
    token exchange names the module whose host the delegation is addressed to, and only
    a first-party identity (``api``, the engine) exchanges one for another account;
    discovery checks it is addressed to this host. Another module's delegation, or this
    account acting for no one, does not."""
    if (caller.principal_kind, caller.principal_name) == NEXUS_PRINCIPAL:
        return True
    return bool(
        caller.user_id
        and caller.principal_kind == "service_account"
        and _OWN_ACCOUNT.fullmatch(own or "")
        and caller.principal_id == f"sa_{own}"
    )


def _header(request: pb.HttpRequest | pb.WebSocketOpen, name: str) -> str:
    return next((h.value for h in request.headers if h.name.lower() == name), "")


def _asgi_headers(
    request: pb.HttpRequest | pb.WebSocketOpen,
) -> list[tuple[bytes, bytes]]:
    """The request's headers as ASGI wants them: latin-1 bytes, as HTTP has them."""
    try:
        return [
            (h.name.lower().encode("latin-1"), h.value.encode("latin-1"))
            for h in request.headers
            if h.name.lower() not in HOP_BY_HOP
        ]
    except UnicodeEncodeError:
        raise RPCError("INVALID_ARGUMENT", "A header is not latin-1 text") from None


def _is_upload(msg: Any) -> bool:
    """A request whose body follows: it waits on its sender as long as it lasts."""
    if len(msg.data) > MAX_REQUEST_BYTES:
        return False
    try:
        return pb.HttpRequest.FromString(msg.data).body_follows
    except Exception:  # noqa: BLE001 - _handle answers a malformed request
        return False


def _abi_block(request: pb.HttpRequest | pb.WebSocketOpen) -> dict:
    """Who asked, as discovery verified it: ``scope["abi"]["user_id"]`` and
    ``scope["abi"]["principal"]``; the container the user opened the app from,
    the container its calls are made in (its name, empty without a verified
    user), and the Nexus workspace id of earlier hosts, kept for the apps that
    read it. The same for a request and a WebSocket."""
    return {
        "user_id": request.user_id,
        "container": request.context.container,
        "workspace_id": request.workspace_id,
        # The actor, as discovery verified it: who holds the credential,
        # which a service may have used to act for the user above.
        "principal": {
            "id": request.principal_id,
            "kind": request.principal_kind,
            "name": request.principal_name,
        },
    }


class _AppFailed(Exception):
    """The app raised before it answered: never retried elsewhere, since it ran."""


class SocketClosed(OSError):
    """``send`` on a WebSocket that is closed, or whose peer is gone. An
    ``OSError``, as servers raise it: Starlette turns it into
    ``WebSocketDisconnect(1006)``."""


async def _drain_subscription(subscription: Any) -> None:
    """Drain, or at least unsubscribe; nats-py raises when the connection is
    closed or draining, or the subscription already gone."""
    try:
        await subscription.drain()
    except NATSError:
        with contextlib.suppress(NATSError):
            await subscription.unsubscribe()


class AppHost:
    def __init__(
        self,
        session: Any,
        apps: dict[str, tuple[AppDescriptor, ASGIApp | None]],
        *,
        max_concurrency: int = DEFAULT_LIMIT,
        max_uploads: int = MAX_UPLOADS,
        idle_seconds: float = IDLE_SECONDS,
        max_sockets: int = MAX_SOCKETS,
        max_message_bytes: int = MAX_MESSAGE_BYTES,
    ) -> None:
        self.session, self.apps = session, apps
        self.subscriptions: list[Any] = []
        self.closing = False
        self.idle_seconds = idle_seconds
        self.max_sockets = max_sockets
        # The largest WebSocket message, both ways: a larger one closes the
        # socket with 1009.
        self.max_message_bytes = max_message_bytes
        # WebSockets opening or open: each holds a slot until its app returns.
        self._sockets: set[_Socket] = set()
        self._socket_tasks: set[asyncio.Task] = set()
        self.calls = ConcurrentCalls(max_concurrency)
        self.uploads = ConcurrentCalls(max_uploads)
        # (token, app) -> (reuse until, the verified caller)
        self._authorized: dict[tuple[str, str], tuple[float, Caller]] = {}
        # One discovery call per token and app at a time; the others wait for it.
        self._authorizing: dict[tuple[str, str], asyncio.Future[Caller]] = {}
        self._etags: dict[Path, tuple[float, int, str]] = {}
        self._lifespans: list[_Lifespan] = []
        # What each app's lifespan put in its state (ASGI lifespan "state").
        self._states: dict[str, dict] = {}
        # Requests whose app still runs: reading an upload, or streaming its answer.
        self._streams: set[asyncio.Task] = set()
        # Response bodies not over yet, lingering ones included.
        self._sources: set[BodySource] = set()
        # ASGI calls whose response streams: a drain ends the idle ones.
        self._responding: set[_AsgiCall] = set()

    async def start(self) -> None:
        try:
            for descriptor, asgi in self.apps.values():
                if asgi is not None:
                    lifespan = _Lifespan(asgi, descriptor.name)
                    self._states[descriptor.name] = lifespan.state
                    await lifespan.startup()
                    self._lifespans.append(lifespan)
            nc = await self._nc()
            address = (
                self.session.client.project,
                self.session.service_account,
                self.session.instance_id,
            )
            for name, (_, asgi) in self.apps.items():
                self.subscriptions.append(
                    await nc.subscribe(
                        app_subject(*address, name), cb=self._receiver(name)
                    )
                )
                if asgi is not None:  # only an ASGI app has WebSocket routes
                    self.subscriptions.append(
                        await nc.subscribe(
                            socket_subject(*address, name),
                            cb=self._socket_receiver(name),
                        )
                    )
            await flush_to_broker(nc)
        except BaseException:
            await self.close()
            raise

    async def drain(self, timeout: float) -> None:
        """Stop taking requests and let those in progress finish, for up to
        ``timeout`` seconds in all.

        A request arriving now finds no responder, and Nexus sends it to
        another instance; one cut off mid-call would wait out its timeout
        (504). A response still streaming may finish, unless it is idle
        (DRAIN_IDLE_SECONDS) or server-sent events: those end with an error,
        and their readers reconnect to another instance. Open WebSockets
        close with 1012 (service restart): the browser opens them again, on
        another instance. close() cancels whatever is still running
        afterwards. A NATS connection already closed or draining does not stop
        the shutdown.
        """
        self.closing = True
        self._end_idle_streams()
        for socket in list(self._sockets):
            socket.end(RESTART, "The module is restarting")
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout

        def remaining() -> float:
            return max(0.0, deadline - loop.time())

        subscriptions, self.subscriptions = self.subscriptions, []
        steps = [
            asyncio.ensure_future(
                asyncio.gather(*(_drain_subscription(s) for s in subscriptions))
            ),
            asyncio.ensure_future(
                asyncio.gather(self.calls.idle(), self.uploads.idle())
            ),
        ]
        try:
            for step in steps:
                await asyncio.wait({step}, timeout=remaining())
        finally:
            for step in steps:
                step.cancel()
            await asyncio.gather(*steps, return_exceptions=True)
        # Answered, but still reading an upload or streaming the response.
        while self._streams and remaining() > 0:
            self._end_idle_streams()
            await asyncio.wait(
                set(self._streams), timeout=min(remaining(), DRAIN_IDLE_SECONDS / 4)
            )
        # The sockets' apps end, and Nexus takes their close.
        if self._socket_tasks and remaining() > 0:
            await asyncio.wait(set(self._socket_tasks), timeout=remaining())

    def _end_idle_streams(self) -> None:
        """End, with an error, the streamed responses a drain need not wait
        for: server-sent events, and those whose app went quiet. A response
        whose body ended is never cut: its app may still run a background
        task (Starlette runs it after the body), which the drain waits for."""
        now = asyncio.get_running_loop().time()
        for call in list(self._responding):
            if call.body_ended or (
                call.source is not None and call.source.done.is_set()
            ):
                self._responding.discard(call)
            elif call.event_stream or (
                not call.sending and now - call.activity >= DRAIN_IDLE_SECONDS
            ):
                self._responding.discard(call)
                if call.source is not None:
                    call.source.abort("MODULE_UNAVAILABLE", "The module is stopping")
                if call.task is not None:
                    call.task.cancel()

    async def close(self) -> None:
        """Stop serving. A response still streaming (a download, server-sent
        events) ends with an error its reader sees, not a clean end, and the
        host waits CLOSE_SECONDS at most for the readers to take it. An open
        WebSocket closes with 1001 (going away)."""
        self.closing = True
        for subscription in self.subscriptions:
            with contextlib.suppress(Exception):
                await subscription.unsubscribe()
        self.subscriptions.clear()
        for socket in list(self._sockets):
            socket.end(GOING_AWAY, "The module stopped")
        await self.calls.cancel()
        await self.uploads.cancel()
        if self._socket_tasks:
            await asyncio.wait(set(self._socket_tasks), timeout=CLOSE_SECONDS + 1)
        for task in list(self._socket_tasks):
            task.cancel()
        if self._socket_tasks:
            await asyncio.wait(set(self._socket_tasks), timeout=1)
        for source in list(self._sources):
            source.abort("MODULE_UNAVAILABLE", "The module stopped")
        for task in list(self._streams):
            task.cancel()
        if self._streams:
            await asyncio.wait(set(self._streams), timeout=CLOSE_SECONDS + 1)
        for source in list(self._sources):
            await source.close()
        self._sources.clear()
        for lifespan in reversed(self._lifespans):
            await lifespan.shutdown()
        self._lifespans.clear()

    async def _nc(self) -> Any:
        return await self.session.client.transport.connect()

    async def _fits_inline(
        self, size: int, headers: Iterable[tuple[str, str]] = ()
    ) -> bool:
        """Whether a body of ``size`` bytes is answered inline: up to
        INLINE_BYTES, and fitting one broker message with its headers and
        envelope. Else it streams (a stream's first message holds only the
        headers)."""
        if size > INLINE_BYTES:
            return False
        total = size + sum(len(k) + len(v) + 8 for k, v in headers)
        if total <= chunk_bytes(0):  # the smallest chunk fits any broker
            return True
        nc = await self._nc()
        return total <= chunk_bytes(getattr(nc, "max_payload", 1024 * 1024))

    async def _source(self) -> BodySource:
        """A new response body, closed with the host."""
        self._sources = {s for s in self._sources if not s.gone.is_set()}
        source = BodySource(await self._nc(), idle_seconds=self.idle_seconds)
        await source.start()
        self._sources.add(source)
        return source

    async def _settle(self, source: BodySource) -> None:
        """Wait until the reader took the body's end, or left; the source then
        lingers for a repeated last pull on its own. While the host closes,
        the reader has CLOSE_SECONDS to take it (the error ``close`` put in),
        even when this wait is cancelled; the cancellation then goes on."""
        try:
            await asyncio.wait_for(
                source.settled(), CLOSE_SECONDS if self.closing else None
            )
        except asyncio.TimeoutError:
            pass
        except asyncio.CancelledError:
            if self.closing:  # close() cancels; its error is still to be served
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(source.settled(), CLOSE_SECONDS)
            await source.close()
            raise
        if self.closing or not source.done.is_set():
            await source.close()

    def _keep(self, task: asyncio.Task) -> None:
        self._streams.add(task)
        task.add_done_callback(self._streams.discard)

    def _receiver(self, name: str) -> Callable[[Any], Awaitable[None]]:
        """The app's subscription callback: uploads run on slots of their own.

        Once the host drains, a request still queued behind busy calls is
        refused at once (MODULE_UNAVAILABLE: the app never ran, so Nexus may
        send it to another instance) rather than waiting for a slot. The
        subscription's drain waits for its queue to empty, so it ends quickly.
        """
        call = self.calls.callback(partial(self._handle, name), requests=True)
        upload = self.uploads.callback(partial(self._handle, name), requests=True)

        async def receive(msg: Any) -> None:
            if self.closing:
                await self._refuse(msg, "MODULE_UNAVAILABLE", "App is draining")
            elif not _is_upload(msg):
                await call(msg)
            elif self.uploads.in_flight >= self.uploads.limit:
                # Waiting for a slot would hold this subscription's other requests.
                await self._refuse(
                    msg, "MODULE_UNAVAILABLE", "Too many uploads in progress"
                )
            else:
                await upload(msg)

        return receive

    async def _refuse(
        self, msg: Any, code: str, message: str, answer: type = pb.HttpResponse
    ) -> None:
        if not msg.reply:
            return
        response = answer()
        response.error.code, response.error.message = code, message
        with contextlib.suppress(Exception):
            await reply(msg, response.SerializeToString())

    def _socket_receiver(self, name: str) -> Callable[[Any], Awaitable[None]]:
        """The ``.ws`` subscription's callback. Each socket runs in a task of
        its own for as long as it is open; one more than ``max_sockets`` is
        refused at once (MODULE_UNAVAILABLE: Nexus tries another instance)."""

        async def receive(msg: Any) -> None:
            if not reply_allowed(getattr(msg, "reply", None)):
                logger.warning("Dropped a WebSocket open asking for a reply elsewhere")
                return
            if self.closing:
                await self._refuse(
                    msg, "MODULE_UNAVAILABLE", "App is draining", pb.WebSocketAccepted
                )
                return
            if len(self._sockets) >= self.max_sockets:
                await self._refuse(
                    msg,
                    "MODULE_UNAVAILABLE",
                    "Too many open sockets",
                    pb.WebSocketAccepted,
                )
                return
            socket = _Socket(self, name, msg)
            self._sockets.add(socket)  # counted at once
            task = asyncio.create_task(socket.serve())
            self._socket_tasks.add(task)
            task.add_done_callback(self._socket_tasks.discard)

        return receive

    # -- one request ----------------------------------------------------------

    async def _handle(self, name: str, msg: Any) -> None:
        response = pb.HttpResponse()
        stream: BodySource | None = None
        try:
            if len(msg.data) > MAX_REQUEST_BYTES or overflow.REQUEST_HEADER in (
                msg.headers or {}
            ):
                raise RPCError("PAYLOAD_TOO_LARGE", "Inline app request exceeds 1 MiB")
            request = pb.HttpRequest.FromString(msg.data)
            if self.closing:
                raise RPCError("MODULE_UNAVAILABLE", "App is draining")
            if request.app not in ("", name):
                raise RPCError("INVALID_ARGUMENT", "App request names another app")
            # The user and the actor are the ones discovery verified, never the
            # request's fields.
            caller = await self._authorize(name, msg.headers or {})
            request.user_id = caller.user_id
            request.principal_id = caller.principal_id
            request.principal_kind = caller.principal_kind
            request.principal_name = caller.principal_name
            if not caller.user_id:
                # The container (and the Nexus workspace) a user opened the
                # app from: with no verified user there is none.
                request.workspace_id = ""
                request.context.container = ""
            if not caller.user_id or not _is_nexus(
                caller, self.session.service_account
            ):
                # What the user may do with the drives outside the workspace is
                # Nexus's decision: no other caller says it.
                request.platform_files = ""
                request.org_files = ""
            answer = await self._answer(name, request)
            response.status = answer.status
            for key, value in answer.headers:
                response.headers.add(name=key, value=value)
            if answer.stream is not None:
                stream = answer.stream
                response.body_follows, response.body_inbox = True, stream.inbox
            else:
                response.body = answer.body
        except RPCError as exc:
            # Raised by this host before the app ran (draining, unauthorized, a
            # bad request): Nexus may retry the retryable ones elsewhere.
            response = pb.HttpResponse()
            response.error.code, response.error.message = exc.code, str(exc)
        except _AppFailed as exc:
            logger.error("App %s failed", name, exc_info=exc.__cause__)
            response = pb.HttpResponse()
            response.error.code, response.error.message = "APP_ERROR", "App failed"
        except Exception:
            logger.exception("App %s failed", name)
            response = pb.HttpResponse()
            response.error.code, response.error.message = "APP_ERROR", "App failed"
        if msg.reply:
            await self._reply(name, msg, response, stream)

    async def _reply(
        self, name: str, msg: Any, response: pb.HttpResponse, stream: BodySource | None
    ) -> None:
        """Send the answer; when it cannot go (too large for one message, or the
        send failed), a short error instead, so Nexus is not left waiting."""
        try:
            await reply(msg, response.SerializeToString())
            return
        except MaxPayloadError:
            logger.warning(
                "App %s answered with more headers than a message holds", name
            )
            message = "The app's response headers are too large"
        except Exception:
            logger.warning("Could not send app %s's answer", name, exc_info=True)
            message = "Could not send the app's answer"
        if stream is not None:
            await stream.close()  # its reader never learnt where it is
        failed = pb.HttpResponse()
        failed.error.code, failed.error.message = "APP_ERROR", message
        with contextlib.suppress(Exception):
            await reply(msg, failed.SerializeToString())

    async def _authorize(self, name: str, headers: dict) -> Caller:
        """The verified caller (the actor and the user it acts for, "" for
        none), once discovery allows it to open this app (discovery:OpenApp)."""
        token = headers.get("Nats-Auth-Token", "")
        key = (token, name)
        now = asyncio.get_running_loop().time()
        cached = self._authorized.get(key)
        if cached is not None and now < cached[0]:
            return cached[1]
        # A page loads many files at once with one token: one discovery call.
        pending = self._authorizing.get(key)
        if pending is None:
            pending = asyncio.ensure_future(self._ask_discovery(name, token))
            self._authorizing[key] = pending
            pending.add_done_callback(partial(self._authorized_now, key))
        return await asyncio.shield(pending)

    def _authorized_now(self, key: tuple[str, str], future: asyncio.Future) -> None:
        self._authorizing.pop(key, None)
        if not future.cancelled():
            future.exception()  # retrieved: every waiter may have left

    async def _ask_discovery(self, name: str, token: str) -> Caller:
        key = (token, name)
        now = asyncio.get_running_loop().time()
        response = await self.session.client._call(
            "authorize_app",
            discovery_pb.AuthorizeAppRequest(
                instance_id=self.session.instance_id,
                lease_token=self.session.lease_token,
                app_name=name,
                caller_token=token,
            ),
            discovery_pb.AuthorizeAppResponse,
        )
        caller = Caller(
            user_id=response.caller_user_id,
            principal_id=response.caller_principal_id,
            principal_kind=response.caller_principal_kind,
            principal_name=response.caller_principal_name,
        )
        lifetime = min(AUTHORIZATION_SECONDS, _token_expiry(token) - time.time())
        if lifetime > 0:
            if len(self._authorized) >= MAX_AUTHORIZATIONS:
                self._authorized = {
                    k: v for k, v in self._authorized.items() if v[0] > now
                }
                while len(self._authorized) >= MAX_AUTHORIZATIONS:
                    del self._authorized[next(iter(self._authorized))]
            self._authorized[key] = (now + lifetime, caller)
        return caller

    async def _answer(self, name: str, request: pb.HttpRequest) -> _Answer:
        descriptor, asgi = self.apps[name]
        if len(request.body) > MAX_INLINE_REQUEST_BODY:
            return _text(413, "Request too large")
        if len(request.body) > descriptor.upload_limit:
            return _text(413, "Request body too large")
        if not request.path.startswith("/"):
            raise RPCError("INVALID_ARGUMENT", "App path must start with /")
        if request.body_follows and not is_stream_inbox(request.body_inbox):
            raise RPCError("INVALID_ARGUMENT", "A body inbox must be a stream inbox")
        method = request.method.upper()
        if method in ("GET", "HEAD") and descriptor.root is not None:
            found = await self._static(descriptor, request)
            if found is not None:
                return found
        if asgi is None:
            return _text(404, "Not found")
        if len(self._streams) >= MAX_STREAMS:
            raise RPCError("MODULE_UNAVAILABLE", "Too many requests in progress")
        return await self._asgi(asgi, request, descriptor)

    # -- static files ---------------------------------------------------------

    async def _static(
        self, descriptor: AppDescriptor, request: pb.HttpRequest
    ) -> _Answer | None:
        """A file of the app's folder, or None when the path names none."""
        root = descriptor.root
        assert root is not None
        relative = request.path.lstrip("/") or descriptor.entry
        parts = relative.split("/")
        if any(part in ("", ".", "..") for part in parts) or "\\" in relative:
            return None
        if "\x00" in relative:  # no file has it; the OS would raise
            return None
        path = (root / relative).resolve()
        try:
            path.relative_to(root.resolve())
        except ValueError:
            return None
        if path.suffix.lower() not in STATIC_SUFFIXES or not path.is_file():
            return None
        if path.name == "manifest.json" and path.parent == root.resolve():
            return None  # Nexus reads the descriptor; the manifest is not an asset
        stat = path.stat()
        etag = self._etag(path, stat.st_mtime, stat.st_size)
        headers = [
            (
                "content-type",
                mimetypes.guess_type(path.name)[0] or "application/octet-stream",
            ),
            ("etag", etag),
            # Revalidated on every load: a new version of the module is seen at once.
            ("cache-control", "no-cache"),
        ]
        if _header(request, "if-none-match") == etag:
            return _Answer(304, headers)
        headers.append(("content-length", str(stat.st_size)))
        if request.method.upper() == "HEAD":
            return _Answer(200, headers)
        if await self._fits_inline(stat.st_size, headers):
            return _Answer(200, headers, path.read_bytes())
        if len(self._streams) >= MAX_STREAMS:
            raise RPCError("MODULE_UNAVAILABLE", "Too many responses streaming")
        source = await self._source()
        self._keep(asyncio.create_task(self._send_file(path, source)))
        return _Answer(200, headers, stream=source)

    async def _send_file(self, path: Path, source: BodySource) -> None:
        size = chunk_bytes(getattr(source.nc, "max_payload", 1024 * 1024))
        try:
            with path.open("rb") as file:
                while chunk := await asyncio.to_thread(file.read, size):
                    await source.put(chunk)
            await source.finish()
        except ReaderGone:
            pass
        except Exception:
            logger.exception("Could not send %s", path.name)
            source.abort("APP_ERROR", "Could not read the file")
        finally:
            await self._settle(source)

    def _etag(self, path: Path, mtime: float, size: int) -> str:
        cached = self._etags.get(path)
        if cached is None or cached[:2] != (mtime, size):
            if size <= INLINE_BYTES:
                digest = hashlib.sha256(path.read_bytes()).hexdigest()[:32]
            else:  # not read whole for a tag
                digest = hashlib.sha256(f"{mtime}:{size}".encode()).hexdigest()[:32]
            cached = (mtime, size, f'"{digest}"')
            self._etags[path] = cached
        return cached[2]

    # -- the ASGI app ---------------------------------------------------------

    async def _asgi(
        self,
        app: ASGIApp,
        request: pb.HttpRequest,
        descriptor: AppDescriptor | None = None,
    ) -> _Answer:
        call = _AsgiCall(self, app, request, descriptor)
        call.task = asyncio.create_task(call.run())
        self._keep(call.task)
        try:
            answer = await call.answer()
        except BaseException:
            call.task.cancel()
            raise
        if call.timed_out:
            call.task.cancel()  # idle before answering: stopped
        return answer


class _AsgiCall:
    """One request through an ASGI app: its body pulled as the app reads it,
    its response answered inline or streamed as the app sends it."""

    def __init__(
        self,
        host: AppHost,
        app: ASGIApp,
        request: pb.HttpRequest,
        descriptor: AppDescriptor | None = None,
    ) -> None:
        self.host, self.app, self.request = host, app, request
        self.descriptor = descriptor or AppDescriptor(request.app or "app")
        self.headers_in = _asgi_headers(request)
        loop = asyncio.get_running_loop()
        self.ready: asyncio.Future[_Answer] = loop.create_future()
        self.activity = loop.time()
        self.done = asyncio.Event()
        self.status: int = 500
        self.headers: list[tuple[str, str]] = []
        self.source: BodySource | None = None
        self.too_large = False
        self.body: Any = None  # the pull iterator, when the body follows
        self.first = True
        self.task: asyncio.Task | None = None
        self.timed_out = False
        self._watcher: asyncio.Task | None = None
        # Inside send(): a body chunk waits for its reader, which is no idling.
        self.sending = False
        self.event_stream = False
        # The app sent its last body message: what runs now is its own work.
        self.body_ended = False

    def _touch(self) -> None:
        self.activity = asyncio.get_running_loop().time()

    async def answer(self) -> _Answer:
        """The response's start, once the app sends it (504 when it stays idle)."""
        loop = asyncio.get_running_loop()
        while True:
            await asyncio.wait({self.ready}, timeout=min(1.0, self.host.idle_seconds))
            if self.ready.done():
                return self.ready.result()
            if loop.time() - self.activity > self.host.idle_seconds:
                self.timed_out = True
                self.ready.set_result(_text(504, "App timed out"))
                return self.ready.result()

    async def run(self) -> None:
        try:
            await self.app(self.scope(), self.receive, self.send)
            if self.source is not None and not self.source.done.is_set():
                # The app returned without its last body message.
                await self.source.finish()
        except (ReaderGone, asyncio.CancelledError):
            pass
        except Exception as exc:
            if not self.ready.done():
                # Even an RPCError of the app's own (a service it called) is
                # the app failing, never the host: Nexus must not resend it.
                failed = _AppFailed()
                failed.__cause__ = exc
                self.ready.set_exception(failed)
            elif not self.too_large:
                logger.exception("App failed after it started answering")
                if self.source is not None and not self.source.done.is_set():
                    with contextlib.suppress(ReaderGone):
                        await self.source.fail("APP_ERROR", "App failed")
        finally:
            self.done.set()
            self.host._responding.discard(self)
            if self.body is not None:
                with contextlib.suppress(Exception):
                    await self.body.aclose()  # stop pulling an unread upload
            if not self.ready.done():
                self.ready.set_result(
                    _text(413, "Request body too large")
                    if self.too_large
                    else _text(500, "App sent no response")
                )
            if self._watcher is not None:
                self._watcher.cancel()
            if self.source is not None:
                await self.host._settle(self.source)

    async def _stop_when_reader_gone(self) -> None:
        """An app awaiting its next event (server-sent events) never learns from
        ``send`` that the reader left: cancel it then. Not after its response
        ended normally, so Starlette background tasks still finish."""
        assert self.source is not None
        await self.source.gone.wait()
        if not self.source.done.is_set() and self.task is not None:
            self.task.cancel()

    def scope(self) -> dict:
        request = self.request
        root_path = request.root_path.rstrip("/")
        path = root_path + request.path
        return {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": request.method.upper(),
            "scheme": _header(request, "x-forwarded-proto") or "https",
            "path": path,
            "raw_path": path.encode(),
            "root_path": root_path,
            "query_string": request.query.encode(),
            "headers": self.headers_in,
            "client": None,
            "server": None,
            # A shallow copy of what the app's lifespan stored, as servers pass it.
            "state": dict(self.host._states.get(self.descriptor.name, {})),
            # Who asked (``_abi_block``) and, for a request, what the user may do
            # in workspace_id with Platform Files and Organization Files ("off",
            # "read", "write"), as Nexus decided it (IAM and the workspace's
            # offer): naas_abi_sdk.drives. A WebSocket does not carry it yet: an
            # app reads "off" (``drive_mode``).
            "abi": {
                **_abi_block(request),
                "files": drive_facts(request.platform_files, request.org_files),
            },
        }

    async def receive(self) -> dict:
        request = self.request
        if self.first:
            self.first = False
            if request.body_follows:
                # The app's own limit, whatever the request asks; lower if it asks.
                limit = self.descriptor.upload_limit
                if request.max_body_bytes:
                    limit = min(limit, request.max_body_bytes)
                self.body = pull_body(
                    await self.host._nc(),
                    request.body_inbox,
                    max_bytes=max(0, limit - len(request.body)),
                )
            return {
                "type": "http.request",
                "body": request.body,
                "more_body": request.body_follows,
            }
        if self.body is not None:
            try:
                data = await self.body.__anext__()
                self._touch()
                return {"type": "http.request", "body": data, "more_body": True}
            except StopAsyncIteration:
                self.body = None
                return {"type": "http.request", "body": b"", "more_body": False}
            except (BodyTooLarge, RPCError) as exc:
                self.too_large = isinstance(exc, BodyTooLarge) or (
                    isinstance(exc, RPCError) and exc.code == "PAYLOAD_TOO_LARGE"
                )
                logger.info("App request body ended early: %s", exc)
                self.body = None
                return {"type": "http.disconnect"}
        await self.done.wait()
        return {"type": "http.disconnect"}

    async def send(self, message: dict) -> None:
        self._touch()
        kind = message["type"]
        if kind == "http.response.start":
            self.status = int(message["status"])
            self.headers = [
                (k.decode("latin-1"), v.decode("latin-1"))
                for k, v in message.get("headers", [])
                if k.decode("latin-1").lower() not in RESPONSE_HOP_BY_HOP
            ]
            return
        if kind != "http.response.body":
            return
        body = message.get("body", b"")
        more = message.get("more_body", False)
        if self.source is None:
            if self.ready.done():
                return  # answered already (the app was too slow and got a 504)
            if self.too_large:
                # The app saw a disconnect and answers it (often 500): the
                # caller sent too much, which is what it is told.
                self.ready.set_result(_text(413, "Request body too large"))
                return
            if not more and await self.host._fits_inline(len(body), self.headers):
                # The whole response at once, small: inline.
                self.ready.set_result(_Answer(self.status, self.headers, body))
                return
            self.source = await self.host._source()
            self._watcher = asyncio.create_task(self._stop_when_reader_gone())
            self.event_stream = any(
                k.lower() == "content-type"
                and v.split(";")[0].strip().lower() == "text/event-stream"
                for k, v in self.headers
            )
            self.host._responding.add(self)
            self.ready.set_result(
                _Answer(self.status, self.headers, stream=self.source)
            )
        size = chunk_bytes(getattr(self.source.nc, "max_payload", 1024 * 1024))
        self.sending = True
        try:
            for start in range(0, len(body), size):
                await self.source.put(body[start : start + size])
            if not more:
                await self.source.finish()
                self.body_ended = True
        finally:
            self.sending = False
            self._touch()


@dataclass
class _Handshake:
    """How the app answered a WebSocket: it accepted it, or refused it (it
    closed it before it accepted it)."""

    accepted: bool
    subprotocol: str = ""
    headers: list[tuple[str, str]] = field(default_factory=list)
    close_code: int = 0
    close_reason: str = ""


class _Socket:
    """One WebSocket through an ASGI app, from Nexus's ``WebSocketOpen`` until
    the app returns.

    The browser's frames are pulled from Nexus (``frames``) as the app reads
    them, a queue ahead; the app's frames wait for Nexus to pull them
    (``out``), and ``send`` waits while that queue is full. The host ends a
    socket (``end``) when it drains (1012) or closes (1001), and when Nexus
    stops pulling (the peer is gone): the app then gets ``websocket.disconnect``
    from ``receive``, and ``send`` raises ``SocketClosed``.
    """

    def __init__(self, host: AppHost, name: str, msg: Any) -> None:
        self.host, self.name, self.msg = host, name, msg
        self.request = pb.WebSocketOpen()
        self.headers_in: list[tuple[bytes, bytes]] = []
        self.ready: asyncio.Future[_Handshake] = (
            asyncio.get_running_loop().create_future()
        )
        self.out: FrameSource | None = None
        self.frames: FrameReader | None = None
        self.connected = False  # websocket.connect was received
        self.accepted = False
        # The app's direction is over (its close is queued, or the peer is
        # gone): send raises.
        self.closed = False
        # What receive returns from now on, once the socket ended.
        self.disconnect: dict | None = None
        self.forced = asyncio.Event()  # ended by the host or a gone peer
        self.task: asyncio.Task | None = None
        self._watcher: asyncio.Task | None = None

    # -- the socket's life ------------------------------------------------------

    async def serve(self) -> None:
        """Open the socket, answer Nexus, then wait for the app to return."""
        try:
            response = await self._handshake()
            sent = await self._answer(response)
            if not sent and response.accepted:
                self.end(INTERNAL_ERROR, "Nexus never learnt of the socket")
            if self.task is not None:
                await asyncio.wait({self.task})
        finally:
            try:
                await self._finish()
            finally:
                self.host._sockets.discard(self)

    async def _handshake(self) -> pb.WebSocketAccepted:
        response = pb.WebSocketAccepted()
        msg = self.msg
        try:
            if len(msg.data) > MAX_REQUEST_BYTES or overflow.REQUEST_HEADER in (
                msg.headers or {}
            ):
                raise RPCError("PAYLOAD_TOO_LARGE", "WebSocket open exceeds 1 MiB")
            request = pb.WebSocketOpen.FromString(msg.data)
            if self.host.closing:
                raise RPCError("MODULE_UNAVAILABLE", "App is draining")
            if request.app not in ("", self.name):
                raise RPCError("INVALID_ARGUMENT", "Socket open names another app")
            if not request.path.startswith("/"):
                raise RPCError("INVALID_ARGUMENT", "App path must start with /")
            if not is_stream_inbox(request.frames_inbox):
                raise RPCError(
                    "INVALID_ARGUMENT", "A frames inbox must be a stream inbox"
                )
            # The user and the actor are the ones discovery verified, never
            # the request's fields (as for HTTP).
            caller = await self.host._authorize(self.name, msg.headers or {})
            request.user_id = caller.user_id
            request.principal_id = caller.principal_id
            request.principal_kind = caller.principal_kind
            request.principal_name = caller.principal_name
            if not caller.user_id:
                request.workspace_id = ""
                request.context.container = ""
            self.request = request
            self.headers_in = _asgi_headers(request)
            if self.ready.done():  # the host ended it meanwhile
                self.ready.result()
            self.task = asyncio.create_task(self._run())
            handshake = await self._wait_for_handshake()
            if handshake.accepted:
                assert self.out is not None
                response.accepted = True
                response.subprotocol = handshake.subprotocol
                response.frames_inbox = self.out.inbox
                for key, value in handshake.headers:
                    response.headers.add(name=key, value=value)
            else:
                response.close_code = handshake.close_code
                response.close_reason = handshake.close_reason
        except RPCError as exc:
            response = pb.WebSocketAccepted()
            response.error.code, response.error.message = exc.code, str(exc)
        except _AppFailed as exc:
            logger.error("App %s failed", self.name, exc_info=exc.__cause__)
            response = pb.WebSocketAccepted()
            response.error.code, response.error.message = "APP_ERROR", "App failed"
        except Exception:
            logger.exception("App %s failed", self.name)
            response = pb.WebSocketAccepted()
            response.error.code, response.error.message = "APP_ERROR", "App failed"
        return response

    async def _wait_for_handshake(self) -> _Handshake:
        """The app's accept or refusal; an app that gives neither within the
        host's idle time is stopped."""
        await asyncio.wait({self.ready}, timeout=self.host.idle_seconds)
        if not self.ready.done():
            self.ready.set_exception(
                RPCError("DEADLINE_EXCEEDED", "The app did not accept the socket")
            )
            if self.task is not None:
                self.task.cancel()
        return self.ready.result()

    async def _answer(self, response: pb.WebSocketAccepted) -> bool:
        """Send the answer; when it cannot go, a short error instead."""
        if not self.msg.reply:
            return False
        try:
            await reply(self.msg, response.SerializeToString())
            return True
        except MaxPayloadError:
            message = "The app's handshake headers are too large"
        except Exception:
            logger.warning(
                "Could not send app %s's handshake", self.name, exc_info=True
            )
            message = "Could not send the app's handshake"
        failed = pb.WebSocketAccepted()
        failed.error.code, failed.error.message = "APP_ERROR", message
        with contextlib.suppress(Exception):
            await reply(self.msg, failed.SerializeToString())
        return False

    async def _run(self) -> None:
        descriptor, app = self.host.apps[self.name]
        assert app is not None
        try:
            await app(self.scope(descriptor), self.receive, self.send)
        except SocketClosed:
            pass  # a cancel goes on, after the finally
        except Exception as exc:
            if not self.ready.done():
                failed = _AppFailed()
                failed.__cause__ = exc
                self.ready.set_exception(failed)
            else:
                logger.exception("App %s failed on a WebSocket", self.name)
                self._close_out(INTERNAL_ERROR, "App failed")
        finally:
            if not self.ready.done():
                # Neither accepted nor closed: refused, as servers do (403).
                self.ready.set_result(
                    _Handshake(False, close_code=INTERNAL_ERROR, close_reason="")
                )
            elif self.accepted and not self.closed:
                self._close_out(NORMAL, "")  # returned without closing

    async def _finish(self) -> None:
        if self._watcher is not None:
            self._watcher.cancel()
        # A cancel anywhere below (close()) still closes the app's direction
        # and stops its source.
        lingers = False
        try:
            if self.task is not None and not self.task.done():
                self.task.cancel()
                await asyncio.gather(self.task, return_exceptions=True)
            if self.frames is not None:
                await self.frames.stop()
            # The app returned: its slot is free while Nexus takes the close.
            self.host._sockets.discard(self)
            if self.out is not None:
                if not self.closed:
                    self._close_out(INTERNAL_ERROR, "")
                # Nexus takes the close, then the source lingers for a
                # repeated pull and stops by itself.
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(self.out.settled(), CLOSE_SECONDS)
                lingers = self.out.done.is_set() and not self.host.closing
        finally:
            self.host._sockets.discard(self)
            if self.out is not None:
                if not self.closed:
                    self._close_out(INTERNAL_ERROR, "")
                if not lingers:
                    await self.out.stop()

    def end(self, code: int, reason: str) -> None:
        """End the socket from outside the app: the app's next ``receive``
        is a disconnect with ``code``, and Nexus gets the close. Before the
        app accepted it, the open fails with MODULE_UNAVAILABLE (Nexus may try
        another instance)."""
        if not self.ready.done():
            self.ready.set_exception(RPCError("MODULE_UNAVAILABLE", reason))
            if self.task is not None:
                self.task.cancel()
            return
        if self.disconnect is None:
            self.disconnect = {
                "type": "websocket.disconnect",
                "code": code,
                "reason": reason,
            }
        if self.accepted and not self.closed:
            self._close_out(code, reason)
        self.forced.set()

    def _close_out(self, code: int, reason: str) -> None:
        """End the app's direction: Nexus gets the close after what is queued."""
        self.closed = True
        if self.out is not None:
            self.out.send_close(code, reason)

    async def _watch_peer(self) -> None:
        """Nexus stopped pulling the app's frames: the browser left (its close
        comes first, through ``frames``), or Nexus is gone."""
        assert self.out is not None and self.frames is not None
        await self.out.gone.wait()
        if self.out.done.is_set():
            return  # Nexus took the app's close
        # Its close comes before the cancel. A reader whose queue is full
        # (the app does not read) takes it at its next hold.
        wait = app_frames.KEEPALIVE_SECONDS + app_frames.PULL_TIMEOUT_SECONDS
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(self.frames.ended.wait(), wait)
        self.closed = True
        if not self.frames.ended.is_set():
            self.end(ABNORMAL, "The peer is gone")

    # -- ASGI -------------------------------------------------------------------

    def scope(self, descriptor: AppDescriptor) -> dict:
        request = self.request
        root_path = request.root_path.rstrip("/")
        path = root_path + request.path
        scheme = _header(request, "x-forwarded-proto") or "https"
        return {
            "type": "websocket",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "scheme": "ws" if scheme == "http" else "wss",
            "path": path,
            "raw_path": path.encode(),
            "root_path": root_path,
            "query_string": request.query.encode(),
            "headers": self.headers_in,
            "client": None,
            "server": None,
            "subprotocols": list(request.subprotocols),
            "state": dict(self.host._states.get(descriptor.name, {})),
            "abi": _abi_block(request),
        }

    def _disconnected(self, code: int, reason: str = "") -> dict:
        self.disconnect = {
            "type": "websocket.disconnect",
            "code": code,
            "reason": reason,
        }
        return self.disconnect

    async def receive(self) -> dict:
        if not self.connected:
            self.connected = True
            return {"type": "websocket.connect"}
        if self.disconnect is not None:
            return self.disconnect
        if self.frames is None:
            # Asked again before the app accepted or closed: nothing comes.
            await self.forced.wait()
            return self.disconnect or self._disconnected(ABNORMAL)
        received = asyncio.ensure_future(self.frames.receive())
        forced = asyncio.ensure_future(self.forced.wait())
        try:
            await asyncio.wait({received, forced}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            forced.cancel()
            if not received.done():
                received.cancel()
        if received.done() and not received.cancelled():
            return self._event(received.result())
        return self.disconnect or self._disconnected(ABNORMAL)

    def _event(self, message: Received) -> dict:
        """A message of the browser as an ASGI event."""
        if not message.closed:
            if not message.text:
                return {"type": "websocket.receive", "bytes": message.data}
            try:
                return {"type": "websocket.receive", "text": message.data.decode()}
            except UnicodeDecodeError:
                self._close_out(1007, "Invalid UTF-8")
                return self._disconnected(1007, "Invalid UTF-8")
        if message.error == "TOO_LARGE":
            self._close_out(TOO_LARGE, "Message too large")
            return self._disconnected(TOO_LARGE, "Message too large")
        if message.error:  # Nexus is gone
            self.closed = True
            return self._disconnected(ABNORMAL, message.reason)
        # The browser closed: the app's direction ends too.
        if not self.closed:
            self._close_out(message.code, message.reason)
        return self._disconnected(message.code, message.reason)

    async def send(self, message: dict) -> None:
        kind = message["type"]
        if kind == "websocket.accept":
            await self._accept(message)
        elif kind == "websocket.close":
            code = int(message.get("code") or NORMAL)
            reason = message.get("reason") or ""
            if not self.accepted:
                if not self.ready.done():
                    self.ready.set_result(
                        _Handshake(False, close_code=code, close_reason=reason)
                    )
                self.closed = True
            elif not self.closed:
                self._close_out(code, reason)
        elif kind == "websocket.send":
            await self._send(message)
        else:
            # websocket.http.response.*: the scope offers no such extension.
            raise RuntimeError(f"Unexpected ASGI message {kind!r} on a WebSocket")

    async def _accept(self, message: dict) -> None:
        if self.accepted or self.ready.done():
            raise RuntimeError("The WebSocket is already accepted or closed")
        nc = await self.host._nc()
        self.out = FrameSource(nc, idle_seconds=self.host.idle_seconds)
        await self.out.start()
        self.frames = FrameReader(
            nc,
            self.request.frames_inbox,
            max_message_bytes=self.host.max_message_bytes,
        )
        self.frames.start()
        self.accepted = True
        self._watcher = asyncio.create_task(self._watch_peer())
        headers = [
            (k.decode("latin-1"), v.decode("latin-1"))
            for k, v in message.get("headers") or []
            if k.decode("latin-1").lower() not in HOP_BY_HOP
            and not k.decode("latin-1").lower().startswith(_SOCKET_HEADERS_NOT_RETURNED)
        ]
        self.ready.set_result(
            _Handshake(True, message.get("subprotocol") or "", headers)
        )

    async def _send(self, message: dict) -> None:
        if not self.accepted:
            raise RuntimeError("Send on a WebSocket before it is accepted")
        if self.closed or self.disconnect is not None or self.out is None:
            raise SocketClosed("The WebSocket is closed")
        data = message.get("bytes")
        if data is None:
            text, payload = True, (message.get("text") or "").encode()
        else:
            text, payload = False, bytes(data)
        if len(payload) > self.host.max_message_bytes:
            self._close_out(TOO_LARGE, "Message too large")
            self._disconnected(TOO_LARGE, "Message too large")
            self.forced.set()
            raise SocketClosed("Message too large")
        try:
            await self.out.send(payload, text=text)
        except PeerGone:
            self.closed = True
            raise SocketClosed("The peer is gone") from None


class _Lifespan:
    """Runs an ASGI app's startup and shutdown (FastAPI lifespan and events).

    An app without lifespan support raises on the lifespan scope; it is then
    simply not told about startup or shutdown, as with ``uvicorn --lifespan auto``.
    """

    def __init__(self, app: ASGIApp, name: str) -> None:
        self.app, self.name = app, name
        # The lifespan "state": what the app stores at startup, copied into
        # each request's scope (FastAPI lifespans that yield a dict need it).
        self.state: dict = {}
        self.inbox: asyncio.Queue[dict] = asyncio.Queue()
        self.outbox: asyncio.Queue[dict] = asyncio.Queue()
        self.task: asyncio.Task | None = None
        self.supported = True

    async def startup(self) -> None:
        self.task = asyncio.create_task(self._run())
        await self.inbox.put({"type": "lifespan.startup"})
        message = await self._next()
        if message["type"] == "lifespan.startup.failed":
            raise RuntimeError(
                f"App {self.name} failed to start: {message.get('message', '')}"
            )

    async def shutdown(self) -> None:
        if self.task is None or not self.supported or self.task.done():
            return
        await self.inbox.put({"type": "lifespan.shutdown"})
        try:
            await asyncio.wait_for(self._next(), 30)
        except asyncio.TimeoutError:  # TimeoutError from 3.11
            logger.warning("App %s did not shut down in time", self.name)
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)

    async def _run(self) -> None:
        try:
            await self.app(
                {
                    "type": "lifespan",
                    "asgi": {"version": "3.0", "spec_version": "2.0"},
                    "state": self.state,
                },
                self.inbox.get,
                self.outbox.put,
            )
        except Exception:  # noqa: BLE001 - no lifespan support
            self.supported = False
        finally:
            await self.outbox.put({"type": "lifespan.unsupported"})

    async def _next(self) -> dict:
        message = await self.outbox.get()
        if message["type"] == "lifespan.unsupported":
            self.supported = False
            return {"type": "lifespan.startup.complete"}
        return message

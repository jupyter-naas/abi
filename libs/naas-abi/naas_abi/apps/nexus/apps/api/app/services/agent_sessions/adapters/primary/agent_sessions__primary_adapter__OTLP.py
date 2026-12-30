"""The receiver of OpenShell's OCSF records: ``POST <path>/v1/logs``
(OTLP/HTTP, binary protobuf), served only when the engine's ``agent_session``
has one (``services.agent_session.ocsf_receiver``).

A pure-ASGI layer, outside Nexus's other middleware: the gateway and its
supervisors are no signed-in user, and their requests go neither to the
activity log's ``http.request`` events nor through the user API's sign-in,
CORS or ``/api`` body limit. The receiver checks the bearer token itself
(before the body is read), and this layer reads the body up to the
receiver's ``max_body_bytes`` (413 past it). A client that goes away before
its whole body is sent gets no answer, and nothing of the body is used. An
unexpected error is answered 503 (a ``google.rpc.Status``), so the exporter
sends the batch again. Any other request, and every request when no
receiver is configured, goes on to Nexus unchanged (an unknown path stays a
404). A log export that no receiver takes is logged, once an hour: the
sandboxes' decisions are lost until the configuration is right. Each path has
its own hour, so a stranger's call to another path hides nothing.

The work (the token, the records, the store, the activity log) is
``naas_abi_core``'s ``SandboxAuditReceiver``, run in a worker thread.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Any

from naas_abi_core import logger
from naas_abi_core.services.agent_session.sandbox_audit.SandboxAuditReceiver import (
    PROTOBUF,
    Answer,
    SandboxAuditReceiver,
    too_large,
    unauthorized,
    unavailable,
)
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send


def engine_receiver() -> SandboxAuditReceiver | None:
    """The receiver of the engine's ``agent_session``, when Nexus runs in an
    engine whose ``agent_session`` (in process) has one."""
    try:
        from naas_abi import ABIModule

        services = ABIModule.get_instance().engine.services
        if not services.agent_session_available():
            return None
        found = getattr(services.agent_session, "sandbox_audit", None)
    except Exception:  # noqa: BLE001 - no engine here: no receiver
        return None
    return found if isinstance(found, SandboxAuditReceiver) else None


#: How often a log export that no receiver takes is logged, for each path.
MISSED_SECONDS = 3600.0
#: How many paths other than the default one are logged in that time. Anyone
#: can call any path: past this, only the default path is still logged.
MISSED_PATHS = 16
#: The path of a receiver with the default settings: it always has its place.
DEFAULT_LOGS_PATH = "/otlp/openshell/v1/logs"


async def _answer(send: Send, status: int, body: bytes, content_type: str, **headers: str) -> None:
    raw = [
        (b"content-type", content_type.encode("latin-1")),
        (b"content-length", str(len(body)).encode("latin-1")),
        *((name.encode("latin-1"), value.encode("latin-1")) for name, value in headers.items()),
    ]
    await send({"type": "http.response.start", "status": status, "headers": raw})
    await send({"type": "http.response.body", "body": body})


async def _send(send: Send, answer: Answer) -> None:
    await _answer(send, answer.status, answer.body, answer.content_type)


class _Gone:
    """The body of a client that went away before its end (``_body``)."""


_GONE = _Gone()


class OcsfReceiverMiddleware:
    """See the module docstring. ``receiver_of``: where the receiver is found
    (the engine's, by default), at each request: the engine loads after the
    app is built."""

    def __init__(
        self,
        app: ASGIApp,
        receiver_of: Callable[[], SandboxAuditReceiver | None] = engine_receiver,
    ) -> None:
        self.app = app
        self._receiver_of = receiver_of
        self._missed_at: dict[str, float] = {}  # by path, cut to 120 characters

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        receiver = self._receiver_of()
        if receiver is None or scope.get("path", "") != receiver.logs_path:
            self._missed(scope, receiver)
            await self.app(scope, receive, send)
            return
        if scope.get("method") != "POST":
            await _answer(send, 405, b"", "text/plain", allow="POST")
            return
        headers = Headers(scope=scope)
        authorization = headers.get("authorization")
        # The token first: an unknown caller's body is never read.
        if not await asyncio.to_thread(receiver.authorized, authorization):
            await _send(send, unauthorized())
            return
        body = await self._body(receive, headers, receiver.max_body_bytes)
        if isinstance(body, _Gone):
            return  # the client went away: no answer, nothing used
        if body is None:
            await _send(send, too_large())
            return
        try:
            answer = await asyncio.to_thread(
                receiver.receive,
                authorization=authorization,
                content_type=headers.get("content-type"),
                content_encoding=headers.get("content-encoding"),
                body=body,
            )
        except Exception as exc:  # noqa: BLE001 - an OTLP answer, to come again
            logger.warning(
                f"agent_session: the OCSF receiver failed ({type(exc).__name__}): "
                "the batch is refused, to come again"
            )
            answer = unavailable()
        await _send(send, answer)

    def _missed(self, scope: Scope, receiver: SandboxAuditReceiver | None) -> None:
        """Log an OTLP log export that this API does not take, and why."""
        path = scope.get("path", "")
        if scope.get("method") != "POST" or not path.endswith("/v1/logs"):
            return
        kind = Headers(scope=scope).get("content-type", "").split(";", 1)[0].strip().lower()
        if kind != PROTOBUF or not self._first_miss(path[:120]):
            return
        if receiver is None:
            why = (
                "this API has no receiver. Set services.agent_session.ocsf_receiver, on the "
                "engine that this API runs in"
            )
        else:
            why = f"the receiver is at {receiver.logs_path}"
        logger.warning(
            f"agent_session: a log export came to {path[:120]!r} and is not recorded: {why}"
        )

    def _first_miss(self, path: str) -> bool:
        """Whether an export to ``path`` is to be logged now."""
        now = time.monotonic()
        self._missed_at = {p: at for p, at in self._missed_at.items() if now - at < MISSED_SECONDS}
        if path in self._missed_at:
            return False
        others = len(self._missed_at.keys() - {DEFAULT_LOGS_PATH})
        if path != DEFAULT_LOGS_PATH and others >= MISSED_PATHS:
            return False
        self._missed_at[path] = now
        return True

    @staticmethod
    async def _body(receive: Receive, headers: Headers, limit: int) -> bytes | _Gone | None:
        """The request's body, None when it is longer than ``limit``, or
        ``_GONE`` when the client went away before its end."""
        declared = headers.get("content-length")
        if declared is not None and declared.isdigit() and int(declared) > limit:
            return None
        chunks: list[bytes] = []
        size = 0
        while True:
            message: dict[str, Any] = dict(await receive())
            if message["type"] == "http.disconnect":
                return _GONE
            chunk = message.get("body", b"") or b""
            size += len(chunk)
            if size > limit:
                return None
            chunks.append(chunk)
            if not message.get("more_body", False):
                return b"".join(chunks)

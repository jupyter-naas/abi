"""Pure-ASGI HTTP activity-log middleware (Sentry-style).

Wraps the downstream ASGI app to:
- accumulate request body chunks as they stream in (capped),
- observe the response status,
- record one ``http.request`` ActivityEvent per request,
without disrupting the downstream handler.

Recording is off the request path: the event is queued in the process's
``ActivityLogBatcher`` (``app.state.activity_log_batcher``), and a flusher thread
records batches through ``ActivityLogService.record_many``, one round trip per
batch. The app's lifespan shutdown records what is left before the app's own
shutdown runs.

A request body is recorded only for a route that opts in: its JSON body model names
the fields the log keeps (``activity_log_fields``, a class attribute). Those fields
are kept, any key that names a credential redacted within them; every other body is
recorded as its size. Plain-text and form bodies are never recorded, nor any body of
the routes that carry credentials (``DEFAULT_SKIP_BODY_PATH_PREFIXES``). Query
parameters are kept, redacted the same way. ``redact_recorded`` applies the same rules
to an event recorded before them, as it is read back.

Lives in Nexus rather than naas-abi-core because it knows what an HTTP
request is (ASGI); core knows nothing about it.

The actor is never read from the request: it is the request's verified
caller, set by ``RequestIdentityMiddleware`` around this one (``api`` on
behalf of the signed-in user), read from the call when the event is queued:
the call's user. A request with no signed-in user is recorded as Nexus's own
``api`` account, with ``anonymous: true``, so failed sign-ins stay on the
record. Batches are recorded as ``api``, which may record for every actor.

The request's trace (#1864) is its correlation key: the attribute ``trace_id`` (and
``span_id``, its server span) joins the row to the request's spans and to the
``LogProcess`` events it caused, which carry the same ``trace_id``. The client's
``x-request-id``, when it sends one, stays the event's ``correlation_id``.

During a view (``services/view_as``) the call is the person's, but the request is the
viewer's act: the event is recorded under the viewer, with the person and the workspace
viewed as the attribute ``view_as``. Nothing is recorded as the person's activity.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Iterable
from dataclasses import replace
from functools import partial
from typing import Any
from urllib.parse import parse_qsl

from naas_abi.apps.nexus.apps.api.app.services.activity_log.ActivityLogBatcher import (
    ActivityLogBatcher,
)
from naas_abi.apps.nexus.apps.api.app.services.apps.remote.grant import redact_grant_path
from naas_abi.apps.nexus.apps.api.app.services.view_as.active import current_view
from naas_abi_core import logger
from naas_abi_core.engine.call_context import (
    Principal,
    as_service_account,
    current_call_context,
    use_call_context,
)
from naas_abi_core.engine.correlation import current_trace
from naas_abi_core.services.activity_log.ActivityLogPort import ActivityEvent
from naas_abi_core.services.activity_log.ActivityLogService import (
    ActivityLogService,
    call_actor,
)
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

# A JSON key or query parameter whose name contains one of these (case-insensitive)
# may hold a credential: its value is never recorded.
SENSITIVE_KEY_PARTS: tuple[str, ...] = (
    "password",
    "passwd",
    "secret",
    "key",
    "token",
    "auth",
    "credential",
    "session",
    "csrf",
    "cookie",
    "code",
    "otp",
    "env",
    "signature",
)

REDACTED = "[REDACTED]"
# The class attribute of a route's body model naming the fields the log keeps.
RECORDED_FIELDS = "activity_log_fields"

DEFAULT_MAX_BODY_BYTES = 64 * 1024  # 64 KB
# Routes whose bodies carry credentials or raw service values: never recorded, even
# by a route that opts in.
DEFAULT_SKIP_BODY_PATH_PREFIXES: tuple[str, ...] = (
    "/api/auth/",
    # A person's own logins: a body may hold a subscription token.
    "/api/agent-logins",
    "/api/admin/system/resources/",
    "/api/secrets",
    "/api/iam/token",
    "/idp/",
)
# Liveness probes (container healthcheck, proxy) hit these every few seconds;
# recording them would fill the anonymous log with noise.
DEFAULT_SKIP_RECORD_PATHS: frozenset[str] = frozenset({"/", "/health"})


def is_sensitive(name: str) -> bool:
    lowered = str(name).lower()
    return any(part in lowered for part in SENSITIVE_KEY_PARTS)


def storable(value: Any) -> Any:
    """``value`` with each character that the store refuses shown as its escape: a
    NUL (``%00`` in a query) or half of a surrogate pair. The store refuses the whole
    batch for one, and a caller would take their request off the record with it."""
    if isinstance(value, str):
        return "".join(
            f"\\u{ord(c):04x}" if c == "\x00" or "\ud800" <= c <= "\udfff" else c for c in value
        )
    if isinstance(value, dict):
        return {storable(k): storable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [storable(v) for v in value]
    return value


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: (REDACTED if is_sensitive(k) else _redact(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact(v) for v in value]
    return value


def _redact_pairs(pairs: Iterable[tuple[str, str]]) -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in pairs:
        out[k] = REDACTED if is_sensitive(k) else v
    return out


def _is_json(content_type: str) -> bool:
    ct = content_type.split(";", 1)[0].strip().lower()
    return ct == "application/json" or ct.endswith("+json")


def recorded_fields(route: Any) -> frozenset[str] | None:
    """The body fields ``route`` lets the log keep: its JSON body model's
    ``activity_log_fields``. None when it keeps none (no such model, or no list)."""
    dependant = getattr(route, "dependant", None)
    params = list(getattr(dependant, "body_params", None) or [])
    if len(params) != 1:
        return None
    # The body model: ``field_info.annotation`` (``type_`` in older FastAPI).
    info = getattr(params[0], "field_info", None)
    model = getattr(info, "annotation", None) or getattr(params[0], "type_", None)
    fields = getattr(model, RECORDED_FIELDS, None) if isinstance(model, type) else None
    if not fields:
        return None
    return frozenset(str(f) for f in fields)


def _kept_body(raw: bytes, fields: frozenset[str]) -> dict[str, Any] | None:
    """The fields of a JSON object body that the route keeps, redacted within."""
    try:
        decoded = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(decoded, dict):
        return None
    return {k: _redact(v) for k, v in decoded.items() if k in fields and not is_sensitive(k)}


def skipped_body(reason: str, size: int | None) -> str:
    return f"[{reason.upper()}" + (f":{size}" if size is not None else "") + "]"


def _is_skip_marker(value: Any) -> bool:
    return isinstance(value, str) and value.startswith("[") and value.endswith("]")


def redact_recorded(
    attributes: dict[str, Any] | None,
    skip_body_path_prefixes: tuple[str, ...] = (),
) -> dict[str, Any]:
    """An ``http.request`` event's attributes as these rules would have recorded
    them: for one recorded before them, read back. A body shows only when the event
    says which fields its route kept (``request_body_kept``), and only those fields,
    every key that names a credential redacted; any other body (an older event's, a
    credential route's, text or a form) shows as its size. Query parameters are
    redacted the same way."""
    attrs = dict(attributes or {})
    prefixes = skip_body_path_prefixes or DEFAULT_SKIP_BODY_PATH_PREFIXES
    path = str(attrs.get("path") or "")
    body = attrs.get("request_body")
    if "request_body" in attrs and not _is_skip_marker(body):
        size = attrs.get("request_body_size")
        size = size if isinstance(size, int) else None
        kept = attrs.get("request_body_kept")
        if any(path.startswith(p) for p in prefixes):
            attrs["request_body"] = skipped_body("path_skipped", size)
        elif isinstance(body, dict) and isinstance(kept, list):
            fields = {str(f) for f in kept}
            attrs["request_body"] = {
                k: _redact(v) for k, v in body.items() if k in fields and not is_sensitive(k)
            }
        else:
            attrs["request_body"] = skipped_body("not_recorded", size)
    query = attrs.get("query_params")
    if isinstance(query, dict):
        attrs["query_params"] = _redact_pairs(query.items())
    return attrs


def _trace_attributes() -> dict[str, str]:
    """The request's correlation key (#1864): ``trace_id``, the trace its spans
    and the events it caused share (the call's, set by ``RequestIdentityMiddleware``,
    else the server span's), and ``span_id``, the server span's. Read from context
    variables: nothing is fetched."""
    trace_id, span_id = current_trace()
    attributes: dict[str, str] = {}
    if trace_id is not None:
        attributes["trace_id"] = trace_id
    if span_id is not None:
        attributes["span_id"] = span_id
    return attributes


# The account an anonymous request is recorded under: Nexus's own. It also
# records every batch, each event under its own actor.
ANONYMOUS_REQUEST_ACCOUNT = "api"
# Where an app keeps its queue of events (``app.state``): one per process.
BATCHER_STATE = "activity_log_batcher"


def _record_batch(app: Any, events: list[ActivityEvent]) -> None:
    service = HttpActivityLogMiddleware._service_of(app)
    if service is None:
        return
    # Nexus records the batch as itself: the engine checks that it may record
    # for each actor the batch names.
    with as_service_account(ANONYMOUS_REQUEST_ACCOUNT):
        service.record_many(events)


def batcher_of(app: Any) -> ActivityLogBatcher:
    """The app's queue of events, made with its first event."""
    state = app.state
    batcher = getattr(state, BATCHER_STATE, None)
    if batcher is None:
        batcher = ActivityLogBatcher(partial(_record_batch, app))
        setattr(state, BATCHER_STATE, batcher)
    return batcher


def flush_activity_log(app: Any) -> None:
    """Record what the app has queued now (tests, and callers that read their
    own requests back at once)."""
    batcher = getattr(getattr(app, "state", None), BATCHER_STATE, None)
    if batcher is not None:
        batcher.flush()


class HttpActivityLogMiddleware:
    """Pure-ASGI middleware: records one ``http.request`` event per request.

    Reads the ActivityLog service from ``scope['app'].state.activity_log_service``.
    If the service is absent, requests pass through untouched.
    """

    def __init__(
        self,
        app: ASGIApp,
        max_body_bytes: int = DEFAULT_MAX_BODY_BYTES,
        skip_body_path_prefixes: tuple[str, ...] = DEFAULT_SKIP_BODY_PATH_PREFIXES,
        capture_request_body: bool = True,
        skip_record_paths: frozenset[str] = DEFAULT_SKIP_RECORD_PATHS,
    ) -> None:
        self.app = app
        self.skip_record_paths = frozenset(skip_record_paths)
        self.max_body_bytes = max_body_bytes
        self.skip_body_path_prefixes = tuple(skip_body_path_prefixes)
        self.capture_request_body = capture_request_body

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self._lifespan(scope, receive, send)
            return
        if scope["type"] != "http" or scope.get("path", "") in self.skip_record_paths:
            await self.app(scope, receive, send)
            return

        t0 = time.perf_counter()
        headers = Headers(scope=scope)
        path: str = scope.get("path", "")
        content_type = headers.get("content-type", "")
        content_length_header = headers.get("content-length")

        # Kept only for a JSON body: whether its route keeps any of it is known
        # once routing has run (``scope["route"]``).
        should_capture_body = (
            self.capture_request_body
            and not any(path.startswith(p) for p in self.skip_body_path_prefixes)
            and _is_json(content_type)
        )

        body_buf = bytearray()
        body_total = 0
        body_truncated = False
        body_skipped_reason: str | None = None
        if not self.capture_request_body:
            body_skipped_reason = "disabled"
        elif content_type.lower().startswith("multipart/form-data"):
            body_skipped_reason = "multipart"
        elif any(path.startswith(p) for p in self.skip_body_path_prefixes):
            body_skipped_reason = "path_skipped"
        elif not _is_json(content_type):
            body_skipped_reason = "not_recorded"

        async def receive_wrapper() -> Message:
            nonlocal body_total, body_truncated
            message = await receive()
            if should_capture_body and message["type"] == "http.request":
                chunk: bytes = message.get("body", b"") or b""
                if chunk:
                    body_total += len(chunk)
                    remaining = self.max_body_bytes - len(body_buf)
                    if remaining > 0:
                        body_buf.extend(chunk[:remaining])
                    if body_total > self.max_body_bytes:
                        body_truncated = True
            return message

        response_status = 500  # default if no response.start ever fires

        async def send_wrapper(message: Message) -> None:
            nonlocal response_status
            if message["type"] == "http.response.start":
                response_status = int(message.get("status", 500))
            await send(message)

        exc: BaseException | None = None
        try:
            await self.app(scope, receive_wrapper, send_wrapper)
        except BaseException as raised:
            exc = raised
            raise
        finally:
            duration_ms = int((time.perf_counter() - t0) * 1000)
            try:
                service = self._resolve_service(scope)
                if service is not None:
                    attrs = self._build_attributes(
                        scope=scope,
                        headers=headers,
                        status_code=response_status,
                        duration_ms=duration_ms,
                        body_buf=bytes(body_buf),
                        body_total=body_total,
                        body_truncated=body_truncated,
                        body_skipped_reason=body_skipped_reason,
                        content_type=content_type,
                        content_length_header=content_length_header,
                    )
                    view = current_view()
                    viewer = (scope.get("state") or {}).get("nexus_viewer")
                    if view is not None and viewer is not None:
                        attrs["view_as"] = {
                            "principal_id": view.person_principal_id,
                            "workspace_id": view.workspace_id,
                        }
                    else:
                        viewer = None
                    if exc is not None:
                        attrs["error"] = type(exc).__name__
                    attrs.update(_trace_attributes())
                    attrs = storable(attrs)
                    # Queued, never sent here: the flusher records it with
                    # others, off the request path (ActivityLogBatcher).
                    batcher_of(scope["app"]).add(self._event(headers, attrs, viewer))
            except Exception:
                # Activity logging must never break the request path.
                pass

    async def _lifespan(self, scope: Scope, receive: Receive, send: Send) -> None:
        """At shutdown, what is queued is recorded before the app's own
        shutdown runs (the engine's services stop there)."""

        async def receive_wrapper() -> Message:
            message = await receive()
            app = scope.get("app")
            state = getattr(app, "state", None)
            batcher = getattr(state, BATCHER_STATE, None)
            if batcher is not None:
                if message["type"] == "lifespan.startup" and batcher.closed:
                    setattr(state, BATCHER_STATE, None)  # a restarted app queues anew
                elif message["type"] == "lifespan.shutdown":
                    try:
                        await asyncio.to_thread(batcher.close)
                    except Exception:  # noqa: BLE001 - never blocks the shutdown
                        logger.opt(exception=True).warning(
                            "The activity log could not record its last events"
                        )
            return message

        await self.app(scope, receive_wrapper, send)

    @staticmethod
    def _event(
        headers: Headers,
        attrs: dict[str, Any],
        viewer: Principal | None = None,
    ) -> ActivityEvent:
        """The request's event, under the actor the request was made for (read
        from the call here; the batch is recorded later as ``api``)."""
        if viewer is not None:
            # During a view the call is the person's, but the request is the viewer's act:
            # the event names the viewer, and the person only as an attribute.
            with use_call_context(replace(current_call_context(), on_behalf_of=viewer)):
                actor = call_actor()
        elif current_call_context().principal.kind != "anonymous":
            actor = call_actor()
        else:
            attrs["anonymous"] = True
            with as_service_account(ANONYMOUS_REQUEST_ACCOUNT):
                actor = call_actor()
        return ActivityEvent(
            actor_id=actor or ANONYMOUS_REQUEST_ACCOUNT,
            event_type="http.request",
            correlation_id=headers.get("x-request-id"),
            attributes=attrs,
        )

    @staticmethod
    def _resolve_service(scope: Scope) -> ActivityLogService | None:
        return HttpActivityLogMiddleware._service_of(scope.get("app"))

    @staticmethod
    def _service_of(app: Any) -> ActivityLogService | None:
        if app is None:
            return None
        state = getattr(app, "state", None)
        if state is None:
            return None
        return getattr(state, "activity_log_service", None)

    def _build_attributes(
        self,
        *,
        scope: Scope,
        headers: Headers,
        status_code: int,
        duration_ms: int,
        body_buf: bytes,
        body_total: int,
        body_truncated: bool,
        body_skipped_reason: str | None,
        content_type: str,
        content_length_header: str | None,
    ) -> dict[str, Any]:
        client = scope.get("client")
        client_ip = client[0] if client else None

        query_string: bytes = scope.get("query_string", b"") or b""
        query_params: dict[str, str] | None = None
        if query_string:
            try:
                query_params = _redact_pairs(
                    parse_qsl(query_string.decode("latin-1"), keep_blank_values=True)
                )
            except Exception:
                query_params = None

        attrs: dict[str, Any] = {
            "method": scope.get("method"),
            # A remote app's path holds its grant, a bearer credential.
            "path": redact_grant_path(scope.get("path") or ""),
            "status_code": status_code,
            "duration_ms": duration_ms,
            "ip": client_ip,
            "user_agent": headers.get("user-agent"),
            "has_auth_header": headers.get("authorization") is not None,
            "content_type": content_type or None,
        }
        # The person acts (the event's actor); the app they act through is named
        # too: a relying app's token is bound to it (#2046).
        credential = (scope.get("state") or {}).get("nexus_credential")
        if getattr(credential, "kind", None) == "relying-app" and credential.resource:
            attrs["relying_app"] = credential.resource
        if query_params is not None:
            attrs["query_params"] = query_params

        if body_skipped_reason is not None:
            try:
                size_hint = int(content_length_header) if content_length_header else None
            except ValueError:
                size_hint = None
            if body_skipped_reason != "not_recorded" or size_hint:
                attrs["request_body"] = skipped_body(body_skipped_reason, size_hint)
        elif body_total > 0:
            fields = recorded_fields(scope.get("route"))
            kept = _kept_body(body_buf, fields) if fields and not body_truncated else None
            if kept is None:
                attrs["request_body"] = skipped_body("not_recorded", body_total)
            else:
                attrs["request_body"] = kept
                attrs["request_body_size"] = body_total
                # What the route let the log keep: read back by ``redact_recorded``.
                attrs["request_body_kept"] = sorted(fields or ())

        return attrs

"""The correlation key of a piece of work: its W3C trace id (#1864).

One key joins what a request leaves behind in each store: its spans (Traces,
Live traffic), the ``LogProcess`` events it caused (``trace_id``, stamped by
``EventService.publish()``) and its activity-log row (the ``trace_id`` attribute
of Nexus's ``http.request``). It is a W3C trace id: 32 lowercase hex digits,
not all zeros.

Where it comes from (``current_trace``):

1. the call's ``CallContext.trace_id``, when it is a W3C trace id. Nexus sets
   it for each HTTP request (``request_trace_id``); a NATS request carries it
   in its ``context`` envelope, and the server's call context takes it
   (``nats_identity.for_request``). A uuid (what a client sends when its call
   has no trace) is not a trace id and is skipped;
2. else the current OpenTelemetry span's trace id, which over NATS continues
   the caller's (``traceparent`` header, ``nats_tracing``);
3. else none.

The span id is the current span's, when that span is in the trace chosen.
Reading it costs a context variable or two: no I/O, so it is safe on the hot
path of every request. Without OpenTelemetry installed only the call's trace id
is read.
"""

from __future__ import annotations

import re
import secrets
from typing import Any

from naas_abi_core.engine.call_context import current_call_context

_otel_trace: Any
try:
    from opentelemetry import trace as _otel_trace
except ImportError:  # OpenTelemetry is optional (the ``otel`` extra)
    _otel_trace = None

_TRACE_ID = re.compile(r"[0-9a-f]{32}")
_INVALID_TRACE_ID = "0" * 32
_TRACEPARENT = re.compile(r"[0-9a-f]{2}-([0-9a-f]{32})-[0-9a-f]{16}-[0-9a-f]{2}")


def is_trace_id(value: object) -> bool:
    """Whether ``value`` is a W3C trace id (32 lowercase hex, not all zeros)."""
    return (
        isinstance(value, str)
        and _TRACE_ID.fullmatch(value) is not None
        and value != _INVALID_TRACE_ID
    )


def span_ids() -> tuple[str, str] | None:
    """(trace id, span id) of the current OpenTelemetry span, or None without
    one (or without OpenTelemetry). A span not recorded (not sampled, or no
    tracer provider continuing a remote parent) still has its ids."""
    if _otel_trace is None:
        return None
    context = _otel_trace.get_current_span().get_span_context()
    if not context.is_valid:
        return None
    return format(context.trace_id, "032x"), format(context.span_id, "016x")


def current_trace() -> tuple[str | None, str | None]:
    """(trace id, span id) of the work being done; see the module docstring."""
    span = span_ids()
    called = current_call_context().trace_id
    if is_trace_id(called):
        if span is not None and span[0] == called:
            return span
        return called, None
    if span is not None:
        return span
    return None, None


def trace_id_from_traceparent(header: str | None) -> str | None:
    """The trace id of a W3C ``traceparent`` header, or None."""
    match = _TRACEPARENT.fullmatch((header or "").strip())
    if match is None or not is_trace_id(match.group(1)):
        return None
    return match.group(1)


def new_trace_id() -> str:
    """A fresh random W3C trace id."""
    trace_id = secrets.token_hex(16)
    return trace_id if is_trace_id(trace_id) else new_trace_id()


def request_trace_id(traceparent: str | None = None) -> str:
    """The trace id of a request arriving at the edge (an HTTP request): the
    current span's (the server span continuing the request's ``traceparent``),
    else the ``traceparent`` header's (OpenTelemetry not installed), else a new
    one, so the request's records share a key even when nothing is traced."""
    span = span_ids()
    if span is not None:
        return span[0]
    return trace_id_from_traceparent(traceparent) or new_trace_id()


__all__ = [
    "current_trace",
    "is_trace_id",
    "new_trace_id",
    "request_trace_id",
    "span_ids",
    "trace_id_from_traceparent",
]

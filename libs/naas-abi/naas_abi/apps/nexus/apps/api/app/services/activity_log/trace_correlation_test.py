"""One HTTP request reaches its spans, its ``LogProcess`` events and its activity
log row by ``trace_id`` (#1864): the middlewares in main.py's order."""

from typing import ClassVar

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.core import tracing
from naas_abi.apps.nexus.apps.api.app.services.activity_log.HttpActivityLogMiddleware import (
    HttpActivityLogMiddleware,
    flush_activity_log,
)
from naas_abi.apps.nexus.apps.api.app.services.activity_log.requests import request_view
from naas_abi.apps.nexus.apps.api.app.services.auth.credentials import Credential
from naas_abi.apps.nexus.apps.api.app.services.identity_events import (
    middleware as identity_middleware,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_events.middleware import (
    RequestIdentityMiddleware,
)
from naas_abi_core.engine.correlation import is_trace_id
from naas_abi_core.services.activity_log.ActivityLogFactory import ActivityLogFactory
from naas_abi_core.services.event.adapters.secondary.EventSQLiteAdapter import (
    EventSQLiteAdapter,
)
from naas_abi_core.services.event.EventService import EventService
from naas_abi_core.services.event.ontologies.modules.EventOntology import LogProcess

TRACE = "4bf92f3577b34da6a3ce929d0e0e4736"
TRACEPARENT = f"00-{TRACE}-00f067aa0ba902b7-01"


class ThingDone(LogProcess):
    _class_uri: ClassVar[str] = "http://example.org/ThingDone"
    _property_uris: ClassVar[dict] = {}


def _app(tmp_path, *, traced: bool):
    log = ActivityLogFactory.ActivityLogServiceSqlite(data_dir=str(tmp_path / "log"))
    events = EventService(adapter=EventSQLiteAdapter(str(tmp_path / "events.sqlite")))
    app = FastAPI()
    app.state.activity_log_service = log

    @app.post("/api/things")
    def _do() -> dict:
        events.publish(ThingDone())
        return {"ok": True}

    # As in main.py, innermost first.
    app.add_middleware(HttpActivityLogMiddleware)
    app.add_middleware(RequestIdentityMiddleware)
    if traced:
        app.add_middleware(tracing.TracingMiddleware)
    return app, log, events


def _row_and_event(app, log, events, actor: str = "api"):
    flush_activity_log(app)
    [row] = log.query(actor)
    [event] = events.query()
    return row, event


@pytest.fixture
def spans(monkeypatch):
    pytest.importorskip("opentelemetry.sdk")
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(tracing, "_tracer", lambda: provider.get_tracer("test"))
    return exporter


def test_a_request_its_span_its_events_and_its_row_share_one_trace_id(tmp_path, spans, monkeypatch):
    async def signed_in(headers, path, method="GET"):
        return Credential(kind="session", user_id="user-123"), None

    monkeypatch.setattr(identity_middleware, "verified_credential", signed_in)
    app, log, events = _app(tmp_path, traced=True)

    TestClient(app).post(
        "/api/things", headers={"X-Request-Id": "req-1", "Authorization": "Bearer t"}
    )

    (span,) = spans.get_finished_spans()
    trace_id = format(span.context.trace_id, "032x")
    span_id = format(span.context.span_id, "016x")
    row, event = _row_and_event(app, log, events, actor="user-123")
    assert row.attributes["trace_id"] == trace_id
    assert row.attributes["span_id"] == span_id
    assert (event.trace_id, event.span_id) == (trace_id, span_id)
    # The client's id stays the row's correlation id; the Requests page shows the trace.
    assert row.correlation_id == "req-1"
    assert request_view(row)["trace_id"] == trace_id
    # One actor form: the row's actor and the event's are the call's principal id.
    assert row.actor_id == event.actor_id == event.actor_user_id == "user-123"


def test_an_incoming_traceparent_is_the_trace_of_all_three(tmp_path, spans):
    app, log, events = _app(tmp_path, traced=True)

    TestClient(app).post("/api/things", headers={"traceparent": TRACEPARENT})

    (span,) = spans.get_finished_spans()
    assert format(span.context.trace_id, "032x") == TRACE
    row, event = _row_and_event(app, log, events)
    assert row.attributes["trace_id"] == event.trace_id == TRACE


def test_untraced_the_request_still_gets_one_key(tmp_path, monkeypatch):
    """Without OpenTelemetry the request gets a trace id of its own, which its
    events and its row share (and its NATS calls carry, in their envelope)."""
    from naas_abi_core.engine import correlation

    monkeypatch.setattr(correlation, "_otel_trace", None)
    app, log, events = _app(tmp_path, traced=False)

    TestClient(app).post("/api/things")

    row, event = _row_and_event(app, log, events)
    assert is_trace_id(row.attributes["trace_id"])
    assert event.trace_id == row.attributes["trace_id"]
    assert "span_id" not in row.attributes and event.span_id is None


def test_untraced_an_incoming_traceparent_still_names_the_trace(tmp_path, monkeypatch):
    from naas_abi_core.engine import correlation

    monkeypatch.setattr(correlation, "_otel_trace", None)
    app, log, events = _app(tmp_path, traced=False)

    TestClient(app).post("/api/things", headers={"traceparent": TRACEPARENT})

    row, event = _row_and_event(app, log, events)
    assert row.attributes["trace_id"] == event.trace_id == TRACE

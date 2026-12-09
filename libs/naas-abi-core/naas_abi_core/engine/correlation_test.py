from dataclasses import replace

import pytest
from naas_abi_core.engine import correlation
from naas_abi_core.engine.call_context import (
    ANONYMOUS,
    current_call_context,
    use_call_context,
)
from naas_abi_core.engine.correlation import (
    current_trace,
    is_trace_id,
    new_trace_id,
    request_trace_id,
    trace_id_from_traceparent,
)

TRACE = "4bf92f3577b34da6a3ce929d0e0e4736"
OTHER = "a" * 32
SPAN = "00f067aa0ba902b7"
TRACEPARENT = f"00-{TRACE}-{SPAN}-01"


@pytest.fixture
def tracer():
    pytest.importorskip("opentelemetry.sdk")
    from opentelemetry.sdk.trace import TracerProvider

    return TracerProvider().get_tracer("test")


def _ids(span) -> tuple[str, str]:
    context = span.get_span_context()
    return format(context.trace_id, "032x"), format(context.span_id, "016x")


def test_a_trace_id_is_32_lowercase_hex_and_not_all_zeros():
    assert is_trace_id(TRACE)
    assert not is_trace_id("0" * 32)
    assert not is_trace_id(TRACE.upper())
    assert not is_trace_id("123e4567-e89b-12d3-a456-426614174000")  # a uuid
    assert not is_trace_id(None)
    assert not is_trace_id("")


def test_a_traceparent_names_its_trace():
    assert trace_id_from_traceparent(TRACEPARENT) == TRACE
    assert trace_id_from_traceparent(f"00-{'0' * 32}-{SPAN}-01") is None
    assert trace_id_from_traceparent("garbage") is None
    assert trace_id_from_traceparent(None) is None


def test_new_trace_ids_are_trace_ids_and_differ():
    first, second = new_trace_id(), new_trace_id()
    assert is_trace_id(first) and is_trace_id(second)
    assert first != second


def test_no_trace_outside_a_call_and_a_span():
    assert current_trace() == (None, None)


def test_the_current_span_names_the_trace(tracer):
    with tracer.start_as_current_span("work") as span:
        assert current_trace() == _ids(span)


def test_the_calls_trace_id_wins_and_keeps_a_span_in_that_trace(tracer):
    with (
        tracer.start_as_current_span("elsewhere"),
        use_call_context(replace(ANONYMOUS, trace_id=OTHER)),
    ):
        # The span is in another trace: the call's is kept, without a span.
        assert current_trace() == (OTHER, None)
    with tracer.start_as_current_span("work") as span:
        trace_id, _ = _ids(span)
        with use_call_context(replace(ANONYMOUS, trace_id=trace_id)):
            assert current_trace() == _ids(span)


def test_a_call_trace_id_that_is_not_a_trace_id_is_skipped(tracer):
    # What an RPC client sends when its call has no trace: a uuid.
    uuid = "123e4567-e89b-12d3-a456-426614174000"
    with use_call_context(replace(ANONYMOUS, trace_id=uuid)):
        assert current_trace() == (None, None)
        with tracer.start_as_current_span("work") as span:
            assert current_trace() == _ids(span)


def test_without_opentelemetry_the_call_names_the_trace(monkeypatch):
    monkeypatch.setattr(correlation, "_otel_trace", None)
    with use_call_context(replace(current_call_context(), trace_id=TRACE)):
        assert current_trace() == (TRACE, None)


def test_a_request_takes_its_span_else_its_traceparent_else_a_new_trace(
    tracer, monkeypatch
):
    with tracer.start_as_current_span("GET /api/x") as span:
        assert request_trace_id(f"00-{OTHER}-{SPAN}-01") == _ids(span)[0]
    assert request_trace_id(TRACEPARENT) == TRACE  # no span here
    fresh = request_trace_id(None)
    assert is_trace_id(fresh) and fresh != TRACE
    monkeypatch.setattr(correlation, "_otel_trace", None)
    assert request_trace_id(TRACEPARENT) == TRACE


def test_a_remote_parent_continued_without_a_tracer_provider_names_the_trace():
    """An engine with OpenTelemetry but no tracer provider still continues the
    caller's trace (a non-recording span holds the parent's ids)."""
    otel = pytest.importorskip("opentelemetry")
    from opentelemetry import propagate, trace

    assert otel is not None
    context = propagate.extract({"traceparent": TRACEPARENT})
    with trace.NoOpTracer().start_as_current_span("served", context=context):
        assert current_trace() == (TRACE, SPAN)


def test_a_nats_requests_envelope_names_the_trace_of_the_call_it_serves():
    """Over NATS the caller's trace id travels in the request's ``context``
    envelope: the served call (``for_request``) carries it, so what the engine
    records for it shares the key, traced or not."""
    pytest.importorskip("naas_abi_proto")
    from naas_abi_core.engine.nats_identity import for_request
    from naas_abi_core.proto.activity_log.v1 import activity_log_pb2
    from naas_abi_core.proto.common.v1 import common_pb2

    request = activity_log_pb2.RecordManyRequest(
        context=common_pb2.CallContext(trace_id=TRACE)
    )
    with use_call_context(for_request(ANONYMOUS, request)):
        assert current_trace() == (TRACE, None)

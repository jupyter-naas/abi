"""In-process IAM calls in a Nexus request share the request trace."""

import pytest
from naas_abi.apps.nexus.apps.api.app.services.iam import runtime
from naas_abi.apps.nexus.apps.api.app.services.iam_admin.adapters.secondary.engine import (
    EngineIamGateway,
)
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam import roles
from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import IAMStoreMemory
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.names import PLATFORM
from naas_abi_sdk import telemetry

pytest.importorskip("opentelemetry.sdk")

from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode


def test_gateway_traces_each_user_and_api_call_under_the_request(monkeypatch):
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = provider.get_tracer("test")
    monkeypatch.setattr(telemetry, "_tracer", lambda: tracer)

    iam = IAMService(IAMStoreMemory())
    iam.bootstrap()
    with as_service_account("engine"):
        user = iam.ensure_user("https://idp.example", "admin")
        iam.attach_policy(roles.PLATFORM_ADMIN, user.id, None)
    monkeypatch.setattr(runtime, "iam", lambda: iam)
    gateway = EngineIamGateway()

    with tracer.start_as_current_span("request") as request:
        caller = gateway.bind(user.id)
        assert caller.grantable(PLATFORM)
        assert caller.authorize("iam:ListPolicies", "abi:iam:policy/example").allowed
        caller.list_policies()
        assert caller.list_attachments(principal_id=user.id)
        assert gateway.principal(user.id) == user
        assert gateway.policy("missing") is None

    spans = [s for s in exporter.get_finished_spans() if s.name.startswith("iam/")]
    assert [s.name for s in spans] == [
        "iam/grantable",
        "iam/authorize",
        "iam/list_policies",
        "iam/list_attachments",
        "iam/get_principal",
        "iam/get_policy",
    ]
    assert all(
        s.kind is SpanKind.INTERNAL and s.parent == request.get_span_context() for s in spans
    )
    assert spans[-1].status.status_code is StatusCode.ERROR

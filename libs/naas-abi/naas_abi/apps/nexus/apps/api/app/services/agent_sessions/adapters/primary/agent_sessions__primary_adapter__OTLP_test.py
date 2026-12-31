"""The OCSF receiver's ASGI layer: served only when a receiver is configured,
POST only, the token before the body (401), the body limit while it is read
(413), and the receiver's answer otherwise. The records themselves are
tested in ``naas_abi_core`` (``agent_session_sandbox_audit_test``)."""

from __future__ import annotations

import asyncio
import json
import secrets
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary import (
    agent_sessions__primary_adapter__OTLP as OTLP,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary.agent_sessions__primary_adapter__OTLP import (
    OcsfReceiverMiddleware,
)
from naas_abi_core import logger
from naas_abi_core.engine.engine_configuration.EngineConfiguration_AgentSessionService import (
    OcsfReceiverConfiguration,
)
from naas_abi_core.services.agent_session.adapters.secondary.SandboxPolicyStoreInMemoryAdapter import (
    SandboxPolicyStoreInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.SandboxPolicyWriterInMemoryAdapter import (
    SandboxPolicyWriterInMemoryAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import SystemClock
from naas_abi_core.services.agent_session.sandbox_audit import OtlpLogs
from naas_abi_core.services.agent_session.sandbox_audit.SandboxAuditReceiver import (
    PROTOBUF,
    SandboxAuditReceiver,
    SandboxAuditSettings,
)
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    Placement,
)
from naas_abi_core.services.agent_session.testing import ocsf_samples as samples

SANDBOX = "6b1f2c3d-0000-4000-8000-00000000000a"
LIMIT = 64 * 1024
PATH = "/otlp/openshell/v1/logs"


class Log:
    def __init__(self) -> None:
        self.events: list[Any] = []

    def record(self, event: Any) -> None:
        self.events.append(event)


class Setup:
    def __init__(self, configured: bool = True) -> None:
        self.token = secrets.token_urlsafe(24)  # a fake token, made for this run
        writer = SandboxPolicyWriterInMemoryAdapter()
        writer.add(
            "w-org-ws.agent-a",
            Placement(organization="org-1", workspace="ws-1"),
            owner="alice",
            backend_id=SANDBOX,
        )
        self.log = Log()
        self.receiver = SandboxAuditReceiver(
            SandboxAuditSettings(
                path="/otlp/openshell", token_secret="OTLP_TOKEN", max_body_bytes=LIMIT
            ),
            writer=writer,
            store=SandboxPolicyStoreInMemoryAdapter(),
            clock=SystemClock(),
            activity_log=lambda: self.log,
        )
        self.receiver.use_secrets(lambda name: self.token if name == "OTLP_TOKEN" else None)
        self.reached_app: list[str] = []
        app = FastAPI()

        @app.post("/api/echo")
        def echo() -> dict[str, str]:
            self.reached_app.append("echo")
            return {"ok": "yes"}

        app.add_middleware(
            OcsfReceiverMiddleware,
            receiver_of=lambda: self.receiver if configured else None,
        )
        self.client = TestClient(app)

    def post(self, body: bytes, token: str | None = "", **headers: str):
        sent = {"content-type": PROTOBUF, **headers}
        if token is not None:
            sent["authorization"] = f"Bearer {self.token if token == '' else token}"
        return self.client.post(PATH, content=body, headers=sent)


def batch(*records: dict[str, Any]) -> bytes:
    return OtlpLogs.encode_request([(json.dumps(r), {}) for r in records])


@pytest.fixture
def setup() -> Setup:
    return Setup()


def test_not_served_unless_configured():
    unconfigured = Setup(configured=False)
    assert unconfigured.post(batch(samples.network(SANDBOX))).status_code == 404
    assert unconfigured.log.events == []


@pytest.fixture
def warnings() -> Iterator[list[str]]:
    lines: list[str] = []
    sink = logger.add(lambda message: lines.append(str(message)), level="WARNING")
    yield lines
    logger.remove(sink)


def test_an_export_with_no_receiver_is_said_once(warnings):
    """The gateway drops the records of a 404 after its tries: the log names the
    missing setting, and not once for each batch."""
    unconfigured = Setup(configured=False)
    for _ in range(3):
        assert unconfigured.post(batch(samples.network(SANDBOX))).status_code == 404
    (line,) = warnings
    assert PATH in line and "services.agent_session.ocsf_receiver" in line
    assert unconfigured.token not in line


def test_a_call_to_another_path_does_not_hide_the_gateway_s(warnings):
    """Anyone can call any path with no token: the gateway's own path is still
    logged, and the number of logged paths has a limit."""
    unconfigured = Setup(configured=False)
    sent = {"content-type": PROTOBUF}
    for n in range(40):
        unconfigured.client.post(f"/x{n}/v1/logs", content=b"", headers=sent)
    assert len(warnings) == OTLP.MISSED_PATHS
    assert unconfigured.post(batch(samples.network(SANDBOX))).status_code == 404
    assert len(warnings) == OTLP.MISSED_PATHS + 1 and PATH in warnings[-1]


def test_an_export_is_said_again_after_its_time(warnings, monkeypatch):
    unconfigured = Setup(configured=False)
    unconfigured.post(b"")
    monkeypatch.setattr(OTLP, "MISSED_SECONDS", 0.0)
    unconfigured.post(b"")
    assert len(warnings) == 2


def test_the_default_path_is_the_configuration_s():
    default = OcsfReceiverConfiguration.model_fields["path"].default
    assert OTLP.DEFAULT_LOGS_PATH == f"{default}/v1/logs"


def test_an_export_to_another_path_names_the_receiver_s(setup, warnings):
    sent = {"content-type": PROTOBUF, "authorization": f"Bearer {setup.token}"}
    response = setup.client.post("/otlp/other/v1/logs", content=b"", headers=sent)
    assert response.status_code == 404
    (line,) = warnings
    assert "/otlp/other/v1/logs" in line and PATH in line


def test_other_requests_are_not_said(setup, warnings):
    setup.client.post("/api/echo")
    setup.client.post("/otlp/other/v1/logs", content=b"{}", headers={"content-type": "text/plain"})
    setup.client.get("/otlp/other/v1/logs")
    assert warnings == []


def test_other_paths_go_on_to_nexus(setup):
    response = setup.client.post("/api/echo")
    assert response.status_code == 200
    assert setup.reached_app == ["echo"]


def test_post_only(setup):
    response = setup.client.get(PATH)
    assert response.status_code == 405
    assert response.headers["allow"] == "POST"


def test_a_record_is_received(setup):
    response = setup.post(batch(samples.network(SANDBOX)))
    assert response.status_code == 200
    assert response.headers["content-type"] == PROTOBUF
    assert OtlpLogs.decode_response(response.content) == (0, "")
    (event,) = setup.log.events
    assert event.event_type == "sandbox.network.denied"
    assert setup.reached_app == []


def test_401_without_the_right_token(setup):
    for token in (None, "wrong", setup.token + "x"):
        response = setup.post(batch(samples.network(SANDBOX)), token=token)
        assert response.status_code == 401
        assert setup.token not in response.text
    assert setup.log.events == []


def test_413_over_the_limit(setup):
    big = samples.network(SANDBOX) | {"padding": "x" * LIMIT}
    assert setup.post(batch(big)).status_code == 413

    def chunks():  # no content-length: the limit holds while the body is read
        body = batch(big)
        for start in range(0, len(body), 8192):
            yield body[start : start + 8192]

    response = setup.client.post(
        PATH,
        content=chunks(),
        headers={"content-type": PROTOBUF, "authorization": f"Bearer {setup.token}"},
    )
    assert response.status_code == 413
    assert setup.log.events == []


def test_a_bad_body_gets_400(setup):
    assert setup.post(b"\xff\xff\xff not protobuf").status_code == 400


def test_an_unexpected_error_gets_an_otlp_503(setup):
    def broken(**_: Any):
        raise RuntimeError("an unexpected failure")

    setup.receiver.receive = broken  # type: ignore[method-assign]
    response = setup.post(batch(samples.network(SANDBOX)))
    assert response.status_code == 503
    assert response.headers["content-type"] == PROTOBUF
    assert b"unavailable" in response.content  # a google.rpc.Status message
    assert "an unexpected failure" not in response.text


def test_a_client_that_goes_away_gets_no_answer_and_nothing_is_used(setup):
    received: list[bytes] = []
    setup.receiver.receive = lambda **kw: received.append(kw["body"])  # type: ignore[method-assign]
    middleware = OcsfReceiverMiddleware(app=None, receiver_of=lambda: setup.receiver)  # type: ignore[arg-type]
    messages = [
        {"type": "http.request", "body": batch(samples.network(SANDBOX))[:20], "more_body": True},
        {"type": "http.disconnect"},
    ]
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return messages.pop(0)

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    scope = {
        "type": "http",
        "method": "POST",
        "path": PATH,
        "headers": [
            (b"content-type", PROTOBUF.encode()),
            (b"authorization", f"Bearer {setup.token}".encode()),
        ],
    }
    asyncio.run(middleware(scope, receive, send))
    assert sent == []
    assert received == []

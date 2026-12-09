"""The Anthropic usage reader, on a mock transport."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import httpx
import pytest

from naas_abi_core.services.agent_session.adapters.secondary.LoginUsageReaderAdapters import (
    MAX_ANSWER_BYTES,
    OAUTH_BETA,
    USAGE_URL,
    LoginUsageReaderAnthropicAdapter,
)
from naas_abi_core.services.agent_session.LoginPorts import (
    CLAUDE_CODE_TOKEN,
    UsageStatus,
)
from naas_abi_core.services.agent_session.tests.agent_session__login_sealer__generic_test import (
    fake_token,
)
from naas_abi_core.services.agent_session.tests.agent_session__login_usage__generic_test import (
    GenericLoginUsageReaderTest,
)

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
ANSWER = {
    "five_hour": {"utilization": 42.0, "resets_at": "2026-12-07T15:00:00+00:00"},
    "seven_day": {"utilization": 7, "resets_at": "2026-12-12T09:00:00Z"},
    "seven_day_opus": None,
    "seven_day_sonnet": {"utilization": None, "resets_at": None},
    "extra_usage": {"is_enabled": True, "monthly_limit": 5000},
    "something_new": {"utilization": 99},
}
SCOPE_ERROR = {
    "type": "error",
    "error": {
        "type": "permission_error",
        "message": "OAuth token does not meet scope requirement user:profile",
    },
}


class Recorder:
    """A mock vendor: one answer, and every request it got."""

    def __init__(
        self, status: int = 200, body: object = ANSWER, **headers: str
    ) -> None:
        self.status, self.body, self.headers = status, body, headers
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        content = (
            self.body
            if isinstance(self.body, bytes)
            else json.dumps(self.body).encode()
        )
        return httpx.Response(self.status, content=content, headers=self.headers)


def anthropic(recorder) -> LoginUsageReaderAnthropicAdapter:
    return LoginUsageReaderAnthropicAdapter(
        transport=httpx.MockTransport(recorder), clock=lambda: NOW
    )


class TestAnthropicReader(GenericLoginUsageReaderTest):
    @pytest.fixture
    def ok_reader(self):
        return anthropic(Recorder())

    @pytest.fixture
    def rejected_reader(self):
        return anthropic(Recorder(401, {"error": {"type": "authentication_error"}}))


def test_the_request_sends_the_bearer_and_the_beta_header_only_to_the_endpoint():
    recorder = Recorder()
    result = anthropic(recorder).read(CLAUDE_CODE_TOKEN, fake_token())
    assert result.status == UsageStatus.OK
    (request,) = recorder.requests
    assert str(request.url) == USAGE_URL and request.method == "GET"
    assert request.headers["authorization"] == "Bearer " + fake_token().reveal()
    assert request.headers["anthropic-beta"] == OAUTH_BETA


def test_only_the_known_fields_are_read():
    reading = anthropic(Recorder()).read(CLAUDE_CODE_TOKEN, fake_token()).reading
    assert reading is not None
    assert [w.name for w in reading.windows] == ["five_hour", "seven_day"]
    assert reading.window("five_hour").utilization == 42.0
    assert reading.window("five_hour").resets_at == datetime(
        2026, 12, 7, 15, tzinfo=UTC
    )
    assert reading.window("seven_day").resets_at == datetime(
        2026, 12, 12, 9, tzinfo=UTC
    )
    assert reading.extra_usage is True
    assert reading.read_at == NOW


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (401, {"error": {"type": "authentication_error"}}, UsageStatus.REJECTED),
        (
            403,
            {"error": {"type": "permission_error", "message": "no"}},
            UsageStatus.REJECTED,
        ),
        (403, SCOPE_ERROR, UsageStatus.NO_SCOPE),
        (403, b"not json", UsageStatus.REJECTED),
        (429, {"error": {"type": "rate_limit_error"}}, UsageStatus.UNAVAILABLE),
        (500, {}, UsageStatus.UNAVAILABLE),
        (200, b"not json", UsageStatus.UNAVAILABLE),
        (200, [1, 2], UsageStatus.UNAVAILABLE),
    ],
)
def test_each_answer_has_its_status(status, body, expected):
    result = anthropic(Recorder(status, body)).read(CLAUDE_CODE_TOKEN, fake_token())
    assert result.status == expected
    assert (result.reading is not None) == (expected == UsageStatus.OK)


def test_a_redirect_is_not_followed():
    recorder = Recorder(302, {}, location="https://elsewhere.example/usage")
    result = anthropic(recorder).read(CLAUDE_CODE_TOKEN, fake_token())
    assert result.status == UsageStatus.UNAVAILABLE
    assert len(recorder.requests) == 1  # the bearer went nowhere else


def test_an_answer_over_one_mebibyte_is_not_read():
    body = (
        b'{"five_hour": {"utilization": 1}, "pad": "' + b"x" * MAX_ANSWER_BYTES + b'"}'
    )
    result = anthropic(Recorder(200, body)).read(CLAUDE_CODE_TOKEN, fake_token())
    assert result.status == UsageStatus.UNAVAILABLE


def test_no_answer_is_unavailable_and_logs_no_token(caplog):
    from naas_abi_core import logger

    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out", request=request)

    lines: list[str] = []
    sink = logger.add(lambda message: lines.append(str(message)), level="DEBUG")
    try:
        result = LoginUsageReaderAnthropicAdapter(
            transport=httpx.MockTransport(fail)
        ).read(CLAUDE_CODE_TOKEN, fake_token())
    finally:
        logger.remove(sink)
    assert result.status == UsageStatus.UNAVAILABLE
    assert lines and all(fake_token().reveal() not in line for line in lines)


def test_another_kind_is_not_read():
    recorder = Recorder()
    result = anthropic(recorder).read("another_kind", fake_token())
    assert result.status == UsageStatus.UNAVAILABLE and recorder.requests == []

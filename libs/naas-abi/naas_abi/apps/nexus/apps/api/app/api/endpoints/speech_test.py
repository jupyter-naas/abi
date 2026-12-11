"""Unit tests for speech text preparation, language routing, and auth (no network)."""

from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.api.endpoints import speech
from naas_abi.apps.nexus.apps.api.app.api.endpoints.speech import (
    MAX_INPUT_CHARS,
    detect_speech_language,
    prepare_speech_text,
    router,
)
from naas_abi.apps.nexus.apps.api.app.core.config import FeatureFlagsConfig
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam


def test_prepare_speech_text_strips_markdown() -> None:
    raw = "# Title\n\n**Hello** [Naas](https://naas.ai) and `code`\n\n```python\nprint(1)\n```"
    assert prepare_speech_text(raw) == "Title Hello Naas and code."


def test_prepare_speech_text_truncates() -> None:
    raw = "a" * (MAX_INPUT_CHARS + 50)
    out = prepare_speech_text(raw)
    assert len(out) == MAX_INPUT_CHARS
    assert out.endswith("...")


def test_prepare_speech_text_empty() -> None:
    assert prepare_speech_text("   ") == ""
    assert prepare_speech_text("```\nonly code\n```") == ""


def test_detect_speech_language_french() -> None:
    text = "Bonjour Jeremy. Je t'entends parfaitement. Je vais très bien, merci."
    assert detect_speech_language(text) == "fr"


def test_detect_speech_language_english() -> None:
    text = "Hello Jeremy. I hear you perfectly. I am doing very well, thank you."
    assert detect_speech_language(text) == "en"


async def _no_db() -> AsyncIterator[None]:
    yield None


def test_unauthenticated_post_speech_returns_401() -> None:
    app = FastAPI()
    app.include_router(router, prefix="/api/speech")
    app.dependency_overrides[get_db] = _no_db
    response = TestClient(app).post("/api/speech", json={})
    assert response.status_code == 401
    assert "Authorization" not in response.request.headers


def _signed_in_client(user_id: str) -> TestClient:
    from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
        User,
        get_current_user_required,
    )

    app = FastAPI()
    app.include_router(router, prefix="/api/speech")
    app.dependency_overrides[get_current_user_required] = lambda: User.model_construct(
        id=user_id, email="u@example.com"
    )
    return TestClient(app)


@pytest.mark.parametrize("user", ["viewer", "member", "admin", "owner"])
def test_every_role_may_read_aloud(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch, user: str
) -> None:
    # No backend configured: the answer is the route's own, past authorization.
    monkeypatch.setattr(speech, "resolve_speech_backend", lambda: None)

    response = _signed_in_client(user).post("/api/speech", json={"text": "hello"})

    assert response.status_code == 500
    assert "No speech API key" in response.json()["error"]


def test_a_user_with_no_workspace_may_not_use_speech(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(speech, "resolve_speech_backend", lambda: pytest.fail("reached"))

    response = _signed_in_client("stranger").post("/api/speech", json={"text": "hello"})

    assert response.status_code == 403


def test_the_workspace_named_by_the_client_decides(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch
) -> None:
    team.workspace("org-1", "ws-2")
    monkeypatch.setattr(speech, "resolve_speech_backend", lambda: None)
    client = _signed_in_client("member")

    assert client.post("/api/speech?workspace_id=ws-1", json={"text": "hello"}).status_code == 500
    assert client.post("/api/speech?workspace_id=ws-2", json={"text": "hello"}).status_code == 403
    assert client.post("/api/speech/?workspace_id=ws-2", json={"text": "hello"}).status_code == 403


def test_speech_needs_the_chat_feature(monkeypatch: pytest.MonkeyPatch) -> None:
    flags = FeatureFlagsConfig(
        enabled_features=["files"], role_baseline={"owner": ["files"], "member": ["files"]}
    )
    nexus = NexusIam(flags)
    nexus.grant("member", "member", nexus.workspace("org-1", "ws-1"))
    monkeypatch.setattr(speech, "resolve_speech_backend", lambda: pytest.fail("reached"))

    with nexus.installed():
        response = _signed_in_client("member").post("/api/speech", json={"text": "hello"})

    assert response.status_code == 403


# -- #904 Cn7: the provider's answer and errors stay in the server log -------------------------


def _upstream(monkeypatch: pytest.MonkeyPatch, handler) -> None:
    import httpx

    real = httpx.AsyncClient
    monkeypatch.setattr(
        speech.httpx,
        "AsyncClient",
        lambda **kwargs: real(transport=httpx.MockTransport(handler), **kwargs),
    )
    monkeypatch.setattr(
        speech,
        "resolve_speech_backend",
        lambda: ("https://tts.example/v1/audio/speech", "sk-test", "tts-1", "alloy"),
    )
    monkeypatch.setattr(speech, "_secret", lambda name: None)


def test_a_provider_refusal_is_not_relayed(team: NexusIam, monkeypatch) -> None:
    import httpx

    _upstream(
        monkeypatch,
        lambda request: httpx.Response(
            401, text='{"error": "key sk-live-upstream-secret refused"}'
        ),
    )

    response = _signed_in_client("member").post("/api/speech", json={"text": "hello"})

    # Not the provider's 401 either: the web app would read it as its own session ending.
    assert response.status_code == 502
    assert "upstream-secret" not in response.text
    assert "detail" not in response.json()


def test_a_network_error_names_no_host(team: NexusIam, monkeypatch) -> None:
    import httpx

    def refuse(request):
        raise httpx.ConnectError("[Errno -2] Name or service not known: tts.internal.svc")

    _upstream(monkeypatch, refuse)

    response = _signed_in_client("member").post("/api/speech", json={"text": "hello"})

    assert response.status_code == 502
    assert "internal" not in response.text


# ---- Usage limits (#904, C10) ----

_OPENROUTER = (
    "https://openrouter.ai/api/v1/audio/speech",
    "sk-or-test",
    "hexgrad/kokoro-82m",
    "af_heart",
)


def _provider(monkeypatch: pytest.MonkeyPatch) -> list:
    """The speech provider, answering every call with audio; returns the calls."""
    import httpx

    calls: list = []
    real = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, content=b"mp3", headers={"content-type": "audio/mpeg"})

    monkeypatch.setattr(speech, "resolve_speech_backend", lambda: _OPENROUTER)
    monkeypatch.setattr(speech, "_secret", lambda name: None)
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw)
    )
    return calls


def _limits(monkeypatch: pytest.MonkeyPatch, **values) -> None:
    from naas_abi.apps.nexus.apps.api.app.core import config
    from naas_abi.apps.nexus.usage_limits_config import UsageLimitsConfig

    monkeypatch.setattr(config.settings, "usage_limits", UsageLimitsConfig(**values))


def test_past_the_speech_rate_the_route_returns_429(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch
) -> None:
    from naas_abi.apps.nexus.usage_limits_config import RequestRate

    calls = _provider(monkeypatch)
    _limits(monkeypatch, speech_per_user=RequestRate(requests=2, window_seconds=60))
    client = _signed_in_client("member")

    assert client.post("/api/speech", json={"text": "hello"}).status_code == 200
    assert client.post("/api/speech", json={"text": "hello"}).status_code == 200
    refused = client.post("/api/speech", json={"text": "hello"})

    assert refused.status_code == 429
    assert refused.headers["Retry-After"]
    assert len(calls) == 2
    # Another user has a rate of their own.
    assert _signed_in_client("viewer").post("/api/speech", json={"text": "hi"}).status_code == 200


def test_past_the_daily_speech_budget_the_route_returns_429(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _provider(monkeypatch)
    _limits(monkeypatch, speech_chars_per_user_per_day=10)
    client = _signed_in_client("member")

    assert client.post("/api/speech", json={"text": "hello there friend"}).status_code == 200
    assert client.post("/api/speech", json={"text": "hello"}).status_code == 429
    assert len(calls) == 1


def test_an_unknown_speech_model_is_refused(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _provider(monkeypatch)

    response = _signed_in_client("member").post(
        "/api/speech", json={"text": "hello", "model": "openai/gpt-5-pro"}
    )

    assert response.status_code == 400
    assert calls == []


def test_the_default_and_configured_speech_models_are_accepted(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _provider(monkeypatch)
    _limits(monkeypatch, speech_models=["openai/gpt-4o-mini-tts"])
    client = _signed_in_client("member")

    for model in ("hexgrad/kokoro-82m", "microsoft/mai-voice-2", "openai/gpt-4o-mini-tts"):
        response = client.post("/api/speech", json={"text": "hello", "model": model})
        assert response.status_code == 200, model
    assert len(calls) == 3


def test_speech_text_is_bounded(team: NexusIam, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _provider(monkeypatch)

    response = _signed_in_client("member").post("/api/speech", json={"text": "a" * 100_001})

    assert response.status_code == 422
    assert calls == []


def test_a_refused_request_prepares_no_text(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch
) -> None:
    from naas_abi.apps.nexus.usage_limits_config import RequestRate

    _provider(monkeypatch)
    _limits(monkeypatch, speech_per_user=RequestRate(requests=1, window_seconds=60))
    prepared: list[int] = []
    real = speech.prepare_speech_text
    monkeypatch.setattr(
        speech, "prepare_speech_text", lambda raw: prepared.append(len(raw)) or real(raw)
    )
    client = _signed_in_client("member")

    assert client.post("/api/speech", json={"text": "hello"}).status_code == 200
    assert client.post("/api/speech", json={"text": "hello"}).status_code == 429
    assert prepared == [5]


def test_only_a_bounded_prefix_of_the_text_is_prepared(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch
) -> None:
    _provider(monkeypatch)
    prepared: list[int] = []
    real = speech.prepare_speech_text
    monkeypatch.setattr(
        speech, "prepare_speech_text", lambda raw: prepared.append(len(raw)) or real(raw)
    )

    response = _signed_in_client("member").post("/api/speech", json={"text": "word " * 20_000})

    assert response.status_code == 200
    assert prepared == [speech.MAX_PREPARED_CHARS]
    assert speech.MAX_PREPARED_CHARS <= 4 * MAX_INPUT_CHARS

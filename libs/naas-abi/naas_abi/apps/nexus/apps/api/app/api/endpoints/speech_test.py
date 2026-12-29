"""Read aloud's route: who may use it, and what it answers (no network)."""

from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.api.endpoints import speech
from naas_abi.apps.nexus.apps.api.app.api.endpoints.speech import router
from naas_abi.apps.nexus.apps.api.app.core.config import FeatureFlagsConfig
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.voice.adapters.secondary.registry_models import (
    RegistryVoiceModels,
)
from naas_abi.apps.nexus.apps.api.app.services.voice.service import VoiceService
from naas_abi.apps.nexus.apps.api.app.services.voice.testing import speech_model
from naas_abi_core.models.Audio import (
    ModelBusyError,
    ModelProviderError,
    ModelProviderTimeoutError,
)
from naas_abi_core.services.model_registry.ModelRegistryService import ModelRegistryService


def _use(monkeypatch: pytest.MonkeyPatch, model=None) -> None:
    """The engine's registry holds ``model`` as its default, or nothing."""
    registry = ModelRegistryService(default_speech_model="mouth" if model else None)
    if model:
        registry.register("mouth", model)
    models = RegistryVoiceModels(lambda: registry, lambda name: None)
    monkeypatch.setattr(speech, "voice_service", lambda: VoiceService([models]))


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
    # No model configured: the answer is the route's own, past authorization.
    _use(monkeypatch)

    response = _signed_in_client(user).post("/api/speech", json={"text": "hello"})

    assert response.status_code == 500
    assert "default_speech_model" in response.json()["error"]


def test_a_user_with_no_workspace_may_not_use_speech(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(speech, "voice_service", lambda: pytest.fail("reached"))

    response = _signed_in_client("stranger").post("/api/speech", json={"text": "hello"})

    assert response.status_code == 403


def test_the_workspace_named_by_the_client_decides(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch
) -> None:
    team.workspace("org-1", "ws-2")
    _use(monkeypatch)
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
    monkeypatch.setattr(speech, "voice_service", lambda: pytest.fail("reached"))

    with nexus.installed():
        response = _signed_in_client("member").post("/api/speech", json={"text": "hello"})

    assert response.status_code == 403


def test_a_text_is_read_aloud(team: NexusIam, monkeypatch: pytest.MonkeyPatch) -> None:
    model = speech_model("hexgrad/kokoro-82m", "openai")
    _use(monkeypatch, model)
    client = _signed_in_client("member")

    response = client.post("/api/speech", json={"text": "**Hello**"})

    assert response.status_code == 200
    assert response.content == b"mp3"
    assert response.headers["content-type"] == "audio/mpeg"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-tts-model"] == "hexgrad/kokoro-82m"
    assert response.headers["x-tts-voice"] == "heart"
    assert response.headers["x-tts-language"] == "en"
    assert model.model.calls == [("Hello.", "heart", False)]


def test_what_a_client_may_not_ask(team: NexusIam, monkeypatch: pytest.MonkeyPatch) -> None:
    _use(monkeypatch, speech_model())
    client = _signed_in_client("member")

    nothing = client.post("/api/speech", json={"text": "```\ncode\n```"})
    assert (nothing.status_code, nothing.json()["error"]) == (400, "No speakable text provided")
    unknown = client.post("/api/speech", json={"text": "hello", "model": "org/costly"})
    assert (unknown.status_code, unknown.json()["error"]) == (
        400,
        "Unknown speech model: org/costly",
    )


@pytest.mark.parametrize("provider", [401, 403, 429, 500])
def test_a_failure_of_the_provider_is_a_bad_gateway(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch, provider: int
) -> None:
    error = ModelProviderError(f"the provider answered {provider}")
    _use(monkeypatch, speech_model(error=error))

    response = _signed_in_client("member").post("/api/speech", json={"text": "hello"})

    assert response.status_code == 502
    assert response.json() == {
        "error": f"Speech synthesis failed: the provider answered {provider}"
    }


def test_a_silent_provider_is_a_gateway_timeout(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use(monkeypatch, speech_model(error=ModelProviderTimeoutError("late")))
    response = _signed_in_client("member").post("/api/speech", json={"text": "hello"})
    assert response.status_code == 504


def test_too_many_at_once_is_said_in_json(team: NexusIam, monkeypatch: pytest.MonkeyPatch) -> None:
    _use(monkeypatch, speech_model(error=ModelBusyError("full")))
    response = _signed_in_client("member").post("/api/speech", json={"text": "hello"})
    assert response.status_code == 503
    assert "busy" in response.json()["error"]

"""Dictation's route: who may use it, and what it answers (no network)."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.api.endpoints import transcribe
from naas_abi.apps.nexus.apps.api.app.api.endpoints.transcribe import router
from naas_abi.apps.nexus.apps.api.app.core.config import FeatureFlagsConfig
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.voice.adapters.secondary.registry_models import (
    RegistryVoiceModels,
)
from naas_abi.apps.nexus.apps.api.app.services.voice.service import VoiceService
from naas_abi.apps.nexus.apps.api.app.services.voice.testing import transcription_model
from naas_abi_core.models.Audio import (
    ModelBusyError,
    ModelProviderError,
    ModelProviderTimeoutError,
)
from naas_abi_core.services.model_registry.ModelRegistryService import ModelRegistryService


def _use(monkeypatch: pytest.MonkeyPatch, model=None) -> None:
    """The engine's registry holds ``model`` as its default, or nothing."""
    registry = ModelRegistryService(default_transcription_model="ear" if model else None)
    if model:
        registry.register("ear", model)
    models = RegistryVoiceModels(lambda: registry, lambda name: None)
    monkeypatch.setattr(transcribe, "voice_service", lambda: VoiceService([models]))


async def _no_db() -> AsyncIterator[None]:
    yield None


def test_unauthenticated_post_transcribe_returns_401() -> None:
    app = FastAPI()
    app.include_router(router, prefix="/api/transcribe")
    app.dependency_overrides[get_db] = _no_db
    response = TestClient(app).post("/api/transcribe", json={})
    assert response.status_code == 401
    assert "Authorization" not in response.request.headers


def _signed_in_client(user_id: str) -> TestClient:
    from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
        User,
        get_current_user_required,
    )

    app = FastAPI()
    app.include_router(router, prefix="/api/transcribe")
    app.dependency_overrides[get_current_user_required] = lambda: User.model_construct(
        id=user_id, email="u@example.com"
    )
    return TestClient(app)


def _post(client: TestClient, query: str = ""):
    return client.post(
        f"/api/transcribe{query}",
        files={"audio": ("clip.webm", b"audio", "audio/webm")},
        data={"conversation_id": "conv-1"},
    )


@pytest.mark.parametrize("user", ["viewer", "member", "admin", "owner"])
def test_every_role_may_dictate(team: NexusIam, monkeypatch: pytest.MonkeyPatch, user: str) -> None:
    _use(monkeypatch)

    response = _post(_signed_in_client(user))

    assert response.status_code == 500
    assert "default_transcription_model" in response.json()["error"]


def test_a_user_with_no_workspace_may_not_dictate(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(transcribe, "voice_service", lambda: pytest.fail("reached"))

    assert _post(_signed_in_client("stranger")).status_code == 403


def test_the_workspace_named_by_the_client_decides(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch
) -> None:
    team.workspace("org-1", "ws-2")
    _use(monkeypatch)
    client = _signed_in_client("member")

    assert _post(client, "?workspace_id=ws-1").status_code == 500
    assert _post(client, "?workspace_id=ws-2").status_code == 403


def test_dictation_needs_the_chat_feature(monkeypatch: pytest.MonkeyPatch) -> None:
    flags = FeatureFlagsConfig(
        enabled_features=["files"], role_baseline={"owner": ["files"], "member": ["files"]}
    )
    nexus = NexusIam(flags)
    nexus.grant("member", "member", nexus.workspace("org-1", "ws-1"))
    monkeypatch.setattr(transcribe, "voice_service", lambda: pytest.fail("reached"))

    with nexus.installed():
        response = _post(_signed_in_client("member"))

    assert response.status_code == 403


def test_a_recording_is_transcribed(team: NexusIam, monkeypatch: pytest.MonkeyPatch) -> None:
    model = transcription_model()
    _use(monkeypatch, model)

    response = _post(_signed_in_client("member"))

    assert response.status_code == 200
    assert response.json() == {"text": "hello", "conversation_id": "conv-1"}
    assert model.model.calls == [(b"audio", "clip.webm", "audio/webm")]


def test_a_recording_too_large_never_reaches_a_model(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(transcribe, "MAX_AUDIO_BYTES", 4)
    monkeypatch.setattr(transcribe, "voice_service", lambda: pytest.fail("reached"))

    response = _post(_signed_in_client("member"))

    assert response.status_code == 413
    assert response.json()["conversation_id"] == "conv-1"


@pytest.mark.parametrize("provider", [401, 403, 429, 500])
def test_a_failure_of_the_provider_is_a_bad_gateway(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch, provider: int
) -> None:
    error = ModelProviderError(f"the provider answered {provider}")
    _use(monkeypatch, transcription_model(error=error))

    response = _post(_signed_in_client("member"))

    assert response.status_code == 502
    assert response.json() == {
        "error": f"Transcription failed: the provider answered {provider}",
        "conversation_id": "conv-1",
    }


def test_a_silent_provider_is_a_gateway_timeout(
    team: NexusIam, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use(monkeypatch, transcription_model(error=ModelProviderTimeoutError("late")))
    assert _post(_signed_in_client("member")).status_code == 504


def test_too_many_at_once_is_said_in_json(team: NexusIam, monkeypatch: pytest.MonkeyPatch) -> None:
    _use(monkeypatch, transcription_model(error=ModelBusyError("full")))
    response = _post(_signed_in_client("member"))
    assert response.status_code == 503
    assert "busy" in response.json()["error"]

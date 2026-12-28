"""Tests that the openrouter module registers its models against the
ModelRegistry during on_load — focused on the OpenAI embedding models
routed through the OpenRouter gateway, plus the Gemma 4 chat models a
generated project defaults to."""

from __future__ import annotations

from naas_abi_core.engine.engine_configuration.EngineConfiguration import GlobalConfig
from naas_abi_core.engine.EngineProxy import EngineProxy
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.models.Model import (
    CanonicalModelId,
    ChatModel,
    EmbeddingModel,
    ModelProvider,
)
from naas_abi_core.module.Module import ModuleDependencies
from naas_abi_core.services.model_registry.ModelRegistryService import (
    ModelRegistryService,
)


class _DummyEngine:
    def __init__(self, services: IEngine.Services) -> None:
        self.services = services
        self.modules: dict[str, object] = {}


def _make_module():
    from naas_abi_marketplace.ai.openrouter import ABIModule

    registry = ModelRegistryService()
    services = IEngine.Services(model_registry=registry)
    engine = _DummyEngine(services=services)
    proxy = EngineProxy(
        engine=engine,
        module_name="naas_abi_marketplace.ai.openrouter",
        module_dependencies=ModuleDependencies(
            modules=[], services=[ModelRegistryService]
        ),
    )
    config = ABIModule.Configuration(
        global_config=GlobalConfig(ai_mode="cloud"),
        openrouter_api_key="test-key-not-used",
    )
    module = ABIModule(proxy, config)
    return module, registry


def test_on_load_registers_openai_embedding_models() -> None:
    module, registry = _make_module()
    module.on_load()

    expected = {
        CanonicalModelId.TEXT_EMBEDDING_3_SMALL,
        CanonicalModelId.TEXT_EMBEDDING_3_LARGE,
        CanonicalModelId.TEXT_EMBEDDING_ADA_002,
    }
    registered = set(registry.list_canonical_ids())
    assert {str(c) for c in expected} <= registered


def test_openai_embeddings_register_as_embedding_models_on_openrouter() -> None:
    module, registry = _make_module()
    module.on_load()

    cases = {
        CanonicalModelId.TEXT_EMBEDDING_3_SMALL: "openai/text-embedding-3-small",
        CanonicalModelId.TEXT_EMBEDDING_3_LARGE: "openai/text-embedding-3-large",
        CanonicalModelId.TEXT_EMBEDDING_ADA_002: "openai/text-embedding-ada-002",
    }
    for canonical_id, model_id in cases.items():
        got = registry.get_embedding_model(
            canonical_id, provider=ModelProvider.OPENROUTER
        )
        assert isinstance(got, EmbeddingModel)
        assert got.provider == ModelProvider.OPENROUTER
        assert got.model_id == model_id


def test_gemma_4_chat_models_register_on_openrouter() -> None:
    """`abi new project` points default_chat_model at gemma-4-26b-a4b-it, and
    names gemma-4-31b-it as the swap-in alternative — both must resolve here or
    a generated project fails its post-load default validation."""
    module, registry = _make_module()
    module.on_load()

    cases = {
        CanonicalModelId.GEMMA_4_26B_A4B_IT: "google/gemma-4-26b-a4b-it",
        CanonicalModelId.GEMMA_4_31B_IT: "google/gemma-4-31b-it",
    }
    for canonical_id, model_id in cases.items():
        got = registry.get_chat_model(canonical_id, provider=ModelProvider.OPENROUTER)
        assert isinstance(got, ChatModel)
        assert got.provider == ModelProvider.OPENROUTER
        assert got.model_id == model_id


def test_qwen_models_register_on_openrouter() -> None:
    """The qwen folder: Qwen4 chat models, and Qwen3 embeddings that carry the
    instruction their search queries need."""
    module, registry = _make_module()
    module.on_load()

    chats = {
        CanonicalModelId.QWEN4_MAX: "qwen/qwen4-max",
        CanonicalModelId.QWEN4_35B_A3B: "qwen/qwen4-35b-a3b",
    }
    for canonical_id, model_id in chats.items():
        got = registry.get_chat_model(canonical_id, provider=ModelProvider.OPENROUTER)
        assert isinstance(got, ChatModel)
        assert got.model_id == model_id

    embeddings = {
        CanonicalModelId.QWEN3_EMBEDDING_0_6B: ("qwen/qwen3-embedding-0.6b", 1024),
        CanonicalModelId.QWEN3_EMBEDDING_4B: ("qwen/qwen3-embedding-4b", 2560),
        CanonicalModelId.QWEN3_EMBEDDING_8B: ("qwen/qwen3-embedding-8b", 4096),
    }
    for canonical_id, (model_id, dimensions) in embeddings.items():
        got = registry.get_embedding_model(
            canonical_id, provider=ModelProvider.OPENROUTER
        )
        assert isinstance(got, EmbeddingModel)
        assert got.model_id == model_id
        assert got.dimensions == dimensions
        assert got.query_text("hello", task="Find it") == (
            "Instruct: Find it\nQuery:hello"
        )


def test_audio_models_register_on_openrouter() -> None:
    """What a generated project's default_transcription_model and
    default_speech_model name, and the models that read long texts."""
    module, registry = _make_module()
    module.on_load()

    for canonical_id, model_id in {
        CanonicalModelId.GPT_4O_TRANSCRIBE: "openai/gpt-4o-transcribe",
        CanonicalModelId.GPT_4O_MINI_TRANSCRIBE: "openai/gpt-4o-mini-transcribe",
    }.items():
        assert registry.get_transcription_model(canonical_id).model_id == model_id
    for canonical_id, model_id, french in (
        (CanonicalModelId.KOKORO_82M, "hexgrad/kokoro-82m", "ff_siwis"),
        (
            CanonicalModelId.MAI_VOICE_2,
            "microsoft/mai-voice-2",
            "fr-FR-Soleil:MAI-Voice-2",
        ),
        (
            CanonicalModelId.MAI_VOICE_2_FLASH,
            "microsoft/mai-voice-2-flash",
            "fr-FR-Soleil:MAI-Voice-2",
        ),
    ):
        got = registry.get_speech_model(canonical_id)
        assert (got.model_id, got.provider) == (model_id, ModelProvider.OPENROUTER)
        assert got.voices["fr"] == french

    # Any other model of OpenRouter, by its id there.
    other = registry.get_speech_model("org/new-tts", provider=ModelProvider.OPENROUTER)
    assert (other.model_id, other.voices) == ("org/new-tts", {})


def test_audio_calls_name_the_application_and_narrate(monkeypatch) -> None:
    import asyncio
    import json

    import httpx
    from naas_abi_marketplace.ai.openrouter import audio

    sent: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, content=b"mp3")

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: client(transport=httpx.MockTransport(answer), **kw),
    )
    monkeypatch.setattr(audio, "_attribution", None)
    model = audio.speech_model("microsoft/mai-voice-2", "test-key").model
    audio.attribute_calls(lambda: {"X-Title": "Demo"})

    asyncio.run(model.aspeak("Il était une fois", voice="Soleil", narration=True))

    (request,) = sent
    assert str(request.url) == "https://openrouter.ai/api/v1/audio/speech"
    assert request.headers["x-title"] == "Demo"
    body = json.loads(request.content)
    assert body["provider"] == {"style": "narration", "styledegree": 1.3}
    assert body["speed"] == 0.95


def test_every_model_file_has_its_own_canonical_id() -> None:
    """Two files on one canonical id would shadow each other in the registry."""
    import re
    from collections import Counter
    from pathlib import Path

    models_dir = Path(__file__).parent / "models"
    ids = [
        m.group(1)
        for f in models_dir.rglob("*.py")
        if (m := re.search(r"CANONICAL_ID = (\S+)", f.read_text()))
    ]
    assert len(ids) > 100
    assert [i for i, n in Counter(ids).items() if n > 1] == []

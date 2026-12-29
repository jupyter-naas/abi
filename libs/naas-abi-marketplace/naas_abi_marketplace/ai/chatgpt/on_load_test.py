"""Tests that the chatgpt module registers all its models + the openai
chat/embedding provider factories during on_load."""

from __future__ import annotations

import pytest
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
    from naas_abi_marketplace.ai.chatgpt import ABIModule

    registry = ModelRegistryService()
    services = IEngine.Services(model_registry=registry)
    engine = _DummyEngine(services=services)
    proxy = EngineProxy(
        engine=engine,
        module_name="naas_abi_marketplace.ai.chatgpt",
        module_dependencies=ModuleDependencies(
            modules=[], services=[ModelRegistryService]
        ),
    )
    config = ABIModule.Configuration(
        global_config=GlobalConfig(ai_mode="cloud"),
        openai_api_key="test-key-not-used",
    )
    module = ABIModule(proxy, config)
    return module, registry


def test_on_load_registers_all_chatgpt_chat_models() -> None:
    module, registry = _make_module()
    module.on_load()

    expected_chat = {
        CanonicalModelId.GPT_6_2_SOL,
        CanonicalModelId.GPT_6_1_TERRA,
        CanonicalModelId.GPT_6_LUNA,
        CanonicalModelId.GPT_5_1,
        CanonicalModelId.GPT_5_2,
        CanonicalModelId.GPT_4_1,
        CanonicalModelId.GPT_4_1_MINI,
        CanonicalModelId.GPT_4O,
    }
    registered = set(registry.list_canonical_ids())
    assert {str(c) for c in expected_chat} <= registered


@pytest.mark.parametrize(
    "canonical_id",
    [
        CanonicalModelId.GPT_6_2_SOL,
        CanonicalModelId.GPT_6_1_TERRA,
        CanonicalModelId.GPT_6_LUNA,
    ],
)
def test_gpt_6_models_call_tools_through_the_responses_api(
    canonical_id: CanonicalModelId,
) -> None:
    module, registry = _make_module()
    module.on_load()

    def lookup(city: str) -> str:
        """Look up a city."""
        return city

    chat = registry.get_chat_model(canonical_id, provider=ModelProvider.OPENAI)
    bound = chat.model.bind_tools([lookup])
    payload = bound.bound._get_request_payload("hi", **bound.kwargs)

    # `input` and a flat tool are the Responses API's; Chat Completions has
    # `messages` and nests the tool under `function`.
    assert payload["model"] == str(canonical_id)
    assert "input" in payload and "messages" not in payload
    assert payload["tools"][0]["name"] == "lookup"
    assert "temperature" not in payload


def test_on_load_registers_text_embedding_3_large() -> None:
    module, registry = _make_module()
    module.on_load()

    got = registry.get_embedding_model(
        CanonicalModelId.TEXT_EMBEDDING_3_LARGE, provider=ModelProvider.OPENAI
    )
    assert isinstance(got, EmbeddingModel)
    assert got.provider == ModelProvider.OPENAI


def test_on_load_registers_openai_chat_and_embedding_factories_for_off_catalog() -> (
    None
):
    module, registry = _make_module()
    module.on_load()

    chat = registry.get_chat_model("gpt-future-model", provider=ModelProvider.OPENAI)
    assert isinstance(chat, ChatModel)
    assert chat.model_id == "gpt-future-model"

    emb = registry.get_embedding_model(
        "text-embedding-future", provider=ModelProvider.OPENAI
    )
    assert isinstance(emb, EmbeddingModel)
    assert emb.model_id == "text-embedding-future"


def test_on_load_registers_audio_models_and_factories() -> None:
    module, registry = _make_module()
    module.on_load()

    for canonical_id in (
        CanonicalModelId.GPT_4O_TRANSCRIBE,
        CanonicalModelId.GPT_4O_MINI_TRANSCRIBE,
    ):
        listens = registry.get_transcription_model(canonical_id)
        assert (listens.model_id, listens.provider) == (
            str(canonical_id),
            ModelProvider.OPENAI,
        )
    for canonical_id in (CanonicalModelId.TTS_1, CanonicalModelId.GPT_4O_MINI_TTS):
        speaks = registry.get_speech_model(canonical_id)
        assert (speaks.model_id, speaks.default_voice) == (str(canonical_id), "alloy")

    future = {"provider": ModelProvider.OPENAI}
    assert registry.get_transcription_model("next-ear", **future).model_id == "next-ear"
    assert registry.get_speech_model("next-voice", **future).model_id == "next-voice"

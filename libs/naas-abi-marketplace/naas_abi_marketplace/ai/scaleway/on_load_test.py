"""The scaleway module registers its Generative APIs models on load, against
the OpenAI-compatible endpoint of the configured project."""

from __future__ import annotations

from typing import cast

from langchain_openai import ChatOpenAI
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

CHAT_MODELS = {
    CanonicalModelId.DEEPSEEK_V4_FLASH_0731: "deepseek-v4-flash-0731",
    CanonicalModelId.DEEPSEEK_V4_1_FLASH_1017: "deepseek-v4.1-flash-1017",
    CanonicalModelId.GEMMA_4_26B_A4B_IT: "gemma-4-26b-a4b-it",
    CanonicalModelId.GLM_5_3: "glm-5.3",
    CanonicalModelId.GPT_OSS_120B: "gpt-oss-120b",
    CanonicalModelId.LLAMA_3_3_70B: "llama-3.3-70b-instruct",
    CanonicalModelId.MISTRAL_MEDIUM_3_5: "mistral-medium-3.5-128b",
    CanonicalModelId.MISTRAL_SMALL_3_2_24B_INSTRUCT: "mistral-small-3.2-24b-instruct-2506",
    CanonicalModelId.QWEN_3_235B_A22B_INSTRUCT_2507: "qwen3-235b-a22b-instruct-2507",
    CanonicalModelId.QWEN_3_5_397B_A17B: "qwen3.5-397b-a17b",
    CanonicalModelId.QWEN_3_6: "qwen3.6-35b-a3b",
    CanonicalModelId.QWEN_3_8: "qwen3.8-27b",
}

EMBEDDING_MODELS = {
    CanonicalModelId.BGE_MULTILINGUAL_GEMMA2: ("bge-multilingual-gemma2", 3584),
    CanonicalModelId.QWEN3_EMBEDDING_8B: ("qwen3-embedding-8b", 4096),
}


class _DummyEngine:
    def __init__(self, services: IEngine.Services) -> None:
        self.services = services
        self.modules: dict[str, object] = {}


def _load() -> ModelRegistryService:
    from naas_abi_marketplace.ai.scaleway import ABIModule

    registry = ModelRegistryService()
    proxy = EngineProxy(
        engine=cast(
            IEngine, _DummyEngine(services=IEngine.Services(model_registry=registry))
        ),
        module_name="naas_abi_marketplace.ai.scaleway",
        module_dependencies=ModuleDependencies(
            modules=[], services=[ModelRegistryService]
        ),
    )
    config = ABIModule.Configuration(
        global_config=GlobalConfig(ai_mode="cloud"),
        scaleway_api_key="test-key-not-used",
    )
    ABIModule(proxy, config).on_load()
    return registry


def test_chat_models_register_on_scaleway() -> None:
    registry = _load()
    for canonical_id, model_id in CHAT_MODELS.items():
        got = registry.get_chat_model(canonical_id, provider=ModelProvider.SCALEWAY)
        assert isinstance(got, ChatModel)
        assert got.provider == ModelProvider.SCALEWAY
        assert got.model_id == model_id
        assert isinstance(got.model, ChatOpenAI)
        assert str(got.model.openai_api_base) == "https://api.scaleway.ai/v1"


def test_embedding_models_register_on_scaleway() -> None:
    registry = _load()
    for canonical_id, (model_id, dimensions) in EMBEDDING_MODELS.items():
        got = registry.get_embedding_model(
            canonical_id, provider=ModelProvider.SCALEWAY
        )
        assert isinstance(got, EmbeddingModel)
        assert got.model_id == model_id
        assert got.dimensions == dimensions


def test_project_id_goes_into_the_base_url() -> None:
    from naas_abi_marketplace.ai.scaleway import ABIModule

    def base_url(project_id: str | None) -> str:
        return ABIModule.Configuration(
            global_config=GlobalConfig(ai_mode="cloud"),
            scaleway_api_key="test-key-not-used",
            scaleway_project_id=project_id,
        ).base_url

    assert base_url(None) == "https://api.scaleway.ai/v1"
    assert (
        base_url("11111111-2222-3333-4444-555555555555")
        == "https://api.scaleway.ai/11111111-2222-3333-4444-555555555555/v1"
    )

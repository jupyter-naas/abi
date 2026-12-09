"""The qwen module registers Qwen 4 under ``qwen-4`` during on_load, on the
endpoint its configuration names."""

from __future__ import annotations

from typing import cast

from naas_abi_core.engine.engine_configuration.EngineConfiguration import GlobalConfig
from naas_abi_core.engine.EngineProxy import EngineProxy
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.models.Model import ChatModel, ModelProvider
from naas_abi_core.module.Module import ModuleDependencies
from naas_abi_core.services.model_registry.ModelRegistryService import (
    ModelRegistryService,
)


class _DummyEngine:
    def __init__(self, services: IEngine.Services) -> None:
        self.services = services
        self.modules: dict[str, object] = {}


def _make_module(**config):
    from naas_abi_marketplace.ai.qwen import ABIModule

    registry = ModelRegistryService()
    engine = _DummyEngine(services=IEngine.Services(model_registry=registry))
    proxy = EngineProxy(
        engine=cast(IEngine, engine),
        module_name="naas_abi_marketplace.ai.qwen",
        module_dependencies=ModuleDependencies(
            modules=[], services=[ModelRegistryService]
        ),
    )
    module = ABIModule(
        proxy,
        ABIModule.Configuration(global_config=GlobalConfig(ai_mode="cloud"), **config),
    )
    return module, registry


def _load_qwen_4(module) -> None:
    import importlib
    import sys

    # The model file reads the configuration when it is imported: each test
    # imports it again, against its own module instance.
    sys.modules.pop("naas_abi_marketplace.ai.qwen.models.qwen_4", None)
    module.on_load()
    importlib.import_module("naas_abi_marketplace.ai.qwen.models.qwen_4")


def test_qwen_4_is_registered_on_the_configured_endpoint() -> None:
    module, registry = _make_module(
        api_base_url="https://llm.example.com/v1",
        api_key="test-key-not-used",
        qwen_4_model_id="Qwen/Qwen4-35B-A3B-FP8-SERVED",
    )
    _load_qwen_4(module)

    got = registry.get_chat_model("qwen-4", provider=ModelProvider.QWEN)
    assert isinstance(got, ChatModel)
    assert got.model_id == "Qwen/Qwen4-35B-A3B-FP8-SERVED"
    assert got.context_window == 200000
    assert str(got.model.openai_api_base) == "https://llm.example.com/v1"
    assert got.model.max_tokens == 8016


def test_qwen_4_defaults_to_a_local_endpoint() -> None:
    module, registry = _make_module()
    _load_qwen_4(module)

    got = registry.get_chat_model("qwen-4")
    assert got.model_id == "Qwen/Qwen4-35B-A3B-FP8"
    assert str(got.model.openai_api_base) == "http://localhost:8000/v1"

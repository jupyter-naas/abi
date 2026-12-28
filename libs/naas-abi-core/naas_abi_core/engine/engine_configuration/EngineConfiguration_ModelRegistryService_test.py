import pytest
import yaml
from naas_abi_core.engine.engine_configuration.EngineConfiguration_ModelRegistryService import (
    ModelRegistryServiceConfiguration,
)
from naas_abi_core.models.Model import ModelType
from naas_abi_core.services.model_registry.routing import ModelChoice
from pydantic import ValidationError


def _load(text: str):
    return ModelRegistryServiceConfiguration(**yaml.safe_load(text)).load()


def test_one_id_is_a_default_without_backup():
    registry = _load("default_chat_model: gpt-4.1-mini")
    assert registry.default_chat_model_id == "gpt-4.1-mini"
    assert not registry.routing().falls_back(ModelType.CHAT)


def test_a_list_is_the_default_then_its_backups():
    routing = _load(
        """
default_chat_model:
  - { model: gpt-6.2-sol, provider: openrouter }
  - { model: gpt-6.2-sol, provider: openai }
  - claude-sonnet-5
default_speech_model: { model: kokoro-82m, provider: openrouter }
provider_order: [openrouter, openai]
"""
    ).routing()
    assert routing.choices(ModelType.CHAT) == (
        ModelChoice("gpt-6.2-sol", "openrouter"),
        ModelChoice("gpt-6.2-sol", "openai"),
        ModelChoice("claude-sonnet-5"),
    )
    assert routing.choices(ModelType.SPEECH) == (
        ModelChoice("kokoro-82m", "openrouter"),
    )
    assert routing.provider_order == ("openrouter", "openai")


def test_a_misspelled_key_is_refused():
    with pytest.raises(ValidationError):
        _load("default_chat_model: [{ model: gpt-6.2-sol, providr: openai }]")

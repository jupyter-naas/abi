from naas_abi_core.models.Model import (
    CanonicalModelId,
    ModelDefinition,
    ModelProvider,
    SpeechModel,
)
from naas_abi_marketplace.ai.openrouter import ABIModule
from naas_abi_marketplace.ai.openrouter.audio import speech_model


class Kokoro82mModel(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.KOKORO_82M
    MODEL_ID = "hexgrad/kokoro-82m"
    PROVIDER = ModelProvider.OPENROUTER

    model: SpeechModel = speech_model(
        MODEL_ID, ABIModule.get_instance().configuration.openrouter_api_key
    )

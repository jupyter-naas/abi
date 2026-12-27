from naas_abi_core.models.Model import (
    CanonicalModelId,
    ModelDefinition,
    ModelProvider,
    SpeechModel,
)
from naas_abi_marketplace.ai.chatgpt import ABIModule
from naas_abi_marketplace.ai.chatgpt.audio import speech_model


class Tts1Model(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.TTS_1
    MODEL_ID = "tts-1"
    PROVIDER = ModelProvider.OPENAI

    model: SpeechModel = speech_model(
        MODEL_ID, ABIModule.get_instance().configuration.openai_api_key
    )

from naas_abi_core.models.Model import (
    CanonicalModelId,
    ModelDefinition,
    ModelProvider,
    SpeechModel,
)
from naas_abi_marketplace.ai.chatgpt import ABIModule
from naas_abi_marketplace.ai.chatgpt.audio import speech_model


class Gpt4oMiniTtsModel(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.GPT_4O_MINI_TTS
    MODEL_ID = "gpt-4o-mini-tts"
    PROVIDER = ModelProvider.OPENAI

    model: SpeechModel = speech_model(
        MODEL_ID, ABIModule.get_instance().configuration.openai_api_key
    )

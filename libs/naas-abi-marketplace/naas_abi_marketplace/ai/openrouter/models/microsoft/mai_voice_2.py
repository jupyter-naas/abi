from naas_abi_core.models.Model import (
    CanonicalModelId,
    ModelDefinition,
    ModelProvider,
    SpeechModel,
)
from naas_abi_marketplace.ai.openrouter import ABIModule
from naas_abi_marketplace.ai.openrouter.audio import speech_model


class MaiVoice2Model(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.MAI_VOICE_2
    MODEL_ID = "microsoft/mai-voice-2"
    PROVIDER = ModelProvider.OPENROUTER

    model: SpeechModel = speech_model(
        MODEL_ID, ABIModule.get_instance().configuration.openrouter_api_key
    )

from naas_abi_core.models.Model import (
    CanonicalModelId,
    ModelDefinition,
    ModelProvider,
    TranscriptionModel,
)
from naas_abi_marketplace.ai.chatgpt import ABIModule
from naas_abi_marketplace.ai.chatgpt.audio import transcription_model


class Gpt4oMiniTranscribeModel(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.GPT_4O_MINI_TRANSCRIBE
    MODEL_ID = "gpt-4o-mini-transcribe"
    PROVIDER = ModelProvider.OPENAI

    model: TranscriptionModel = transcription_model(
        MODEL_ID, ABIModule.get_instance().configuration.openai_api_key
    )

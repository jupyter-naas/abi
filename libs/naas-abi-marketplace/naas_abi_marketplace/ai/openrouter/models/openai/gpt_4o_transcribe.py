from naas_abi_core.models.Model import (
    CanonicalModelId,
    ModelDefinition,
    ModelProvider,
    TranscriptionModel,
)
from naas_abi_marketplace.ai.openrouter import ABIModule
from naas_abi_marketplace.ai.openrouter.audio import transcription_model


class Gpt4oTranscribeModel(ModelDefinition):
    CANONICAL_ID = CanonicalModelId.GPT_4O_TRANSCRIBE
    MODEL_ID = "openai/gpt-4o-transcribe"
    PROVIDER = ModelProvider.OPENROUTER

    model: TranscriptionModel = transcription_model(
        MODEL_ID, ABIModule.get_instance().configuration.openrouter_api_key
    )

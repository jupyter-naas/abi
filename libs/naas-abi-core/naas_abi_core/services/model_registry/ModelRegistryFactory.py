from collections.abc import Iterable

from naas_abi_core.services.model_registry.ModelRegistryService import (
    ModelRegistryService,
)
from naas_abi_core.services.model_registry.routing import DefaultLike


class ModelRegistryFactory:
    @staticmethod
    def InMemory(
        default_chat_model: DefaultLike = None,
        default_embedding_model: DefaultLike = None,
        default_transcription_model: DefaultLike = None,
        default_speech_model: DefaultLike = None,
        provider_order: Iterable[str] = (),
    ) -> ModelRegistryService:
        return ModelRegistryService(
            default_chat_model=default_chat_model,
            default_embedding_model=default_embedding_model,
            default_transcription_model=default_transcription_model,
            default_speech_model=default_speech_model,
            provider_order=provider_order,
        )

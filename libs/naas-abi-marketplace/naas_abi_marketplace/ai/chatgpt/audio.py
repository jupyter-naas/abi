"""OpenAI's speech-to-text and text-to-speech models."""

from __future__ import annotations

from naas_abi_core.models.Model import (
    ModelProvider,
    SpeechModel,
    TranscriptionModel,
)
from naas_abi_core.services.model_registry.adapters.secondary.openai_compatible_audio import (
    OpenAICompatibleSpeech,
    OpenAICompatibleTranscriber,
)

OPENAI_BASE_URL = "https://api.openai.com/v1"
# OpenAI's voices speak every language it supports.
DEFAULT_VOICE = "alloy"


def transcription_model(model_id: str, api_key: str) -> TranscriptionModel:
    """Any speech-to-text model of OpenAI."""
    return TranscriptionModel(
        model_id=model_id,
        provider=ModelProvider.OPENAI,
        model=OpenAICompatibleTranscriber(
            base_url=OPENAI_BASE_URL, api_key=api_key, model_id=model_id
        ),
    )


def speech_model(model_id: str, api_key: str) -> SpeechModel:
    """Any text-to-speech model of OpenAI."""
    return SpeechModel(
        model_id=model_id,
        provider=ModelProvider.OPENAI,
        model=OpenAICompatibleSpeech(
            base_url=OPENAI_BASE_URL, api_key=api_key, model_id=model_id
        ),
        default_voice=DEFAULT_VOICE,
    )

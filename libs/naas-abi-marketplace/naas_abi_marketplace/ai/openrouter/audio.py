"""OpenRouter's speech-to-text and text-to-speech models."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from naas_abi_core.models.Model import (
    CanonicalModelId,
    ModelProvider,
    SpeechModel,
    TranscriptionModel,
)
from naas_abi_core.services.model_registry.adapters.secondary.openai_compatible_audio import (
    OpenAICompatibleSpeech,
    OpenAICompatibleTranscriber,
)

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"

# What reads French, Spanish, German and long texts, where Kokoro is weak (its only
# French voice is trained on less than 11 hours): the full model for a long text, the
# fast one for a short one.
NARRATION_MODEL = CanonicalModelId.MAI_VOICE_2
NARRATION_MODEL_FAST = CanonicalModelId.MAI_VOICE_2_FLASH

# Per model family, found in the model's id: the voice by language, and any other
# language's.
_VOICES: dict[str, tuple[dict[str, str], str]] = {
    "kokoro": (
        {
            "en": "af_heart",
            "fr": "ff_siwis",
            "es": "ef_dora",
            "pt": "pf_dora",
            "it": "if_sara",
            "ja": "jf_alpha",
            "zh": "zf_xiaoxiao",
            "hi": "hf_alpha",
        },
        "af_heart",
    ),
    "mai-voice-2": (
        {
            "en": "en-US-Harper:MAI-Voice-2",
            "fr": "fr-FR-Soleil:MAI-Voice-2",
            "es": "es-MX-Valeria:MAI-Voice-2",
            "de": "de-DE-Klaus:MAI-Voice-2",
        },
        "en-US-Harper:MAI-Voice-2",
    ),
    "voxtral": (
        {"en": "en_paul_neutral", "fr": "fr_marie_neutral"},
        "en_paul_neutral",
    ),
    "aura-2": ({"fr": "aura-2-agathe-fr"}, "aura-2-thalia-en"),
}
# MAI-Voice reads expressively when the request asks its provider to.
_NARRATION_OPTIONS: dict[str, dict[str, Any]] = {
    "mai-voice": {
        "provider": {"style": "narration", "styledegree": 1.3},
        "speed": 0.95,
    },
}

_attribution: Callable[[], Mapping[str, str]] | None = None


def attribute_calls(headers: Callable[[], Mapping[str, str]]) -> None:
    """Name the application in this module's audio calls (OpenRouter's
    ``HTTP-Referer`` and ``X-Title``). The host of the module knows its name; the
    headers are read at each call."""
    global _attribution
    _attribution = headers


def _headers() -> Mapping[str, str]:
    return _attribution() if _attribution else {}


def _family(model_id: str, table: Mapping[str, Any]) -> Any:
    return next((v for k, v in table.items() if k in model_id.lower()), None)


def transcription_model(model_id: str, api_key: str) -> TranscriptionModel:
    """Any speech-to-text model of OpenRouter, by its OpenRouter id."""
    return TranscriptionModel(
        model_id=model_id,
        provider=ModelProvider.OPENROUTER,
        model=OpenAICompatibleTranscriber(
            base_url=OPENROUTER_BASE_URL,
            api_key=api_key,
            model_id=model_id,
            headers=_headers,
        ),
    )


def speech_model(model_id: str, api_key: str) -> SpeechModel:
    """Any text-to-speech model of OpenRouter, by its OpenRouter id, with the voices
    known for its family."""
    voices, default_voice = _family(model_id, _VOICES) or ({}, None)
    return SpeechModel(
        model_id=model_id,
        provider=ModelProvider.OPENROUTER,
        model=OpenAICompatibleSpeech(
            base_url=OPENROUTER_BASE_URL,
            api_key=api_key,
            model_id=model_id,
            headers=_headers,
            narration_options=_family(model_id, _NARRATION_OPTIONS),
        ),
        voices=voices,
        default_voice=default_voice,
    )

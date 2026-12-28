"""Dictation and read aloud, on whichever models the deployment configured
(docs/adr/20261227_voice_models_in_the_registry.md)."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass

from naas_abi.apps.nexus.apps.api.app.services.voice.port import (
    SpeechSettings,
    UnknownSpeechModelError,
    VoiceModels,
    VoiceNotConfiguredError,
)
from naas_abi.apps.nexus.apps.api.app.services.voice.text import (
    normalize_speech_language,
)
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.models.Audio import SpokenAudio
from naas_abi_core.models.Model import SpeechModel, TranscriptionModel

# Read by a narration model where the default has one: a reply long enough to feel like
# a story, and the languages the small default model is weak in.
NARRATION_MIN_CHARS = 220
NARRATION_LANGS = frozenset({"fr", "es", "de"})


@dataclass(frozen=True)
class Reading:
    """How a text is read: by which model, in which voice."""

    model: SpeechModel
    voice: str | None
    language: str
    narration: bool


class VoiceService:
    """``sources``: where models are looked for, the first that has one wins."""

    def __init__(self, sources: Sequence[VoiceModels]) -> None:
        self._sources = tuple(sources)

    async def transcribe(self, audio: bytes, *, filename: str, media_type: str) -> str:
        with as_service_account("api"):
            model = await asyncio.to_thread(self._transcription)
            return await model.model.atranscribe(audio, filename=filename, media_type=media_type)

    async def speak(
        self,
        text: str,
        *,
        model_id: str | None = None,
        voice: str | None = None,
        language: str | None = None,
    ) -> tuple[SpokenAudio, Reading]:
        with as_service_account("api"):
            reading = await asyncio.to_thread(self.reading, text, model_id, voice, language)
            spoken = await reading.model.model.aspeak(
                text, voice=reading.voice, narration=reading.narration
            )
        return spoken, reading

    def _transcription(self) -> TranscriptionModel:
        for source in self._sources:
            model = source.transcription()
            if model is not None:
                return model
        raise VoiceNotConfiguredError(
            "No transcription model configured. Set "
            "services.model_registry.default_transcription_model."
        )

    def reading(
        self,
        text: str,
        model_id: str | None = None,
        voice: str | None = None,
        language: str | None = None,
    ) -> Reading:
        for source in self._sources:
            default = source.speech()
            if default is not None:
                break
        else:
            raise VoiceNotConfiguredError(
                "No speech model configured. Set services.model_registry.default_speech_model."
            )
        settings = source.settings(default)
        lang = normalize_speech_language(language, text)
        long = len(text) >= NARRATION_MIN_CHARS
        narration = long or lang in NARRATION_LANGS

        model = default
        if model_id:
            named = source.named(model_id)
            if named is None:
                raise UnknownSpeechModelError(f"Unknown speech model: {model_id}")
            model = named
        elif narration and settings.follow_language:
            model = source.narrator(default, long=long) or default
        return Reading(
            model=model,
            voice=voice or self._voice(model, default, settings, lang),
            language=lang,
            narration=narration,
        )

    @staticmethod
    def _voice(
        model: SpeechModel, default: SpeechModel, settings: SpeechSettings, lang: str
    ) -> str | None:
        # The configured voice is the default model's, and the only one known for a
        # model that declares none. By name: each lookup makes another object.
        same = (model.provider, model.model_id) == (default.provider, default.model_id)
        own = settings.default_voice if same or not model.voices else None
        fallback = own or model.default_voice
        return model.voices.get(lang, fallback) if settings.follow_language else fallback

"""Deprecated: the voice models of a deployment that sets no default in
``services.model_registry``, chosen from the API keys it has.

An OpenAI key of its own (``OPENAI_TRANSCRIBE_API_KEY``, ``OPENAI_SPEECH_API_KEY``)
wins, then an OpenRouter key wherever it is, then ``OPENAI_API_KEY``.
"""

from __future__ import annotations

from naas_abi.apps.nexus.apps.api.app.services.voice.adapters.secondary.voice_secrets import (
    ReadSecret,
    narration_model_id,
    speech_settings,
)
from naas_abi.apps.nexus.apps.api.app.services.voice.port import SpeechSettings, VoiceModels
from naas_abi_core import logger
from naas_abi_core.models.Model import ModelProvider, SpeechModel, TranscriptionModel
from naas_abi_marketplace.ai.chatgpt import audio as openai
from naas_abi_marketplace.ai.openrouter import audio as openrouter

_OPENROUTER_KEY = "sk-or-"
_warned: set[str] = set()


def _warn_once(setting: str) -> None:
    if setting not in _warned:
        _warned.add(setting)
        logger.warning(
            f"services.model_registry.{setting} is not set: the voice model is chosen from "
            "the API keys. Deprecated: name the model in the configuration."
        )


class SecretVoiceModels(VoiceModels):
    def __init__(self, secret: ReadSecret) -> None:
        self._secret = secret

    def _key(self, own: str) -> tuple[str, str] | None:
        """``(provider, key)``, ``own`` being the secret of this use alone."""
        own_key = self._secret(own)
        openai_key = self._secret("OPENAI_API_KEY")
        if own_key and not own_key.startswith(_OPENROUTER_KEY):
            return ModelProvider.OPENAI, own_key
        for key in (self._secret("OPENROUTER_API_KEY"), openai_key, own_key):
            if key and key.startswith(_OPENROUTER_KEY):
                return ModelProvider.OPENROUTER, key
        return (ModelProvider.OPENAI, openai_key) if openai_key else None

    def transcription(self) -> TranscriptionModel | None:
        found = self._key("OPENAI_TRANSCRIBE_API_KEY")
        if found is None:
            return None
        _warn_once("default_transcription_model")
        provider, key = found
        if provider == ModelProvider.OPENROUTER:
            return openrouter.transcription_model("openai/gpt-4o-transcribe", key)
        return openai.transcription_model("gpt-4o-transcribe", key)

    def speech(self) -> SpeechModel | None:
        found = self._key("OPENAI_SPEECH_API_KEY")
        if found is None:
            return None
        _warn_once("default_speech_model")
        provider, key = found
        if provider == ModelProvider.OPENROUTER:
            return openrouter.speech_model(
                self._secret("OPENROUTER_TTS_MODEL") or "hexgrad/kokoro-82m", key
            )
        return openai.speech_model(self._secret("OPENAI_TTS_MODEL") or "tts-1", key)

    def _narrator(self, *, long: bool) -> SpeechModel | None:
        found = self._key("OPENAI_SPEECH_API_KEY")
        if found is None or found[0] != ModelProvider.OPENROUTER:
            return None
        model_id = narration_model_id(self._secret, long=long)
        # The provider's id: a canonical one here is a model of ours.
        return openrouter.speech_model(
            model_id if "/" in model_id else f"microsoft/{model_id}", found[1]
        )

    def narrator(self, default: SpeechModel, *, long: bool) -> SpeechModel | None:
        return self._narrator(long=long)

    def named(self, model_id: str) -> SpeechModel | None:
        known = (self.speech(), self._narrator(long=True), self._narrator(long=False))
        return next((m for m in known if m is not None and m.model_id == model_id), None)

    def settings(self, default: SpeechModel) -> SpeechSettings:
        return speech_settings(self._secret, default)

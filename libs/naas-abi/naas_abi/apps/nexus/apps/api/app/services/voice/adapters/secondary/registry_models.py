"""The voice models of the engine's registry: ``services.model_registry``'s
``default_transcription_model`` and ``default_speech_model``."""

from __future__ import annotations

from collections.abc import Callable
from typing import TypeVar

from naas_abi.apps.nexus.apps.api.app.services.voice.adapters.secondary.voice_secrets import (
    ReadSecret,
    narration_model_id,
    speech_settings,
)
from naas_abi.apps.nexus.apps.api.app.services.voice.port import SpeechSettings, VoiceModels
from naas_abi_core import logger
from naas_abi_core.models.Model import ModelProvider, SpeechModel, TranscriptionModel
from naas_abi_core.services.model_registry.ModelRegistryPort import (
    DefaultModelNotResolvedError,
    IModelRegistry,
    ModelNotFoundError,
)

Found = TypeVar("Found")

# In process an unset default is the first; over NATS every absence is the second.
_ABSENT = (DefaultModelNotResolvedError, ModelNotFoundError)


def _found(lookup: Callable[[], Found]) -> Found | None:
    try:
        return lookup()
    except _ABSENT:
        return None


class RegistryVoiceModels(VoiceModels):
    def __init__(self, registry: Callable[[], IModelRegistry], secret: ReadSecret) -> None:
        self._registry, self._secret = registry, secret

    def transcription(self) -> TranscriptionModel | None:
        return _found(self._registry().get_default_transcription_model)

    def speech(self) -> SpeechModel | None:
        return _found(self._registry().get_default_speech_model)

    def narrator(self, default: SpeechModel, *, long: bool) -> SpeechModel | None:
        if default.provider != ModelProvider.OPENROUTER:
            return None
        # With the provider: the secret may name a model by its OpenRouter id, which
        # no module registered.
        model_id = narration_model_id(self._secret, long=long)
        found = _found(
            lambda: self._registry().get_speech_model(model_id, provider=ModelProvider.OPENROUTER)
        )
        if found is None:
            logger.warning(f"Narration model {model_id!r} not found: the default reads instead")
        return found

    def named(self, model_id: str) -> SpeechModel | None:
        # Without a provider: registered models only, never any model a caller names.
        return _found(lambda: self._registry().get_speech_model(model_id))

    def settings(self, default: SpeechModel) -> SpeechSettings:
        return speech_settings(self._secret, default)

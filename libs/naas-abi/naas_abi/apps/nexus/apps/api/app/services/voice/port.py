"""Where the voice service finds its models."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from naas_abi_core.models.Model import SpeechModel, TranscriptionModel


class VoiceNotConfiguredError(Exception):
    """No model does this in this deployment. The message says what to set."""


class UnknownSpeechModelError(Exception):
    """The request names a speech model this deployment does not have."""


@dataclass(frozen=True)
class SpeechSettings:
    """How a deployment reads aloud."""

    # The voice and the model follow the text's language and length. Off: the default
    # model and its default voice read everything.
    follow_language: bool = True
    # Instead of the default model's own default voice.
    default_voice: str | None = None


class VoiceModels(ABC):
    """One source of voice models. Called in a worker thread, as the service account
    ``api``: the route authorized the person."""

    @abstractmethod
    def transcription(self) -> TranscriptionModel | None:
        """The speech-to-text model; None when this source has none."""

    @abstractmethod
    def speech(self) -> SpeechModel | None:
        """The default text-to-speech model; None when this source has none."""

    @abstractmethod
    def narrator(self, default: SpeechModel, *, long: bool) -> SpeechModel | None:
        """The model that reads a story-like or weakly supported text instead of
        ``default``; None: ``default`` reads it too."""

    @abstractmethod
    def named(self, model_id: str) -> SpeechModel | None:
        """A speech model a request names; None when this source has no such model."""

    @abstractmethod
    def settings(self, default: SpeechModel) -> SpeechSettings:
        """How this deployment reads aloud with ``default``."""

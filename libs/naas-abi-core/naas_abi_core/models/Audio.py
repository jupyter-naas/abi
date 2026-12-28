"""What a speech-to-text and a text-to-speech model do.

LangChain has a base class for chat and one for embeddings, none for audio (its
``BaseBlobParser`` turns a file into documents, nothing speaks), so the registry
wraps these two ports. A provider module implements them.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

# The most audio one transcription takes: the providers' own limit (OpenAI: 25 MB).
MAX_AUDIO_BYTES = 25 * 1024 * 1024
# The most text one speech call takes. Models stop earlier; the caller cuts for them.
MAX_SPEECH_CHARS = 8192


class ModelProviderError(Exception):
    """The provider of a model failed. The message is safe to show a person: it
    names the provider's status at most, never its answer."""

    def __init__(self, message: str = "", *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class ModelProviderTimeoutError(ModelProviderError):
    """The provider of a model did not answer in time."""


class ModelBusyError(ModelProviderError):
    """Too many calls at once: the same call may pass a moment later."""


@dataclass(frozen=True)
class SpokenAudio:
    content: bytes
    media_type: str


class Transcriber(ABC):
    """Speech to text."""

    @abstractmethod
    async def atranscribe(
        self,
        audio: bytes,
        *,
        filename: str = "recording.webm",
        media_type: str = "application/octet-stream",
    ) -> str:
        """The text said in ``audio``. Raises ``ModelProviderError``."""


class SpeechSynthesizer(ABC):
    """Text to speech."""

    @abstractmethod
    async def aspeak(
        self, text: str, *, voice: str | None = None, narration: bool = False
    ) -> SpokenAudio:
        """``text`` read aloud by ``voice`` (None: the provider's own choice).
        ``narration``: read it as a story, for a model that can. Raises
        ``ModelProviderError``."""

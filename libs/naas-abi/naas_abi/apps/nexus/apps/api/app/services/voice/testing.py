"""Voice models that call no provider, for tests."""

from __future__ import annotations

from collections.abc import Mapping

from naas_abi_core.models.Audio import SpeechSynthesizer, SpokenAudio, Transcriber
from naas_abi_core.models.Model import ModelProvider, SpeechModel, TranscriptionModel


class FakeTranscriber(Transcriber):
    def __init__(self, text: str = "hello", error: Exception | None = None) -> None:
        self.text, self.error = text, error
        self.calls: list[tuple[bytes, str, str]] = []

    async def atranscribe(
        self,
        audio: bytes,
        *,
        filename: str = "recording.webm",
        media_type: str = "application/octet-stream",
    ) -> str:
        self.calls.append((audio, filename, media_type))
        if self.error:
            raise self.error
        return self.text


class FakeSpeech(SpeechSynthesizer):
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[tuple[str, str | None, bool]] = []

    async def aspeak(
        self, text: str, *, voice: str | None = None, narration: bool = False
    ) -> SpokenAudio:
        self.calls.append((text, voice, narration))
        if self.error:
            raise self.error
        return SpokenAudio(b"mp3", "audio/mpeg")


def transcription_model(
    model_id: str = "org/ear",
    provider: str = ModelProvider.OPENROUTER,
    error: Exception | None = None,
) -> TranscriptionModel:
    return TranscriptionModel(model_id, provider, FakeTranscriber(error=error))


def speech_model(
    model_id: str = "org/mouth",
    provider: str = ModelProvider.OPENROUTER,
    voices: Mapping[str, str] | None = None,
    default_voice: str | None = "heart",
    error: Exception | None = None,
) -> SpeechModel:
    return SpeechModel(
        model_id,
        provider,
        FakeSpeech(error),
        voices=dict(voices or {}),
        default_voice=default_voice,
    )

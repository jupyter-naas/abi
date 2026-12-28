"""The secrets that set how a deployment reads aloud."""

from __future__ import annotations

from collections.abc import Callable

from naas_abi.apps.nexus.apps.api.app.services.voice.port import SpeechSettings
from naas_abi_core.models.Model import ModelProvider, SpeechModel

ReadSecret = Callable[[str], str | None]


def platform_secret(name: str) -> str | None:
    from naas_abi import ABIModule

    value = ABIModule.get_instance().engine.services.secret.get(name)
    return (str(value).strip() or None) if value is not None else None


def narration_model_id(read: ReadSecret, *, long: bool) -> str:
    """The OpenRouter model that reads a long text, or a short one in a language the
    default is weak in."""
    from naas_abi_marketplace.ai.openrouter import audio

    if long:
        return read("OPENROUTER_NARRATION_MODEL") or audio.NARRATION_MODEL
    return read("OPENROUTER_NARRATION_MODEL_FAST") or audio.NARRATION_MODEL_FAST


def speech_settings(read: ReadSecret, default: SpeechModel) -> SpeechSettings:
    voice = read("OPENROUTER_TTS_VOICE")
    if default.provider == ModelProvider.OPENAI:
        voice = voice or read("OPENAI_TTS_VOICE")
    return SpeechSettings(
        follow_language=(read("OPENROUTER_TTS_AUTO_LANGUAGE") or "1").lower()
        not in {"0", "false", "no", "off"},
        default_voice=voice,
    )

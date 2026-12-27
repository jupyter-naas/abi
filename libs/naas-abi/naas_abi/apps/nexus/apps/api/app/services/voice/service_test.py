"""Which model reads what, from the registry and from the deprecated secrets."""

from __future__ import annotations

import asyncio

import pytest
from naas_abi.apps.nexus.apps.api.app.services.voice.adapters.secondary import (
    secret_models,
)
from naas_abi.apps.nexus.apps.api.app.services.voice.adapters.secondary.registry_models import (
    RegistryVoiceModels,
)
from naas_abi.apps.nexus.apps.api.app.services.voice.adapters.secondary.secret_models import (
    SecretVoiceModels,
)
from naas_abi.apps.nexus.apps.api.app.services.voice.port import (
    UnknownSpeechModelError,
    VoiceNotConfiguredError,
)
from naas_abi.apps.nexus.apps.api.app.services.voice.service import (
    NARRATION_MIN_CHARS,
    VoiceService,
)
from naas_abi.apps.nexus.apps.api.app.services.voice.testing import (
    speech_model,
    transcription_model,
)
from naas_abi_core.engine.call_context import current_call_context
from naas_abi_core.models.Model import ModelProvider
from naas_abi_core.services.model_registry.ModelRegistryPort import (
    DefaultModelNotResolvedError,
    ModelNotFoundError,
)
from naas_abi_core.services.model_registry.ModelRegistryService import ModelRegistryService

ENGLISH = "Hello, how are you?"
FRENCH = "Bonjour, je vais très bien, merci."
LONG = "Once upon a time, the sea was calm. " * 10
OPENROUTER_KEY, OPENAI_KEY = "sk-or-test", "sk-test"


def _registry(provider: str = ModelProvider.OPENROUTER) -> ModelRegistryService:
    registry = ModelRegistryService(
        default_transcription_model="ear", default_speech_model="kokoro-82m"
    )
    registry.register("ear", transcription_model(provider=provider))
    registry.register("kokoro-82m", speech_model("hexgrad/kokoro-82m", provider, {"it": "if_sara"}))
    if provider == ModelProvider.OPENROUTER:
        for name in ("mai-voice-2", "mai-voice-2-flash"):
            registry.register(
                name,
                speech_model(f"microsoft/{name}", voices={"fr": "Soleil"}, default_voice="Harper"),
            )
        registry.register_speech_provider(ModelProvider.OPENROUTER, speech_model)
    return registry


def _service(registry: ModelRegistryService, **secrets: str) -> VoiceService:
    return VoiceService(
        [RegistryVoiceModels(lambda: registry, secrets.get), SecretVoiceModels(secrets.get)]
    )


def _reads(service: VoiceService, *args, **kwargs) -> tuple[str, str | None]:
    reading = service.reading(*args, **kwargs)
    return reading.model.model_id, reading.voice


# ------------------------------------------------------------------ the registry


def test_the_configured_models_are_used() -> None:
    registry = _registry()
    # Keys are set too: the configuration wins.
    service = _service(registry, OPENAI_SPEECH_API_KEY=OPENAI_KEY, OPENAI_API_KEY=OPENAI_KEY)

    text = asyncio.run(service.transcribe(b"sound", filename="a.webm", media_type="audio/webm"))
    spoken, reading = asyncio.run(service.speak(ENGLISH))

    assert text == "hello"
    ear = registry.get_default_transcription_model().model
    assert ear.calls == [(b"sound", "a.webm", "audio/webm")]
    assert spoken.content == b"mp3"
    assert reading.model is registry.get_default_speech_model()
    assert reading.model.model.calls == [(ENGLISH, "heart", False)]


@pytest.mark.parametrize(
    ("text", "language", "expected"),
    [
        (ENGLISH, None, ("hexgrad/kokoro-82m", "heart")),
        (ENGLISH, "it-IT", ("hexgrad/kokoro-82m", "if_sara")),
        (FRENCH, None, ("microsoft/mai-voice-2-flash", "Soleil")),
        (LONG, None, ("microsoft/mai-voice-2", "Harper")),
        # A narration model with no voice for a language reads it in its own, never in
        # the default model's.
        (LONG, "it", ("microsoft/mai-voice-2", "Harper")),
    ],
)
def test_openrouter_follows_the_language_and_the_length(text, language, expected) -> None:
    assert _reads(_service(_registry()), text, language=language) == expected


def test_a_narration_model_is_told_it_narrates() -> None:
    _, reading = asyncio.run(_service(_registry()).speak(FRENCH))
    assert reading.model.model.calls == [(FRENCH, "Soleil", True)]


@pytest.mark.parametrize("text", [ENGLISH, FRENCH, LONG])
def test_another_providers_default_reads_everything(text: str) -> None:
    service = _service(_registry(ModelProvider.OPENAI))
    assert _reads(service, text) == ("hexgrad/kokoro-82m", "heart")


def test_the_secrets_still_set_the_routing() -> None:
    registry = _registry()
    named = _service(
        registry,
        OPENROUTER_NARRATION_MODEL="org/teller",
        OPENROUTER_NARRATION_MODEL_FAST="mai-voice-2",
        OPENROUTER_TTS_VOICE="bella",
    )
    assert _reads(named, LONG)[0] == "org/teller"
    assert _reads(named, FRENCH)[0] == "microsoft/mai-voice-2"
    assert _reads(named, ENGLISH) == ("hexgrad/kokoro-82m", "bella")

    plain = _service(registry, OPENROUTER_TTS_AUTO_LANGUAGE="off")
    assert _reads(plain, LONG) == ("hexgrad/kokoro-82m", "heart")
    assert _reads(plain, "Ciao", language="it") == ("hexgrad/kokoro-82m", "heart")


def test_the_configured_voice_reads_for_a_model_that_declares_none() -> None:
    fallback = _service(
        ModelRegistryService(),
        OPENROUTER_API_KEY=OPENROUTER_KEY,
        OPENROUTER_TTS_MODEL="org/tts",
        OPENROUTER_NARRATION_MODEL_FAST="org/teller",
        OPENROUTER_TTS_VOICE="bella",
    )
    assert _reads(fallback, ENGLISH) == ("org/tts", "bella")
    assert _reads(fallback, ENGLISH, "org/tts") == ("org/tts", "bella")
    assert _reads(fallback, FRENCH) == ("org/teller", "bella")
    # A model with voices of its own is never sent another's.
    assert _reads(fallback, LONG) == ("microsoft/mai-voice-2", "en-US-Harper:MAI-Voice-2")


def test_without_its_narration_model_the_default_reads() -> None:
    registry = _registry()
    # Registered, but it does not speak.
    service = _service(registry, OPENROUTER_NARRATION_MODEL="ear")
    assert _reads(service, LONG) == ("hexgrad/kokoro-82m", "heart")


def test_a_request_names_its_model_and_voice_among_the_registered() -> None:
    service = _service(_registry())
    assert _reads(service, ENGLISH, "mai-voice-2", "Ada") == ("microsoft/mai-voice-2", "Ada")
    for unknown in ("org/anything", "ear"):
        with pytest.raises(UnknownSpeechModelError, match=unknown):
            service.reading(ENGLISH, unknown)


def test_models_are_looked_up_and_used_as_the_api() -> None:
    seen: list[str] = []
    registry = _registry()

    def look() -> ModelRegistryService:
        context = current_call_context()
        assert context is not None
        seen.append(str(context.principal))
        return registry

    service = VoiceService([RegistryVoiceModels(look, lambda name: None)])
    asyncio.run(service.transcribe(b"sound", filename="a", media_type="b"))
    asyncio.run(service.speak(ENGLISH))
    assert seen and all("api" in principal for principal in seen)


@pytest.mark.parametrize("absent", [DefaultModelNotResolvedError, ModelNotFoundError])
def test_an_unset_default_is_no_model_in_process_and_over_nats(absent) -> None:
    class Unset(ModelRegistryService):
        def get_default_speech_model(self):
            raise absent("nothing")

        def get_default_transcription_model(self):
            raise absent("nothing")

    service = _service(Unset())
    with pytest.raises(VoiceNotConfiguredError, match="default_speech_model"):
        service.reading(ENGLISH)
    with pytest.raises(VoiceNotConfiguredError, match="default_transcription_model"):
        asyncio.run(service.transcribe(b"sound", filename="a", media_type="b"))


# ------------------------------------------------------- the deprecated secrets


@pytest.mark.parametrize(
    ("secrets", "provider"),
    [
        ({"OPENROUTER_API_KEY": OPENROUTER_KEY, "OPENAI_API_KEY": OPENAI_KEY}, "openrouter"),
        ({"OPENAI_API_KEY": OPENROUTER_KEY}, "openrouter"),
        ({"OPENAI_API_KEY": OPENAI_KEY}, "openai"),
        ({"OPENROUTER_API_KEY": "not-openrouter", "OPENAI_API_KEY": OPENAI_KEY}, "openai"),
        ({"{own}": OPENAI_KEY, "OPENROUTER_API_KEY": OPENROUTER_KEY}, "openai"),
        ({"{own}": OPENROUTER_KEY}, "openrouter"),
    ],
)
def test_without_a_default_the_keys_choose_as_before(secrets, provider) -> None:
    def models(own: str) -> SecretVoiceModels:
        return SecretVoiceModels({k.format(own=own): v for k, v in secrets.items()}.get)

    ear = models("OPENAI_TRANSCRIBE_API_KEY").transcription()
    mouth = models("OPENAI_SPEECH_API_KEY").speech()
    assert ear is not None and mouth is not None
    assert (ear.provider, mouth.provider) == (provider, provider)
    expected = {
        "openrouter": ("openai/gpt-4o-transcribe", "hexgrad/kokoro-82m", "af_heart"),
        "openai": ("gpt-4o-transcribe", "tts-1", "alloy"),
    }[provider]
    assert (ear.model_id, mouth.model_id, mouth.default_voice) == expected


def test_the_fallback_reads_as_before() -> None:
    service = _service(ModelRegistryService(), OPENROUTER_API_KEY=OPENROUTER_KEY)
    assert _reads(service, ENGLISH) == ("hexgrad/kokoro-82m", "af_heart")
    assert _reads(service, FRENCH) == (
        "microsoft/mai-voice-2-flash",
        "fr-FR-Soleil:MAI-Voice-2",
    )
    assert _reads(service, LONG)[0] == "microsoft/mai-voice-2"
    assert _reads(service, ENGLISH, "microsoft/mai-voice-2")[0] == "microsoft/mai-voice-2"
    with pytest.raises(UnknownSpeechModelError):
        service.reading(ENGLISH, "org/anything")


def test_the_fallbacks_secrets_name_its_models() -> None:
    router = _service(
        ModelRegistryService(), OPENROUTER_API_KEY=OPENROUTER_KEY, OPENROUTER_TTS_MODEL="org/tts"
    )
    assert _reads(router, ENGLISH)[0] == "org/tts"
    native = _service(
        ModelRegistryService(),
        OPENAI_API_KEY=OPENAI_KEY,
        OPENAI_TTS_MODEL="gpt-4o-mini-tts",
        OPENAI_TTS_VOICE="nova",
    )
    # OpenAI reads French itself: MAI-Voice is OpenRouter's.
    assert _reads(native, FRENCH) == ("gpt-4o-mini-tts", "nova")


def test_the_fallback_says_once_that_it_is_deprecated(monkeypatch) -> None:
    said: list[str] = []
    monkeypatch.setattr(secret_models, "_warned", set())
    monkeypatch.setattr(secret_models.logger, "warning", said.append)
    models = SecretVoiceModels({"OPENAI_API_KEY": OPENAI_KEY}.get)

    for _ in range(3):
        models.transcription()
        models.speech()

    assert len(said) == 2
    assert "default_transcription_model" in said[0] and "Deprecated" in said[0]
    assert "default_speech_model" in said[1]
    assert OPENAI_KEY not in "".join(said)


def test_long_is_two_hundred_and_twenty_characters() -> None:
    service = _service(_registry())
    assert not service.reading("a" * (NARRATION_MIN_CHARS - 1), language="en").narration
    assert service.reading("a" * NARRATION_MIN_CHARS, language="en").narration

"""The audio endpoints OpenAI and OpenRouter share, against a fake transport."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from naas_abi_core.models.Audio import ModelProviderError, ModelProviderTimeoutError
from naas_abi_core.services.model_registry.adapters.secondary.openai_compatible_audio import (
    OpenAICompatibleSpeech,
    OpenAICompatibleTranscriber,
)

ENDPOINT = {
    "base_url": "https://provider.test/v1/",
    "api_key": "the-key",
    "model_id": "org/model",
}


@pytest.fixture
def provider(monkeypatch):
    """``answer(handler)``: what the provider does; the requests it got."""
    requests: list[httpx.Request] = []
    client = httpx.AsyncClient

    def answer(handler):
        def handle(request: httpx.Request) -> httpx.Response:
            request.read()
            requests.append(request)
            return handler(request)

        monkeypatch.setattr(
            httpx,
            "AsyncClient",
            lambda **kw: client(transport=httpx.MockTransport(handle), **kw),
        )
        return requests

    return answer


def _raise(error):
    def handler(request):
        raise error

    return handler


def test_a_recording_is_sent_as_a_file(provider):
    requests = provider(lambda _: httpx.Response(200, json={"text": "Bonjour"}))
    transcriber = OpenAICompatibleTranscriber(
        **ENDPOINT, headers=lambda: {"X-Title": "Demo"}
    )

    text = asyncio.run(
        transcriber.atranscribe(b"sound", filename="a.webm", media_type="audio/webm")
    )

    assert text == "Bonjour"
    (request,) = requests
    assert str(request.url) == "https://provider.test/v1/audio/transcriptions"
    assert request.headers["authorization"] == "Bearer the-key"
    assert request.headers["x-title"] == "Demo"
    for part in (b"org/model", b'filename="a.webm"', b"audio/webm", b"sound"):
        assert part in request.content


def test_a_text_is_read_aloud(provider):
    requests = provider(
        lambda _: httpx.Response(
            200, content=b"ID3", headers={"content-type": "audio/mpeg"}
        )
    )
    speech = OpenAICompatibleSpeech(**ENDPOINT, narration_options={"speed": 0.95})

    spoken = asyncio.run(speech.aspeak("Hello.", voice="alloy"))
    asyncio.run(speech.aspeak("Once upon a time.", narration=True))

    assert (spoken.content, spoken.media_type) == (b"ID3", "audio/mpeg")
    assert str(requests[0].url) == "https://provider.test/v1/audio/speech"
    base = {"model": "org/model", "response_format": "mp3"}
    assert json.loads(requests[0].content) == {
        **base,
        "input": "Hello.",
        "voice": "alloy",
    }
    assert json.loads(requests[1].content) == {
        **base,
        "input": "Once upon a time.",
        "speed": 0.95,
    }


@pytest.mark.parametrize("status", [401, 403, 429, 500])
def test_a_refusal_names_its_status_and_not_its_words(provider, status):
    provider(lambda _: httpx.Response(status, text="bad key sk-secret"))

    for call in (
        OpenAICompatibleTranscriber(**ENDPOINT).atranscribe(b"sound"),
        OpenAICompatibleSpeech(**ENDPOINT).aspeak("Hello."),
    ):
        with pytest.raises(ModelProviderError) as exc_info:
            asyncio.run(call)
        assert str(exc_info.value) == f"the provider answered {status}"


def test_silence_is_a_timeout_and_no_network_a_failure(provider):
    speech = OpenAICompatibleSpeech(**ENDPOINT)

    provider(_raise(httpx.ReadTimeout("slow")))
    with pytest.raises(ModelProviderTimeoutError):
        asyncio.run(speech.aspeak("Hello."))

    provider(_raise(httpx.ConnectError("no route to 10.0.0.1")))
    with pytest.raises(ModelProviderError) as exc_info:
        asyncio.run(speech.aspeak("Hello."))
    assert not isinstance(exc_info.value, ModelProviderTimeoutError)
    assert "10.0.0.1" not in str(exc_info.value)


def test_an_answer_that_is_not_a_transcription(provider):
    provider(lambda _: httpx.Response(200, text="<html>"))
    with pytest.raises(ModelProviderError, match="not a transcription"):
        asyncio.run(OpenAICompatibleTranscriber(**ENDPOINT).atranscribe(b"sound"))

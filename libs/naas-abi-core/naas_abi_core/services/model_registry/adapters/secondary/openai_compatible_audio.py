"""Speech to text and text to speech of any provider with OpenAI's audio endpoints
(``/audio/transcriptions``, ``/audio/speech``). A provider module gives its base
URL, its key and what is its own (headers, a narration's options)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

import httpx
from naas_abi_core import logger
from naas_abi_core.models.Audio import (
    ModelProviderError,
    ModelProviderTimeoutError,
    SpeechSynthesizer,
    SpokenAudio,
    Transcriber,
)

TIMEOUT = httpx.Timeout(connect=10.0, read=180.0, write=60.0, pool=30.0)

# Read at each call: they may come from settings known after the model is built.
Headers = Callable[[], Mapping[str, str]]


class _AudioEndpoint:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model_id: str,
        headers: Headers | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._model_id = model_id
        self._headers = headers

    async def _post(self, path: str, **request: Any) -> httpx.Response:
        headers = {
            **(self._headers() if self._headers else {}),
            "Authorization": f"Bearer {self._api_key}",
        }
        try:
            async with httpx.AsyncClient(
                timeout=TIMEOUT, follow_redirects=True
            ) as client:
                response = await client.post(
                    f"{self._base_url}{path}", headers=headers, **request
                )
        except httpx.TimeoutException as exc:
            raise ModelProviderTimeoutError("the provider did not answer") from exc
        except httpx.HTTPError as exc:
            logger.warning(f"{self._model_id}: {type(exc).__name__}: {exc}")
            raise ModelProviderError("the provider could not be reached") from exc
        if response.status_code >= 400:
            # The provider's words stay in the log: they may speak of the account.
            logger.warning(
                f"{self._model_id}: the provider answered {response.status_code}: "
                f"{response.text[:500]}"
            )
            raise ModelProviderError(
                f"the provider answered {response.status_code}",
                status_code=response.status_code,
            )
        return response


class OpenAICompatibleTranscriber(_AudioEndpoint, Transcriber):
    async def atranscribe(
        self,
        audio: bytes,
        *,
        filename: str = "recording.webm",
        media_type: str = "application/octet-stream",
    ) -> str:
        response = await self._post(
            "/audio/transcriptions",
            data={"model": self._model_id, "response_format": "json"},
            files={"file": (filename, audio, media_type)},
        )
        try:
            payload = response.json()
        except ValueError:
            payload = None
        if not isinstance(payload, dict):
            raise ModelProviderError("the provider's answer is not a transcription")
        return str(payload.get("text") or "")


class OpenAICompatibleSpeech(_AudioEndpoint, SpeechSynthesizer):
    def __init__(
        self, *, narration_options: Mapping[str, Any] | None = None, **endpoint: Any
    ) -> None:
        """``narration_options``: what the request adds to have a text read as a
        story; none when the model has no such option."""
        super().__init__(**endpoint)
        self._narration_options = dict(narration_options or {})

    async def aspeak(
        self, text: str, *, voice: str | None = None, narration: bool = False
    ) -> SpokenAudio:
        payload: dict[str, Any] = {
            "model": self._model_id,
            "input": text,
            "response_format": "mp3",
        }
        if voice:
            payload["voice"] = voice
        if narration:
            payload.update(self._narration_options)
        response = await self._post("/audio/speech", json=payload)
        return SpokenAudio(
            content=response.content,
            media_type=response.headers.get("content-type") or "audio/mpeg",
        )

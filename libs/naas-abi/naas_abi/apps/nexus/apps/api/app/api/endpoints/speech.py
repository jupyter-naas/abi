"""Read aloud: a text as audio."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse, Response
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.any_workspace import (
    allowed_in_any_workspace,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares
from naas_abi.apps.nexus.apps.api.app.services.voice.factory import voice_service
from naas_abi.apps.nexus.apps.api.app.services.voice.port import (
    UnknownSpeechModelError,
    VoiceNotConfiguredError,
)
from naas_abi.apps.nexus.apps.api.app.services.voice.text import prepare_speech_text
from naas_abi_core.models.Audio import (
    ModelBusyError,
    ModelProviderError,
    ModelProviderTimeoutError,
)
from pydantic import BaseModel, Field

router = APIRouter(
    dependencies=[
        Depends(get_current_user_required),
        declares("Speak"),
        allowed_in_any_workspace("Speak"),
    ]
)


class SpeechRequest(BaseModel):
    text: str = Field(..., min_length=1)
    voice: str | None = None
    # A speech model of this deployment, by its id in the registry.
    model: str | None = None
    language: str | None = None


@router.post("", include_in_schema=True)
@router.post("/", include_in_schema=False)
async def synthesize_speech(body: SpeechRequest) -> Response:
    prepared = prepare_speech_text(body.text)
    if not prepared:
        return JSONResponse({"error": "No speakable text provided"}, status_code=400)

    try:
        spoken, reading = await voice_service().speak(
            prepared,
            model_id=(body.model or "").strip() or None,
            voice=(body.voice or "").strip() or None,
            language=(body.language or "").strip() or None,
        )
    except UnknownSpeechModelError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except VoiceNotConfiguredError as exc:
        return JSONResponse({"error": str(exc)}, status_code=500)
    except ModelBusyError:
        return JSONResponse({"error": "Read aloud is busy, try again"}, status_code=503)
    except ModelProviderTimeoutError:
        return JSONResponse({"error": "Speech request timed out"}, status_code=504)
    except ModelProviderError as exc:
        # The provider's 401 is about the platform's key, never the caller's session.
        return JSONResponse({"error": f"Speech synthesis failed: {exc}"}, status_code=502)

    return Response(
        content=spoken.content,
        media_type=spoken.media_type,
        headers={
            "Cache-Control": "no-store",
            "X-TTS-Model": reading.model.model_id,
            "X-TTS-Voice": reading.voice or "",
            "X-TTS-Language": reading.language,
        },
    )

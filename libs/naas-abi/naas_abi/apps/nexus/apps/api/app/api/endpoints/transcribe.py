"""Dictation: the text said in a recording."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import JSONResponse
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.any_workspace import (
    allowed_in_any_workspace,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares
from naas_abi.apps.nexus.apps.api.app.services.voice.factory import voice_service
from naas_abi.apps.nexus.apps.api.app.services.voice.port import (
    VoiceNotConfiguredError,
)
from naas_abi_core.models.Audio import (
    MAX_AUDIO_BYTES,
    ModelBusyError,
    ModelProviderError,
    ModelProviderTimeoutError,
)

router = APIRouter(
    dependencies=[
        Depends(get_current_user_required),
        declares("Transcribe"),
        allowed_in_any_workspace("Transcribe"),
    ]
)


@router.post("", include_in_schema=True)
@router.post("/", include_in_schema=False)
async def transcribe_audio(
    audio: UploadFile = File(...),
    conversation_id: str | None = Form(default=None, alias="conversation_id"),
) -> JSONResponse:
    preserved = {"conversation_id": (conversation_id or "").strip() or None}

    # One byte more than the limit is enough to know it is passed.
    content = await audio.read(MAX_AUDIO_BYTES + 1)
    if not content:
        return JSONResponse({"error": "Missing audio file"}, status_code=400)
    if len(content) > MAX_AUDIO_BYTES:
        return JSONResponse({"error": "Recording above 25 MB", **preserved}, status_code=413)

    try:
        text = await voice_service().transcribe(
            content,
            filename=audio.filename or "recording.webm",
            media_type=audio.content_type or "application/octet-stream",
        )
    except VoiceNotConfiguredError as exc:
        return JSONResponse({"error": str(exc), **preserved}, status_code=500)
    except ModelBusyError:
        return JSONResponse({"error": "Dictation is busy, try again", **preserved}, status_code=503)
    except ModelProviderTimeoutError:
        return JSONResponse(
            {"error": "Transcription request timed out", **preserved}, status_code=504
        )
    except ModelProviderError as exc:
        # The provider's 401 is about the platform's key, never the caller's session.
        return JSONResponse({"error": f"Transcription failed: {exc}", **preserved}, status_code=502)
    return JSONResponse({"text": text, **preserved})

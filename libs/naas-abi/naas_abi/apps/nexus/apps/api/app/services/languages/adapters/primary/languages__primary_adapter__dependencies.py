"""The languages service of a request, and the check a route makes of a language it stores."""

from __future__ import annotations

from fastapi import Depends, HTTPException
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from naas_abi.apps.nexus.apps.api.app.core.languages import SUPPORTED_LANGUAGES, language_error
from naas_abi.apps.nexus.apps.api.app.services.languages.adapters.secondary.postgres import (
    PostgresLanguagesStore,
)
from naas_abi.apps.nexus.apps.api.app.services.languages.service import LanguagesService
from sqlalchemy.ext.asyncio import AsyncSession


def get_languages_service(db: AsyncSession = Depends(get_db)) -> LanguagesService:
    return LanguagesService(PostgresLanguagesStore(db))


async def require_language(languages: LanguagesService, code: str | None) -> None:
    """422 unless ``code`` is a language Nexus has: a catalog's, or one an administrator added
    (Platform Settings › Language). Empty is no language: the caller's to allow or not."""
    if not code or code in SUPPORTED_LANGUAGES:
        return
    known = await languages.codes()
    if code not in known:
        raise HTTPException(status_code=422, detail=language_error(known))

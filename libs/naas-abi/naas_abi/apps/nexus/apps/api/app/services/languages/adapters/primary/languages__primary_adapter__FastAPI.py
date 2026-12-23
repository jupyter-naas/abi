"""``/api/languages``: the web app's languages and the texts changed over its catalogs
(Platform Settings › Language, #2193).

The two ``GET`` are public: the web server renders every page with them, the sign-in page
included, and has no session to ask with (as the language routes of #2186). They answer what
the pages show anyone: the languages with their own names, and the edited labels.

``POST`` adds a language, ``PATCH`` and ``DELETE /{code}`` rename and remove an added one, and
``PUT /texts`` saves edited texts; all declare
``nexus:UpdatePlatformLanguages`` on ``abi:nexus:platform_languages/-``, which no role holds:
the platform admin does, or whoever a policy grants it. Each change is recorded in the event
log as the settings' ``ConfigurationChange`` (``audited_change``): when it cannot be recorded,
nothing changes (503).
"""

from __future__ import annotations

from collections import Counter

from fastapi import APIRouter, Depends, HTTPException
from naas_abi.apps.nexus.apps.api.app.services.audit import audited_change
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__schemas import (  # noqa: E501
    User,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import guard
from naas_abi.apps.nexus.apps.api.app.services.languages.adapters.primary.languages__primary_adapter__dependencies import (  # noqa: E501
    get_languages_service,
)
from naas_abi.apps.nexus.apps.api.app.services.languages.port import (
    LanguageExistsError,
    TextChange,
)
from naas_abi.apps.nexus.apps.api.app.services.languages.service import (
    InvalidLanguageError,
    InvalidTextsError,
    Language,
    LanguagesService,
    UnknownLanguageError,
)
from pydantic import BaseModel, ConfigDict, Field

router = APIRouter()

UPDATE_LANGUAGES = guard("UpdatePlatformLanguages", workspace=None)
AUDIT_PREFIX = "settings."
AUDIT_SERVICE = "languages"
RESOURCE_ID = "platform_languages"
# Every text of a language at once (about 9,400), and room for more.
MAX_CHANGES = 20_000


class LanguageItem(BaseModel):
    code: str
    # Its own name, the same whatever the interface's language.
    name: str
    # Changes with every save of the language's texts; null while none is edited.
    revision: str | None


class LanguagesResponse(BaseModel):
    languages: list[LanguageItem]


class LanguageTextsResponse(BaseModel):
    # key -> text: only what was changed over the catalog.
    texts: dict[str, str]


class LanguageCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(max_length=16)
    name: str = Field(max_length=200)


class LanguageUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(max_length=200)


class TextChangeItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    language: str = Field(max_length=16)
    key: str = Field(max_length=255)
    # null: back to the catalog's text.
    text: str | None


class TextsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    changes: list[TextChangeItem] = Field(min_length=1, max_length=MAX_CHANGES)


NOT_ADDED = HTTPException(
    status_code=404,
    detail="Not a language added in Platform settings: it is part of Nexus or unknown",
)


def _item(language: Language) -> LanguageItem:
    return LanguageItem(code=language.code, name=language.name, revision=language.revision)


@router.get("", response_model=LanguagesResponse)
async def list_languages(
    service: LanguagesService = Depends(get_languages_service),
) -> LanguagesResponse:
    """Public: the languages a person, a workspace and an organization choose from."""
    return LanguagesResponse(languages=[_item(language) for language in await service.languages()])


@router.get("/{code}/texts", response_model=LanguageTextsResponse)
async def get_language_texts(
    code: str,
    service: LanguagesService = Depends(get_languages_service),
) -> LanguageTextsResponse:
    """Public: the texts changed in a language, over its catalog. None for an unknown one."""
    return LanguageTextsResponse(texts=dict(await service.texts(code)))


@router.post("", response_model=LanguageItem, status_code=201, dependencies=[UPDATE_LANGUAGES])
async def add_language(
    body: LanguageCreate,
    user: User = Depends(get_current_user_required),
    service: LanguagesService = Depends(get_languages_service),
) -> LanguageItem:
    """A new language, active at once: every text starts as the English one."""
    try:
        language = await audited_change(
            AUDIT_PREFIX,
            AUDIT_SERVICE,
            "add_platform_language",
            RESOURCE_ID,
            lambda: service.add(body.code, body.name, user_id=user.id),
            user=user,
            detail=f"{body.code} ({body.name})",
        )
    except LanguageExistsError as exc:
        raise HTTPException(status_code=409, detail=f"Nexus already has {exc}") from exc
    except InvalidLanguageError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _item(language)


@router.put("/texts", status_code=204, dependencies=[UPDATE_LANGUAGES])
async def save_texts(
    body: TextsUpdate,
    user: User = Depends(get_current_user_required),
    service: LanguagesService = Depends(get_languages_service),
) -> None:
    """Save edited texts, all or none: 422 names the texts that do not keep the variables,
    plural forms or tags of the English ones."""
    changes = [TextChange(c.language, c.key, c.text) for c in body.changes]
    counts = Counter(change.language for change in changes)
    try:
        await audited_change(
            AUDIT_PREFIX,
            AUDIT_SERVICE,
            "save_platform_texts",
            RESOURCE_ID,
            lambda: service.save_texts(changes, user_id=user.id),
            user=user,
            detail=", ".join(f"{code}: {n} texts" for code, n in sorted(counts.items())),
        )
    except InvalidTextsError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.patch("/{code}", status_code=204, dependencies=[UPDATE_LANGUAGES])
async def rename_language(
    code: str,
    body: LanguageUpdate,
    user: User = Depends(get_current_user_required),
    service: LanguagesService = Depends(get_languages_service),
) -> None:
    """Rename an added language (its own name, in every Language field)."""
    try:
        await audited_change(
            AUDIT_PREFIX,
            AUDIT_SERVICE,
            "rename_platform_language",
            RESOURCE_ID,
            lambda: service.rename(code, body.name, user_id=user.id),
            user=user,
            detail=f"{code} ({body.name})",
        )
    except UnknownLanguageError as exc:
        raise NOT_ADDED from exc
    except InvalidLanguageError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.delete("/{code}", status_code=204, dependencies=[UPDATE_LANGUAGES])
async def remove_language(
    code: str,
    user: User = Depends(get_current_user_required),
    service: LanguagesService = Depends(get_languages_service),
) -> None:
    """Remove an added language with its translations. Whoever chose it follows the next level."""
    try:
        await audited_change(
            AUDIT_PREFIX,
            AUDIT_SERVICE,
            "remove_platform_language",
            RESOURCE_ID,
            lambda: service.remove(code, user_id=user.id),
            user=user,
            detail=code,
        )
    except UnknownLanguageError as exc:
        raise NOT_ADDED from exc

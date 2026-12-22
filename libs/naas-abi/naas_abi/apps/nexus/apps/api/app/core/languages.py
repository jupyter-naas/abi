"""The languages the Nexus web app speaks (#2138): what an account's ``language``, a
workspace's ``language`` and an organization's ``default_language`` may name.

One list, ``languages.json`` at the root of the Nexus app (``apps/nexus/languages.json``),
read here and by the web app (``apps/web/src/i18n/config.ts``). It ships in the
``naas-abi`` wheel (package data) and in the web image (copied next to ``apps/web``).
The web app has one catalog per language (``apps/web/messages/<code>.json``). The API
does not translate its own messages: it only keeps the choices.

Three levels choose a page's language (#2186, D4): the person (Not set or a language),
then the workspace (Not set or a language), then the organization (always a language,
``en`` when it has none). There is no platform default and no browser language.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel

LANGUAGES_FILE = Path(__file__).resolve().parents[4] / "languages.json"

SUPPORTED_LANGUAGES: tuple[str, ...] = tuple(
    entry["code"] for entry in json.loads(LANGUAGES_FILE.read_text(encoding="utf-8"))
)

# The language of an organization that has none stored (existing ones), and the last fallback.
DEFAULT_LANGUAGE = "en"


def valid_language(code: object) -> bool:
    """Whether ``code`` is a language the web app has (``en``, ``fr``)."""
    return isinstance(code, str) and code in SUPPORTED_LANGUAGES


def language_error() -> str:
    """The validation message of a language that is not supported."""
    return f"language is one of {', '.join(SUPPORTED_LANGUAGES)}"


class LanguageResponse(BaseModel):
    """What the public language routes answer: a language code, nothing else."""

    language: str


def effective_language(workspace: str | None, organization: str | None) -> str:
    """The language a workspace gives the people who chose none: its own, else its
    organization's, else English. An unknown code (a language removed since) is skipped."""
    for code in (workspace, organization):
        if valid_language(code):
            return str(code)
    return DEFAULT_LANGUAGE


def _organization_language(value: str | None) -> str:
    if not valid_language(value):
        raise ValueError(f"default_{language_error()} (an organization always has one)")
    return str(value)


# An organization's language: a language the web app has. It is never empty: null and "" are
# refused, so the field cannot be cleared (an organization stored without one reads as ``en``).
OrganizationLanguage = Annotated[str, AfterValidator(_organization_language)]


def _workspace_language(value: str | None) -> str:
    if value is None or value == "":
        return ""
    if not valid_language(value):
        raise ValueError(f"workspace_{language_error()}")
    return value


# A workspace's language on update: a language the web app has, or "" (null reads the same) for
# Not set, which clears it.
WorkspaceLanguage = Annotated[str | None, AfterValidator(_workspace_language)]

_log = logging.getLogger(__name__)


def drop_retired_default_language(data: Any) -> Any:
    """``tenant.default_language`` is gone (#2186): the platform has no default language. A
    configuration that still sets it is read without it, with a warning, instead of failing to
    start (the tenant block refuses unknown keys)."""
    if isinstance(data, dict) and "default_language" in data:
        _log.warning(
            "tenant.default_language is ignored: a page's language comes from the person, "
            "their workspace and its organization (Nexus #2186). Remove it from the configuration."
        )
        return {key: value for key, value in data.items() if key != "default_language"}
    return data

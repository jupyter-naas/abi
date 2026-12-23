"""The languages the Nexus web app speaks (#2138): what an account's ``language``, a
workspace's ``language`` and an organization's ``default_language`` may name.

They are the catalogs' (below) and those a platform admin added (Platform Settings ›
Language, #2193), which the database holds (``services/languages``). The types below say
only whether a request may leave the language empty: a route that stores one asks
``require_language`` whether Nexus has it.

The catalogs' list is ``languages.json`` at the root of the Nexus app (``apps/nexus/languages.json``),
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
from collections.abc import Collection
from pathlib import Path
from typing import Annotated

from pydantic import AfterValidator, BaseModel

_NEXUS = Path(__file__).resolve().parents[4]
LANGUAGES_FILE = _NEXUS / "languages.json"
# The source of every text of the web app: what an edited text is checked against
# (``services/languages``). Package data of the wheel, as the list of languages.
ENGLISH_CATALOG_FILE = _NEXUS / "apps" / "web" / "messages" / "en.json"

# The languages that have a catalog, each with its own name.
CATALOG_LANGUAGES: tuple[tuple[str, str], ...] = tuple(
    (entry["code"], entry["name"])
    for entry in json.loads(LANGUAGES_FILE.read_text(encoding="utf-8"))
)
SUPPORTED_LANGUAGES: tuple[str, ...] = tuple(code for code, _ in CATALOG_LANGUAGES)

# The language of an organization that has none stored (existing ones), and the last fallback.
DEFAULT_LANGUAGE = "en"


def language_error(known: Collection[str]) -> str:
    """The validation message of a language that is not one of ``known``."""
    return f"language is one of {', '.join(sorted(known))}"


class LanguageResponse(BaseModel):
    """What the public language routes answer: a language code, nothing else."""

    language: str


def effective_language(
    workspace: str | None,
    organization: str | None,
    known: Collection[str],
) -> str:
    """The language a workspace gives the people who chose none: its own, else its
    organization's, else English. A code that is not one of ``known`` (a language removed
    since) is skipped."""
    for code in (workspace, organization):
        if code and code in known:
            return code
    return DEFAULT_LANGUAGE


def _never_empty(value: str | None) -> str:
    if not value:
        raise ValueError("default_language is never empty (an organization always has one)")
    return value


# An organization's language. It is never empty: null and "" are refused, so the field cannot
# be cleared (an organization stored without one reads as ``en``).
OrganizationLanguage = Annotated[str, AfterValidator(_never_empty)]

# A workspace's language on update: "" (null reads the same) is Not set, which clears it.
WorkspaceLanguage = Annotated[str | None, AfterValidator(lambda value: value or "")]

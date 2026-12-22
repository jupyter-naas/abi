"""The languages the Nexus web app speaks (#2138): what an account's ``language``, a
workspace's ``language`` and an organization's ``default_language`` may name.

They are the catalogs' (below) and those a platform admin added (Platform Settings ›
Language, #2193), which the database holds (``services/languages``). A request body is
checked here for the shape of a code, then by its route for a language Nexus has
(``require_language``).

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
import re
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

# A language, a script, a region (``de``, ``pt-BR``, ``zh-Hant``), as the web app writes them;
# never the pseudo-language of its development (``en-XA``).
_CODE = re.compile(r"(?!en-XA$)[a-z]{2,3}(-[A-Z][a-z]{3})?(-([A-Z]{2}|[0-9]{3}))?")

# The language of an organization that has none stored (existing ones), and the last fallback.
DEFAULT_LANGUAGE = "en"


def well_formed_language(code: object) -> bool:
    """Whether ``code`` is written as a language code; Nexus may not have the language."""
    return isinstance(code, str) and _CODE.fullmatch(code) is not None


def language_error(known: Collection[str] = SUPPORTED_LANGUAGES) -> str:
    """The validation message of a language that is not one of ``known``."""
    return f"language is one of {', '.join(sorted(known))}"


class LanguageResponse(BaseModel):
    """What the public language routes answer: a language code, nothing else."""

    language: str


def effective_language(
    workspace: str | None,
    organization: str | None,
    known: Collection[str] = SUPPORTED_LANGUAGES,
) -> str:
    """The language a workspace gives the people who chose none: its own, else its
    organization's, else English. A code that is not one of ``known`` (a language removed
    since) is skipped."""
    for code in (workspace, organization):
        if code and code in known:
            return code
    return DEFAULT_LANGUAGE


def _organization_language(value: str | None) -> str:
    if not well_formed_language(value):
        raise ValueError("default_language is a language code (an organization always has one)")
    return str(value)


# An organization's language, a code. It is never empty: null and "" are
# refused, so the field cannot be cleared (an organization stored without one reads as ``en``).
OrganizationLanguage = Annotated[str, AfterValidator(_organization_language)]


def _workspace_language(value: str | None) -> str:
    if value is None or value == "":
        return ""
    if not well_formed_language(value):
        raise ValueError("language is a language code, or empty for Not set")
    return value


# A workspace's language on update: a code, or "" (null reads the same) for
# Not set, which clears it.
WorkspaceLanguage = Annotated[str | None, AfterValidator(_workspace_language)]

"""The languages of the web app and its texts, as a platform admin changes them (Platform
Settings › Language, #2193).

The catalogs that ship with the code stay the source. The languages are ``languages.json``'s
and the added ones; an edited text goes over the catalog's, and is refused when it does not
keep the variables, plural forms and tags of the English message (``icu.py``): it would break
the page that shows it.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from functools import cache

from babel import Locale
from babel.core import UnknownLocaleError
from naas_abi.apps.nexus.apps.api.app.core.languages import (
    CATALOG_LANGUAGES,
    ENGLISH_CATALOG_FILE,
    SUPPORTED_LANGUAGES,
)
from naas_abi.apps.nexus.apps.api.app.services.languages.icu import compare_messages
from naas_abi.apps.nexus.apps.api.app.services.languages.port import (
    AddedLanguage,
    LanguageExistsError,
    LanguagesStorePort,
    TextChange,
)

logger = logging.getLogger(__name__)

# A language, a script, a region (``de``, ``pt-BR``, ``zh-Hant``), as the web app writes them
# (``isLanguageCode``); never the pseudo-language of its development (``en-XA``).
_CODE = re.compile(r"(?!en-XA$)[a-z]{2,3}(-[A-Z][a-z]{3})?(-([A-Z]{2}|[0-9]{3}))?")
MAX_NAME = 64
MAX_TEXT = 4000
# How many refused texts an answer names.
MAX_REASONS = 5


class InvalidLanguageError(ValueError):
    """A code no language has, or a name that is empty or too long."""


class UnknownLanguageError(LookupError):
    """Not a language an administrator added: one with a catalog is the code's."""


class InvalidTextsError(ValueError):
    """Texts that cannot be saved, with the reasons: nothing was."""


@dataclass(frozen=True)
class Language:
    code: str
    name: str
    # Changes with every save of its texts; None while none is edited.
    revision: str | None


@cache
def english_texts() -> Mapping[str, str]:
    """Every text of ``en.json``, by its dotted key."""
    texts: dict[str, str] = {}

    def read(tree: dict, prefix: str) -> None:
        for name, value in tree.items():
            if isinstance(value, dict):
                read(value, f"{prefix}{name}.")
            else:
                texts[f"{prefix}{name}"] = value

    read(json.loads(ENGLISH_CATALOG_FILE.read_text(encoding="utf-8")), "")
    return texts


class LanguagesService:
    def __init__(self, store: LanguagesStorePort) -> None:
        self._store = store

    async def languages(self) -> list[Language]:
        """The catalogs' languages, then the added ones."""
        revisions = await self._store.revisions()
        shipped = {code for code, _ in CATALOG_LANGUAGES}
        # A language added before a release shipped its catalog: the catalog's name, and the
        # edits still go over it.
        added = [a for a in await self._store.added() if a.code not in shipped]
        return [
            *(Language(code, name, revisions.get(code)) for code, name in CATALOG_LANGUAGES),
            *(Language(a.code, a.name, revisions.get(a.code)) for a in added),
        ]

    async def codes(self) -> frozenset[str]:
        added = await self._store.added()
        return frozenset([code for code, _ in CATALOG_LANGUAGES] + [a.code for a in added])

    async def texts(self, language: str) -> Mapping[str, str]:
        """The texts edited in a language; none for one Nexus does not have."""
        return await self._store.texts(language)

    async def add(self, code: str, name: str, *, user_id: str | None) -> Language:
        """A new language, active at once. ``code`` is one CLDR knows (``de``, ``pt-BR``): the
        dates, numbers and plural forms of its pages follow it."""
        code, name = code.strip(), name.strip()
        if not _CODE.fullmatch(code) or not _known_to_cldr(code):
            raise InvalidLanguageError(
                f"{code or 'An empty code'} is not a language code (such as de or pt-BR)"
            )
        _check_name(name)
        if code in await self.codes():
            raise LanguageExistsError(code)
        await self._store.add(AddedLanguage(code, name), user_id=user_id)
        logger.info("Language %s (%s) added by %s", code, name, user_id)
        return Language(code, name, None)

    async def rename(self, code: str, name: str, *, user_id: str | None) -> None:
        """Change the name of an added language. Raises ``UnknownLanguageError``."""
        name = name.strip()
        _check_name(name)
        await self._require_added(code)
        await self._store.rename(code, name)
        logger.info("Language %s renamed %s by %s", code, name, user_id)

    async def remove(self, code: str, *, user_id: str | None) -> None:
        """Remove an added language and its translations. The people, workspaces and
        organizations that chose it follow the next level, as for any language Nexus does not
        have (``effective_language``). Raises ``UnknownLanguageError``."""
        await self._require_added(code)
        await self._store.remove(code)
        logger.info("Language %s removed by %s", code, user_id)

    async def _require_added(self, code: str) -> None:
        added = {language.code for language in await self._store.added()}
        if code in SUPPORTED_LANGUAGES or code not in added:
            raise UnknownLanguageError(code)

    async def save_texts(self, changes: Collection[TextChange], *, user_id: str | None) -> None:
        """Save the edits, all or none. Raises ``InvalidTextsError``."""
        codes = await self.codes()
        refused = [
            f"{change.key} ({change.language}) {reason}"
            for change in changes
            if (reason := _refusal(change, codes))
        ]
        if refused:
            raise InvalidTextsError("; ".join(refused[:MAX_REASONS]))
        # The last word on a text sent twice.
        latest = {(change.language, change.key): change for change in changes}
        await self._store.save(list(latest.values()), user_id=user_id)
        logger.info("%d texts saved by %s", len(latest), user_id)


def _check_name(name: str) -> None:
    if not name or len(name) > MAX_NAME:
        raise InvalidLanguageError(f"A language has a name of 1 to {MAX_NAME} characters")


def _known_to_cldr(code: str) -> bool:
    try:
        Locale.parse(code, sep="-")
    except (UnknownLocaleError, ValueError):
        return False
    return True


def _refusal(change: TextChange, codes: Collection[str]) -> str | None:
    """Why a change cannot be saved, in words; None when it can."""
    if change.language not in codes:
        return "is in a language Nexus does not have"
    if change.text is None:
        # Forgetting an edit is always possible, of a text a later version dropped too.
        return None
    english = english_texts().get(change.key)
    if english is None:
        return "is not a text of Nexus"
    if not change.text.strip():
        return "is empty"
    if len(change.text) > MAX_TEXT:
        return f"is longer than {MAX_TEXT} characters"
    problems = compare_messages(english, change.text, change.language)
    return ", ".join(str(problem) for problem in problems) or None

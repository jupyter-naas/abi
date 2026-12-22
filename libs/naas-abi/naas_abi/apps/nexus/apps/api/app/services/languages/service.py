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
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from functools import cache

from babel import Locale
from babel.core import UnknownLocaleError
from naas_abi.apps.nexus.apps.api.app.core.languages import (
    CATALOG_LANGUAGES,
    ENGLISH_CATALOG_FILE,
    well_formed_language,
)
from naas_abi.apps.nexus.apps.api.app.services.languages.icu import compare_messages
from naas_abi.apps.nexus.apps.api.app.services.languages.port import (
    AddedLanguage,
    LanguageExistsError,
    LanguagesStorePort,
    TextChange,
)

logger = logging.getLogger(__name__)

MAX_NAME = 64
MAX_TEXT = 4000


class InvalidLanguageError(ValueError):
    """A code no language has, or a name that is empty or too long."""


@dataclass(frozen=True)
class RefusedText:
    """A change that was refused, and why, in words."""

    language: str
    key: str
    reason: str


class InvalidTextsError(ValueError):
    """Texts that cannot be saved: nothing was."""

    def __init__(self, refused: list[RefusedText]) -> None:
        self.refused = refused
        super().__init__("; ".join(f"{r.key} ({r.language}) {r.reason}" for r in refused[:5]))


@dataclass(frozen=True)
class Language:
    code: str
    name: str
    # Added by an administrator: it has no catalog, and starts from the English texts.
    added: bool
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
            *(Language(code, name, False, revisions.get(code)) for code, name in CATALOG_LANGUAGES),
            *(Language(a.code, a.name, True, revisions.get(a.code)) for a in added),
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
        if not well_formed_language(code) or not _known_to_cldr(code):
            raise InvalidLanguageError(
                f"{code or 'An empty code'} is not a language code (such as de or pt-BR)"
            )
        if not name or len(name) > MAX_NAME:
            raise InvalidLanguageError(f"A language has a name of 1 to {MAX_NAME} characters")
        if code in await self.codes():
            raise LanguageExistsError(code)
        await self._store.add(AddedLanguage(code, name), user_id=user_id)
        logger.info("Language %s (%s) added by %s", code, name, user_id)
        return Language(code, name, True, None)

    async def save_texts(
        self, changes: Collection[TextChange], *, user_id: str | None
    ) -> list[Language]:
        """Save the edits, all or none. Raises ``InvalidTextsError``."""
        codes = await self.codes()
        refused = [r for change in changes if (r := _refusal(change, codes)) is not None]
        if refused:
            raise InvalidTextsError(refused)
        # The last word on a text sent twice.
        latest = {(change.language, change.key): change for change in changes}
        await self._store.save(list(latest.values()), user_id=user_id)
        logger.info("%d texts saved by %s", len(latest), user_id)
        return await self.languages()


def _known_to_cldr(code: str) -> bool:
    try:
        Locale.parse(code, sep="-")
    except (UnknownLocaleError, ValueError):
        return False
    return True


def _refusal(change: TextChange, codes: Collection[str]) -> RefusedText | None:
    reason: str | None = None
    english = english_texts().get(change.key)
    if change.language not in codes:
        reason = "is in a language Nexus does not have"
    elif change.text is None:
        # Forgetting an edit is always possible, of a text a later version dropped too.
        return None
    elif english is None:
        reason = "is not a text of Nexus"
    elif not change.text.strip():
        reason = "is empty"
    elif len(change.text) > MAX_TEXT:
        reason = f"is longer than {MAX_TEXT} characters"
    else:
        problems = compare_messages(english, change.text, change.language)
        reason = ", ".join(str(problem) for problem in problems) or None
    return RefusedText(change.language, change.key, reason) if reason else None

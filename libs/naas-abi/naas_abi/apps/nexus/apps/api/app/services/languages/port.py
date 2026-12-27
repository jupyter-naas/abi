"""Secondary port: what a platform admin changed of the web app's texts (Platform Settings ›
Language, #2193): the texts edited, by language and key, and the languages added.

The catalogs that ship with the code (``apps/web/messages/<code>.json``, ``languages.json``)
are the source and are never written: this holds only what goes over them.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class AddedLanguage:
    code: str
    # Its own name (Deutsch), whatever the interface's language.
    name: str


@dataclass(frozen=True)
class TextChange:
    """One text of one language; None forgets the edit (the catalog's applies again)."""

    language: str
    key: str
    text: str | None


class LanguageExistsError(ValueError):
    """The language was added already."""


class LanguagesStorePort(ABC):
    @abstractmethod
    async def added(self) -> Sequence[AddedLanguage]:
        """The languages added, oldest first."""

    @abstractmethod
    async def add(self, language: AddedLanguage, *, user_id: str | None) -> None:
        """Keep a new language. Raises ``LanguageExistsError``."""

    @abstractmethod
    async def rename(self, code: str, name: str) -> None:
        """Give an added language another name."""

    @abstractmethod
    async def remove(self, code: str) -> None:
        """Forget an added language and every text edited in it."""

    @abstractmethod
    async def texts(self, language: str) -> Mapping[str, str]:
        """The texts edited in a language, by key."""

    @abstractmethod
    async def revisions(self) -> Mapping[str, str]:
        """For each language with an edited text, a mark that changes with every save of it."""

    @abstractmethod
    async def save(self, changes: Collection[TextChange], *, user_id: str | None) -> None:
        """Apply the changes, all or none."""

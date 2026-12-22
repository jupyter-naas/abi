from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence

from naas_abi.apps.nexus.apps.api.app.services.languages.port import (
    AddedLanguage,
    LanguageExistsError,
    LanguagesStorePort,
    TextChange,
)


class InMemoryLanguagesStore(LanguagesStorePort):
    """For tests. ``saves`` counts the saves, and marks the revisions."""

    def __init__(self) -> None:
        self._added: list[AddedLanguage] = []
        self._texts: dict[str, dict[str, str]] = {}
        self._revisions: dict[str, str] = {}
        self.saves = 0

    async def added(self) -> Sequence[AddedLanguage]:
        return list(self._added)

    async def add(self, language: AddedLanguage, *, user_id: str | None) -> None:
        if any(known.code == language.code for known in self._added):
            raise LanguageExistsError(language.code)
        self._added.append(language)

    async def rename(self, code: str, name: str) -> None:
        self._added = [AddedLanguage(a.code, name) if a.code == code else a for a in self._added]

    async def remove(self, code: str) -> None:
        self._added = [language for language in self._added if language.code != code]
        self._texts.pop(code, None)

    async def texts(self, language: str) -> Mapping[str, str]:
        return dict(self._texts.get(language, {}))

    async def revisions(self) -> Mapping[str, str]:
        return {code: self._revisions[code] for code, texts in self._texts.items() if texts}

    async def save(self, changes: Collection[TextChange], *, user_id: str | None) -> None:
        self.saves += 1
        for change in changes:
            texts = self._texts.setdefault(change.language, {})
            if change.text is None:
                texts.pop(change.key, None)
            else:
                texts[change.key] = change.text
            self._revisions[change.language] = str(self.saves)

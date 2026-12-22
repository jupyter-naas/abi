"""``LanguagesStorePort`` on Nexus's ``ui_languages`` and ``ui_texts`` tables (migration 0088),
PostgreSQL or SQLite."""

from __future__ import annotations

from collections.abc import Collection, Iterator, Mapping, Sequence
from itertools import islice
from typing import Any

from naas_abi.apps.nexus.apps.api.app.models import UiLanguageModel, UiTextModel, _utcnow
from naas_abi.apps.nexus.apps.api.app.services.languages.port import (
    AddedLanguage,
    LanguageExistsError,
    LanguagesStorePort,
    TextChange,
)
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

# Under the bound variables one SQLite statement takes, at five a row.
_CHUNK = 200


def _chunks(items: Collection[Any]) -> Iterator[list[Any]]:
    iterator = iter(items)
    while chunk := list(islice(iterator, _CHUNK)):
        yield chunk


class PostgresLanguagesStore(LanguagesStorePort):
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def added(self) -> Sequence[AddedLanguage]:
        rows = await self.db.execute(
            select(UiLanguageModel.code, UiLanguageModel.name).order_by(
                UiLanguageModel.created_at, UiLanguageModel.code
            )
        )
        return [AddedLanguage(code=row.code, name=row.name) for row in rows]

    async def add(self, language: AddedLanguage, *, user_id: str | None) -> None:
        self.db.add(UiLanguageModel(code=language.code, name=language.name, created_by=user_id))
        try:
            await self.db.commit()
        except IntegrityError as exc:
            await self.db.rollback()
            raise LanguageExistsError(language.code) from exc

    async def rename(self, code: str, name: str) -> None:
        await self.db.execute(
            update(UiLanguageModel).where(UiLanguageModel.code == code).values(name=name)
        )
        await self.db.commit()

    async def remove(self, code: str) -> None:
        await self.db.execute(delete(UiTextModel).where(UiTextModel.language == code))
        await self.db.execute(delete(UiLanguageModel).where(UiLanguageModel.code == code))
        await self.db.commit()

    async def texts(self, language: str) -> Mapping[str, str]:
        rows = await self.db.execute(
            select(UiTextModel.key, UiTextModel.text).where(UiTextModel.language == language)
        )
        return {row.key: row.text for row in rows}

    async def revisions(self) -> Mapping[str, str]:
        """How many texts, and when the last was saved: a write moves the time, a text
        forgotten the number."""
        rows = await self.db.execute(
            select(
                UiTextModel.language,
                func.count().label("texts"),
                func.max(UiTextModel.updated_at).label("saved"),
            ).group_by(UiTextModel.language)
        )
        return {row.language: f"{row.texts}-{row.saved:%Y%m%d%H%M%S%f}" for row in rows}

    async def save(self, changes: Collection[TextChange], *, user_id: str | None) -> None:
        now = _utcnow()
        forgotten: dict[str, list[str]] = {}
        for change in changes:
            if change.text is None:
                forgotten.setdefault(change.language, []).append(change.key)
        for language, keys in forgotten.items():
            for chunk in _chunks(keys):
                await self.db.execute(
                    delete(UiTextModel).where(
                        UiTextModel.language == language, UiTextModel.key.in_(chunk)
                    )
                )
        kept = [
            {
                "language": change.language,
                "key": change.key,
                "text": change.text,
                "updated_by": user_id,
                "updated_at": now,
            }
            for change in changes
            if change.text is not None
        ]
        for chunk in _chunks(kept):
            await self.db.execute(self._upsert(chunk))
        await self.db.commit()

    def _upsert(self, rows: list[dict[str, Any]]) -> Any:
        on_sqlite = self.db.get_bind().dialect.name == "sqlite"
        insert = sqlite.insert if on_sqlite else postgresql.insert
        statement = insert(UiTextModel).values(rows)
        new = statement.excluded
        return statement.on_conflict_do_update(
            index_elements=["language", "key"],
            set_={"text": new.text, "updated_by": new.updated_by, "updated_at": new.updated_at},
        )

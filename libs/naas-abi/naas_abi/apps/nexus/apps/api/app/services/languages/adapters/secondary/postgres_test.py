"""The languages added and the texts edited, in ``ui_languages`` and ``ui_texts`` (migration
0088), on the Nexus tables as ``abi dev`` runs them."""

from __future__ import annotations

import pytest
from naas_abi.apps.nexus.apps.api.app.models import UiTextModel
from naas_abi.apps.nexus.apps.api.app.services.languages.adapters.secondary.postgres import (
    PostgresLanguagesStore,
)
from naas_abi.apps.nexus.apps.api.app.services.languages.port import (
    AddedLanguage,
    LanguageExistsError,
    TextChange,
)

GERMAN = AddedLanguage("de", "Deutsch")


@pytest.mark.asyncio
async def test_languages_are_kept_in_the_order_they_were_added(nexus_db) -> None:
    async with nexus_db() as db:
        store = PostgresLanguagesStore(db)
        assert await store.added() == []
        await store.add(GERMAN, user_id="root")
        await store.add(AddedLanguage("ar", "العربية"), user_id="root")
        assert [language.code for language in await store.added()] == ["de", "ar"]
        with pytest.raises(LanguageExistsError):
            await store.add(GERMAN, user_id="root")
        assert len(await store.added()) == 2


@pytest.mark.asyncio
async def test_texts_are_saved_replaced_and_forgotten(nexus_db) -> None:
    async with nexus_db() as db:
        store = PostgresLanguagesStore(db)
        await store.save(
            [TextChange("fr", "a.b", "un"), TextChange("fr", "a.c", "deux")], user_id="root"
        )
        await store.save(
            [TextChange("fr", "a.b", "UN"), TextChange("fr", "a.c", None)], user_id="other"
        )
        assert await store.texts("fr") == {"a.b": "UN"}
        assert await store.texts("de") == {}
    async with nexus_db() as db:
        row = await db.get(UiTextModel, ("fr", "a.b"))
        assert row is not None and row.updated_by == "other"


@pytest.mark.asyncio
async def test_a_revision_changes_with_every_save_of_its_language(nexus_db) -> None:
    async with nexus_db() as db:
        store = PostgresLanguagesStore(db)
        assert await store.revisions() == {}
        seen = []
        for changes in (
            [TextChange("fr", "a", "1"), TextChange("fr", "b", "1")],
            [TextChange("fr", "a", "2")],
            [TextChange("fr", "b", None)],
        ):
            await store.save(changes, user_id=None)
            seen.append((await store.revisions())["fr"])
        assert len(set(seen)) == 3

        await store.save([TextChange("de", "a", "1")], user_id=None)
        assert (await store.revisions())["fr"] == seen[-1]


@pytest.mark.asyncio
async def test_a_language_is_renamed_then_removed_with_its_texts_alone(nexus_db) -> None:
    async with nexus_db() as db:
        store = PostgresLanguagesStore(db)
        await store.add(GERMAN, user_id=None)
        await store.save([TextChange("de", "a", "1"), TextChange("fr", "a", "1")], user_id=None)
        await store.rename("de", "Hochdeutsch")
        assert await store.added() == [AddedLanguage("de", "Hochdeutsch")]
        await store.remove("de")
        assert await store.added() == []
        assert (await store.texts("de"), await store.texts("fr")) == ({}, {"a": "1"})


@pytest.mark.asyncio
async def test_a_whole_language_is_saved_at_once(nexus_db) -> None:
    async with nexus_db() as db:
        store = PostgresLanguagesStore(db)
        await store.save([TextChange("de", f"k{n}", "x") for n in range(1001)], user_id=None)
        assert len(await store.texts("de")) == 1001
        await store.save([TextChange("de", f"k{n}", None) for n in range(1001)], user_id=None)
        assert await store.texts("de") == {}

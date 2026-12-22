"""The languages of Nexus and its edited texts (#2193)."""

from __future__ import annotations

import pytest
from naas_abi.apps.nexus.apps.api.app.core.languages import SUPPORTED_LANGUAGES
from naas_abi.apps.nexus.apps.api.app.services.languages import service as module
from naas_abi.apps.nexus.apps.api.app.services.languages.adapters.secondary.memory import (
    InMemoryLanguagesStore,
)
from naas_abi.apps.nexus.apps.api.app.services.languages.port import (
    LanguageExistsError,
    TextChange,
)
from naas_abi.apps.nexus.apps.api.app.services.languages.service import (
    MAX_TEXT,
    InvalidLanguageError,
    InvalidTextsError,
    LanguagesService,
    UnknownLanguageError,
    english_texts,
)

THEME = "settings.platform.nav.items.theme"
SECTIONS = "settings.platform.theme.sections"


@pytest.fixture
def store() -> InMemoryLanguagesStore:
    return InMemoryLanguagesStore()


@pytest.fixture
def service(store) -> LanguagesService:
    return LanguagesService(store)


def test_the_english_texts_are_the_catalogs() -> None:
    assert english_texts()[THEME] == "Theme"


@pytest.mark.asyncio
async def test_an_added_language_follows_the_catalogs(service) -> None:
    added = await service.add(" pt-BR ", " Português (Brasil) ", user_id="root")
    assert (added.code, added.name) == ("pt-BR", "Português (Brasil)")
    languages = await service.languages()
    assert [language.code for language in languages] == [*SUPPORTED_LANGUAGES, "pt-BR"]
    assert "pt-BR" in await service.codes()


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["", "xx", "DE", "pt_BR", "deutsch", "en-XA", "de-de", "../en"])
async def test_a_code_no_language_has_is_refused(service, code) -> None:
    with pytest.raises(InvalidLanguageError):
        await service.add(code, "Name", user_id="root")


@pytest.mark.asyncio
async def test_a_language_has_a_name_and_is_added_once(service) -> None:
    with pytest.raises(InvalidLanguageError):
        await service.add("it", "  ", user_id="root")
    await service.add("it", "Italiano", user_id="root")
    for code in ("it", "fr"):
        with pytest.raises(LanguageExistsError):
            await service.add(code, "Again", user_id="root")


@pytest.mark.asyncio
async def test_a_text_is_saved_in_any_language_english_included(service) -> None:
    await service.add("it", "Italiano", user_id="root")
    await service.save_texts(
        [
            TextChange("en", THEME, "Look"),
            TextChange("it", THEME, "Design"),
            TextChange("fr", SECTIONS, "{count, plural, one {# partie} other {# parties}}"),
        ],
        user_id="root",
    )
    assert await service.texts("en") == {THEME: "Look"}
    assert await service.texts("it") == {THEME: "Design"}
    edited = {language.code for language in await service.languages() if language.revision}
    assert edited == {"en", "fr", "it"}

    await service.save_texts([TextChange("en", THEME, None)], user_id="root")
    assert await service.texts("en") == {}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (TextChange("it", THEME, "Design"), "is in a language Nexus does not have"),
        (TextChange("fr", "no.such.key", "x"), "is not a text of Nexus"),
        (TextChange("fr", THEME, " "), "is empty"),
        (TextChange("fr", THEME, "x" * (MAX_TEXT + 1)), "is longer than"),
        (TextChange("fr", SECTIONS, "Sections"), "must keep the variable {count}"),
        (TextChange("fr", THEME, "Thème {x}"), "has a variable the English does not: {x}"),
        (TextChange("fr", THEME, "<b>Thème</b>"), "has a tag the English does not: <b>"),
    ],
)
async def test_one_refused_text_saves_nothing(service, store, change, reason) -> None:
    with pytest.raises(InvalidTextsError) as refused:
        await service.save_texts([TextChange("fr", THEME, "Style"), change], user_id="root")
    assert str(refused.value).startswith(f"{change.key} ({change.language}) {reason}")
    assert store.saves == 0


@pytest.mark.asyncio
async def test_an_added_language_is_renamed_and_removed_with_its_texts(service) -> None:
    await service.add("it", "Italianno", user_id="root")
    await service.save_texts([TextChange("it", THEME, "Design")], user_id="root")
    await service.rename("it", " Italiano ", user_id="root")
    assert (await service.languages())[-1].name == "Italiano"
    with pytest.raises(InvalidLanguageError):
        await service.rename("it", " ", user_id="root")

    await service.remove("it", user_id="root")
    assert "it" not in await service.codes()
    # Added again, it starts from the English.
    await service.add("it", "Italiano", user_id="root")
    assert await service.texts("it") == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["fr", "en", "pl"])
async def test_only_an_added_language_is_renamed_or_removed(service, code) -> None:
    await service.save_texts([TextChange("fr", THEME, "Style")], user_id="root")
    with pytest.raises(UnknownLanguageError):
        await service.rename(code, "Name", user_id="root")
    with pytest.raises(UnknownLanguageError):
        await service.remove(code, user_id="root")
    assert await service.texts("fr") == {THEME: "Style"}


@pytest.mark.asyncio
async def test_an_upgrade_keeps_the_edits(service, monkeypatch) -> None:
    """New keys in ``en.json`` come beside the saved texts; one it dropped can be forgotten."""
    await service.save_texts([TextChange("fr", THEME, "Style")], user_id="root")
    monkeypatch.setattr(module, "english_texts", lambda: {"brand.new.key": "New"})
    await service.save_texts([TextChange("fr", "brand.new.key", "Nouveau")], user_id="root")
    assert await service.texts("fr") == {THEME: "Style", "brand.new.key": "Nouveau"}
    await service.save_texts([TextChange("fr", THEME, None)], user_id="root")
    assert await service.texts("fr") == {"brand.new.key": "Nouveau"}


@pytest.mark.asyncio
async def test_a_release_that_ships_an_added_language_takes_its_place(service, monkeypatch) -> None:
    await service.add("it", "Mein Italiano", user_id="root")
    monkeypatch.setattr(module, "CATALOG_LANGUAGES", (("en", "English"), ("it", "Italiano")))
    languages = [(language.code, language.name) for language in await service.languages()]
    assert languages == [("en", "English"), ("it", "Italiano")]

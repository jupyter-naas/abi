"""``/api/languages`` on a real IAM and database: anyone reads the languages and the edited
texts; only the platform admin adds a language or saves a text
(``nexus:UpdatePlatformLanguages``); an added language is one a person, a workspace and an
organization may choose."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.core.languages import SUPPORTED_LANGUAGES, language_error
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__schemas import (  # noqa: E501
    User,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.membership_routes_test import (  # noqa: F401
    api,
)
from naas_abi.apps.nexus.apps.api.app.services.languages.adapters.primary.languages__primary_adapter__dependencies import (  # noqa: E501
    get_languages_service,
)
from naas_abi.apps.nexus.apps.api.app.services.languages.adapters.primary.languages__primary_adapter__FastAPI import (  # noqa: E501
    router,
)
from naas_abi.apps.nexus.apps.api.app.services.languages.adapters.secondary.memory import (
    InMemoryLanguagesStore,
)
from naas_abi.apps.nexus.apps.api.app.services.languages.adapters.secondary.postgres import (
    PostgresLanguagesStore,
)
from naas_abi.apps.nexus.apps.api.app.services.languages.port import AddedLanguage
from naas_abi.apps.nexus.apps.api.app.services.languages.service import LanguagesService

THEME = "settings.platform.nav.items.theme"
GERMAN = {"code": "it", "name": "Italiano"}


def change(text: str | None, language: str = "fr", key: str = THEME) -> dict:
    return {"changes": [{"language": language, "key": key, "text": text}]}


@pytest.fixture
def store() -> InMemoryLanguagesStore:
    return InMemoryLanguagesStore()


@pytest.fixture
def world(team, store):
    team.platform_admin("root")
    return team


def client(store: InMemoryLanguagesStore, user: str | None = None) -> TestClient:
    app = FastAPI()
    app.include_router(router, prefix="/api/languages")
    if user is not None:
        app.dependency_overrides[get_current_user_required] = lambda: User.model_construct(
            id=user, email=f"{user}@example.com", name=user
        )
    app.dependency_overrides[get_languages_service] = lambda: LanguagesService(store)
    return TestClient(app)


def test_anyone_reads_the_languages(store) -> None:
    languages = client(store).get("/api/languages").json()["languages"]
    assert [language["code"] for language in languages] == list(SUPPORTED_LANGUAGES)
    assert languages[1] == {"code": "fr", "name": "Français", "revision": None}
    assert client(store).get("/api/languages/fr/texts").json() == {"texts": {}}
    assert client(store).get("/api/languages/xx/texts").json() == {"texts": {}}


def test_the_platform_admin_adds_a_language_and_translates_it(world, store) -> None:
    root = client(store, "root")
    added = root.post("/api/languages", json=GERMAN)
    assert added.status_code == 201, added.text
    assert added.json() == {**GERMAN, "revision": None}

    saved = root.put("/api/languages/texts", json=change("Design", "it"))
    assert saved.status_code == 204, saved.text
    german = client(store).get("/api/languages").json()["languages"][-1]
    assert german["code"] == "it" and german["revision"]
    assert client(store).get("/api/languages/it/texts").json() == {"texts": {THEME: "Design"}}
    assert root.post("/api/languages", json=GERMAN).status_code == 409
    assert root.post("/api/languages", json={"code": "xx", "name": "X"}).status_code == 422


def test_the_platform_admin_renames_and_removes_an_added_language(world, store) -> None:
    root = client(store, "root")
    root.post("/api/languages", json=GERMAN)
    assert root.patch("/api/languages/it", json={"name": "Toscano"}).status_code == 204
    assert root.get("/api/languages").json()["languages"][-1]["name"] == "Toscano"
    assert root.patch("/api/languages/it", json={"name": " "}).status_code == 422
    assert root.delete("/api/languages/it").status_code == 204
    assert len(root.get("/api/languages").json()["languages"]) == len(SUPPORTED_LANGUAGES)
    for code in ("it", "fr"):
        assert root.delete(f"/api/languages/{code}").status_code == 404
        assert root.patch(f"/api/languages/{code}", json={"name": "X"}).status_code == 404


def test_null_brings_the_catalogs_text_back(world, store) -> None:
    root = client(store, "root")
    root.put("/api/languages/texts", json=change("Style"))
    root.put("/api/languages/texts", json=change(None))
    assert client(store).get("/api/languages/fr/texts").json() == {"texts": {}}


def test_a_text_that_breaks_its_message_is_refused_with_the_reason(world, store) -> None:
    refused = client(store, "root").put("/api/languages/texts", json=change("Thème {x}"))
    assert refused.status_code == 422
    assert refused.json()["detail"] == f"{THEME} (fr) has a variable the English does not: {{x}}"
    assert store.saves == 0


@pytest.mark.parametrize("user", ["owner", "admin", "member", "viewer", "stranger"])
def test_refused_to_anyone_but_a_platform_admin(world, store, user) -> None:
    http = client(store, user)
    assert http.post("/api/languages", json=GERMAN).status_code == 403
    assert http.put("/api/languages/texts", json=change("Style")).status_code == 403
    assert http.patch("/api/languages/it", json={"name": "X"}).status_code == 403
    assert http.delete("/api/languages/it").status_code == 403
    assert store.saves == 0
    assert len(http.get("/api/languages").json()["languages"]) == len(SUPPORTED_LANGUAGES)


def test_each_change_is_recorded_as_a_configuration_change(world, store, admin_changes) -> None:
    root = client(store, "root")
    root.post("/api/languages", json=GERMAN)
    root.put("/api/languages/texts", json=change("Design", "it"))
    assert [(r.action.operation, r.action.detail, r.phase) for r in admin_changes.records] == [
        ("add_platform_language", "it (Italiano)", "requested"),
        ("add_platform_language", "it (Italiano)", "succeeded"),
        ("save_platform_texts", "it: 1 texts", "requested"),
        ("save_platform_texts", "it: 1 texts", "succeeded"),
    ]


def test_without_a_record_nothing_changes(world, store, admin_changes) -> None:
    admin_changes.fail = "no event log"
    assert client(store, "root").put("/api/languages/texts", json=change("x")).status_code == 503
    assert store.saves == 0


@pytest.mark.asyncio
async def test_a_workspace_and_an_organization_choose_an_added_language(api, nexus_db) -> None:  # noqa: F811
    choices = (
        ("/api/workspaces/ws-1", "language"),
        ("/api/organizations/org-1", "default_language"),
    )
    async with api("owner") as http:
        for path, field in choices:
            refused = await http.patch(path, json={field: "it"})
            assert refused.status_code == 422, refused.text
            assert language_error(SUPPORTED_LANGUAGES) in refused.text

        async with nexus_db() as db:
            await PostgresLanguagesStore(db).add(AddedLanguage("it", "Italiano"), user_id="root")
        for path, field in choices:
            saved = await http.patch(path, json={field: "it"})
            assert saved.status_code == 200, saved.text
            assert saved.json()[field] == "it"
        assert (await http.get("/api/workspaces/ws-1/language")).json() == {"language": "it"}

        # Removed: whoever chose it follows the next level, here English.
        async with nexus_db() as db:
            await PostgresLanguagesStore(db).remove("it")
        assert (await http.get("/api/workspaces/ws-1/language")).json() == {"language": "en"}

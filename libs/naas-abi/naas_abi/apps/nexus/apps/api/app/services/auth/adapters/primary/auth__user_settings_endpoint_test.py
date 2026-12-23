from __future__ import annotations

import asyncio
from datetime import datetime
from unittest.mock import AsyncMock

from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary import (
    auth__primary_adapter__FastAPI as auth_api,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (
    get_auth_service,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__schemas import (
    User,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.avatar_store_test import MemoryStorage
from naas_abi.apps.nexus.apps.api.app.services.auth.port import AuthUserRecord
from naas_abi.apps.nexus.apps.api.app.services.languages.adapters.secondary.memory import (
    InMemoryLanguagesStore,
)
from naas_abi.apps.nexus.apps.api.app.services.languages.port import AddedLanguage
from naas_abi.apps.nexus.apps.api.app.services.languages.service import LanguagesService

NOW = datetime(2026, 1, 1)


def _client(
    storage, languages: InMemoryLanguagesStore | None = None
) -> tuple[TestClient, AsyncMock]:
    record = AuthUserRecord(
        id="user-1",
        email="alice@example.com",
        name="Alice",
        created_at=NOW,
        organization="Forvis Mazars",
        job_title="Partner",
    )
    auth_service = AsyncMock()
    auth_service.update_profile.return_value = record
    auth_service.with_account_fallbacks = AsyncMock(side_effect=lambda user: user)
    app = FastAPI()
    app.include_router(auth_api.router, prefix="/api/auth")
    app.dependency_overrides[get_current_user_required] = lambda: User(
        id="user-1", email="alice@example.com", name="Alice", created_at=NOW
    )
    app.dependency_overrides[get_auth_service] = lambda: auth_service
    app.dependency_overrides[auth_api._get_object_storage] = lambda: storage
    app.dependency_overrides[auth_api.get_db] = lambda: None
    store = languages or InMemoryLanguagesStore()
    app.dependency_overrides[auth_api.get_languages_service] = lambda: LanguagesService(store)
    return TestClient(app), auth_service


def test_saving_the_profile_syncs_the_drive_profile(monkeypatch) -> None:
    calls: list[str] = []

    async def fake_sync(db, storage, user_id, now) -> None:
        calls.append(user_id)

    monkeypatch.setattr(auth_api.user_drive_profile, "sync_user_drive_profile_safely", fake_sync)
    client, auth_service = _client(MemoryStorage())

    resp = client.patch(
        "/api/auth/me", json={"organization": "Forvis Mazars", "job_title": "Partner"}
    )

    assert resp.status_code == 200
    assert resp.json()["organization"] == "Forvis Mazars"
    assert resp.json()["job_title"] == "Partner"
    kwargs = auth_service.update_profile.await_args.kwargs
    assert (kwargs["organization"], kwargs["job_title"]) == ("Forvis Mazars", "Partner")
    assert calls == ["user-1"]


def test_a_drive_failure_does_not_fail_the_save() -> None:
    # No database session in this test: the drive sync fails and is only logged.
    client, _ = _client(MemoryStorage())

    assert client.patch("/api/auth/me", json={"name": "Alice"}).status_code == 200


def test_the_linkedin_url_and_github_handle_are_saved_normalized() -> None:
    client, auth_service = _client(MemoryStorage())

    resp = client.patch(
        "/api/auth/me",
        json={
            "linkedin_url": "fr.linkedin.com/in/AliceDupont/",
            "github_handle": "@alice-dupont",
        },
    )

    assert resp.status_code == 200
    kwargs = auth_service.update_profile.await_args.kwargs
    assert kwargs["linkedin_url"] == "https://www.linkedin.com/in/alicedupont"
    assert kwargs["github_handle"] == "alice-dupont"


def test_an_empty_link_clears_it_and_an_absent_one_is_left_alone() -> None:
    client, auth_service = _client(MemoryStorage())

    client.patch("/api/auth/me", json={"linkedin_url": ""})

    kwargs = auth_service.update_profile.await_args.kwargs
    assert kwargs["linkedin_url"] == ""
    assert kwargs["github_handle"] is None


def test_a_url_that_is_not_a_linkedin_profile_is_refused() -> None:
    client, auth_service = _client(MemoryStorage())

    resp = client.patch(
        "/api/auth/me", json={"linkedin_url": "https://www.linkedin.com/company/acme"}
    )

    assert resp.status_code == 422
    auth_service.update_profile.assert_not_awaited()


def test_the_language_is_saved_and_an_empty_one_clears_the_choice() -> None:
    client, auth_service = _client(MemoryStorage())

    assert client.patch("/api/auth/me", json={"language": "fr"}).status_code == 200
    assert auth_service.update_profile.await_args.kwargs["language"] == "fr"

    assert client.patch("/api/auth/me", json={"language": ""}).status_code == 200
    assert auth_service.update_profile.await_args.kwargs["language"] == ""

    client.patch("/api/auth/me", json={"name": "Alice"})
    assert auth_service.update_profile.await_args.kwargs["language"] is None


def test_a_language_the_web_app_does_not_have_is_refused() -> None:
    client, auth_service = _client(MemoryStorage())

    for code in ("es", "FR", "fr-FR", "english"):
        resp = client.patch("/api/auth/me", json={"language": code})
        assert resp.status_code == 422, code
    auth_service.update_profile.assert_not_awaited()


def test_a_language_an_administrator_added_is_saved() -> None:
    languages = InMemoryLanguagesStore()
    asyncio.run(languages.add(AddedLanguage("es", "Español"), user_id=None))
    client, auth_service = _client(MemoryStorage(), languages)

    assert client.patch("/api/auth/me", json={"language": "es"}).status_code == 200
    assert auth_service.update_profile.await_args.kwargs["language"] == "es"


def test_the_profile_answers_the_language() -> None:
    client, auth_service = _client(MemoryStorage())
    auth_service.update_profile.return_value = AuthUserRecord(
        id="user-1", email="alice@example.com", name="Alice", created_at=NOW, language="fr"
    )

    assert client.patch("/api/auth/me", json={"language": "fr"}).json()["language"] == "fr"

"""Every Slides route that writes ``deck.json`` checks the deck first (#2205, #2206):
schema, structure and render, on its theme, only the slides that changed since the
version the write starts from measured again. A failing save is refused with the
report (422) and nothing is committed; without Chromium it is refused with a 503,
unless ``slides_render_check`` is ``optional`` (development)."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from naas_abi.apps.nexus.apps.api.app.services.git_projects.port import ProjectAuthor
from naas_abi.apps.nexus.apps.api.app.services.slides import deck_check
from naas_abi.apps.nexus.apps.api.app.services.slides.adapters.primary import (
    slides__primary_adapter__FastAPI as slides_api,
)
from naas_abi.apps.nexus.apps.api.app.services.slides.factory import slides_decks
from naas_abi.apps.nexus.slides.port import SealedBrowserPort
from naas_abi.apps.nexus.slides.render_check import DEFAULT_CACHE
from naas_abi.apps.nexus.slides.testing import CleanBrowser, MissingBrowser
from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
    InMemoryAdapter,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)

pytestmark = pytest.mark.usefixtures("engine_iam")


@pytest.fixture(autouse=True)
def _workspace(team):
    team.grant("user-1", "owner", team.workspace("org-1", "ws-check"))
    return team


class Overflowing(CleanBrowser):
    """Every slide's title overflows its box by 18 px."""

    def evaluate(self, html: str, script: str, arg: Any = None) -> Any:
        return [
            {**s, "boxes": [{"slot": "title", "vertical": 18, "horizontal": 0}]}
            for s in super().evaluate(html, script, arg)
        ]


def _client(browser: SealedBrowserPort | None = None) -> tuple[TestClient, SourceControlService]:
    app = FastAPI()
    source_control = SourceControlService(InMemoryAdapter())
    app.state.source_control = source_control
    if browser is not None:
        app.state.slides_browser = browser
    app.include_router(slides_api.router, prefix="/slides")
    app.dependency_overrides[get_current_user_required] = lambda: User.model_construct(
        id="user-1", email="admin@example.com", name="Test Admin"
    )

    async def _no_db():
        yield None

    app.dependency_overrides[get_db] = _no_db
    return TestClient(app), source_control


def _deck(client: TestClient, source_control: SourceControlService, title: str = "") -> None:
    """A deck ``q3``, made on a clean render; with ``title``, its cover holds it
    (written under the checks, as a deck saved before them could be)."""
    browser = getattr(client.app.state, "slides_browser", None)
    client.app.state.slides_browser = CleanBrowser()
    created = client.post(
        "/slides/projects",
        json={"workspace_id": "ws-check", "title": "Quarterly review", "slug": "q3"},
    )
    client.app.state.slides_browser = browser
    DEFAULT_CACHE.clear()
    assert created.status_code == 200, created.text
    if title:
        decks = slides_decks(source_control, "ws-check", created.json()["repo_id"])
        deck = decks.get("q3")
        document = decks.read_document(deck)
        document["slides"][0]["slots"]["title"] = title
        decks.write_document(
            deck,
            document,
            message="feat(slides): edit the cover",
            author=ProjectAuthor(user_id="user-1", name="Test", email="test@example.com"),
        )


def _apply(client: TestClient) -> Any:
    return client.post(
        "/slides/projects/q3/apply-template",
        json={"workspace_id": "ws-check", "template_id": "default"},
    )


def _retitle(client: TestClient, title: str) -> Any:
    read = client.get("/slides/projects/q3/document", params={"workspace_id": "ws-check"})
    document = read.json()["document"]
    document["slides"][0]["slots"]["title"] = title
    return client.put(
        "/slides/projects/q3/document",
        json={"workspace_id": "ws-check", "document": document, "base": read.json()["commit_sha"]},
    )


def _commits(client: TestClient) -> int:
    history = client.get("/slides/projects/q3/history", params={"workspace_id": "ws-check"})
    return len(history.json())


def test_a_new_deck_is_checked_before_its_one_commit() -> None:
    """The cover holds the deck's title: a title the cover cannot hold is refused with
    the report, and no deck is made."""
    browser = CleanBrowser()
    client, _ = _client(browser)
    long = client.post(
        "/slides/projects",
        json={
            "workspace_id": "ws-check",
            "title": "A title far too long for the cover of a deck, as a sentence",
            "slug": "long",
        },
    )
    assert long.status_code == 422, long.text
    assert [
        (v["rule"], v["slide"], v["slot"], v["limit"])
        for v in long.json()["detail"]["report"]["violations"]
    ] == [("capacity", "s1", "title", 41)]
    assert client.get("/slides/projects", params={"workspace_id": "ws-check"}).json() == []
    made = client.post(
        "/slides/projects", json={"workspace_id": "ws-check", "title": "Q3", "slug": "q3"}
    )
    assert made.status_code == 200, made.text
    assert len(browser.documents) == 1 and 'data-layout="cover"' in browser.documents[0]
    assert _commits(client) == 1


def test_a_save_measures_only_the_slides_that_changed() -> None:
    browser = CleanBrowser()
    client, source_control = _client(browser)
    _deck(client, source_control)
    # Same theme: nothing renders differently since the version saved.
    assert _apply(client).status_code == 200
    assert browser.documents == []
    assert _retitle(client, "Q3 in review").status_code == 200
    (document,) = browser.documents
    assert 'data-slides-theme="default"' in document and "Q3 in review" in document


def test_a_title_over_capacity_is_refused_with_the_report() -> None:
    client, source_control = _client(CleanBrowser())
    _deck(client, source_control, title="A title far too long for the cover of a deck")
    before = _commits(client)
    response = _apply(client)
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["message"] == "The deck was not saved: 1 problem(s) to fix."
    assert [
        (v["level"], v["rule"], v["slide"], v["slot"], v["limit"])
        for v in detail["report"]["violations"]
    ] == [("schema", "capacity", "s1", "title", 41)]
    assert _commits(client) == before


def test_a_render_that_fails_is_refused_with_the_report() -> None:
    client, source_control = _client(Overflowing())
    _deck(client, source_control)
    before = _commits(client)
    response = _retitle(client, "Q3 in review")
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["report"]["violations"] == [
        {
            "level": "render",
            "rule": "overflow",
            "message": "slide s1, slot title: text overflows its box by 18 px; shorten it"
            " or pick a roomier layout",
            "slide": "s1",
            "slot": "title",
            "item": None,
            "limit": 0,
            "actual": 18,
        }
    ]
    assert _commits(client) == before


def test_without_chromium_a_save_is_refused(monkeypatch) -> None:
    monkeypatch.setattr(deck_check.settings, "slides_render_check", "required")
    client, source_control = _client(MissingBrowser())
    _deck(client, source_control)
    before = _commits(client)
    response = _retitle(client, "Q3 in review")
    assert response.status_code == 503, response.text
    assert "headless Chromium" in response.json()["detail"]
    assert "SLIDES_RENDER_CHECK=optional" in response.json()["detail"]
    assert _commits(client) == before
    created = client.post(
        "/slides/projects", json={"workspace_id": "ws-check", "title": "Q4", "slug": "q4"}
    )
    assert created.status_code == 503, created.text


def test_optional_saves_after_the_schema_and_structure_checks(monkeypatch, caplog) -> None:
    monkeypatch.setattr(deck_check.settings, "slides_render_check", "optional")
    client, source_control = _client(MissingBrowser())
    _deck(client, source_control)
    assert _retitle(client, "Q3 in review").status_code == 200
    assert "render check skipped" in caplog.text


def test_measured_capacities_are_kept_in_the_platform_object_storage(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    """Every replica reads what one measured (#2201)."""
    from naas_abi.apps.nexus.slides.adapters.secondary.object_storage_capacity_store import (  # noqa: E501
        ObjectStorageCapacityStore,
    )
    from naas_abi_core.services.object_storage.adapters.secondary.ObjectStorageSecondaryAdapterFS import (  # noqa: E501
        ObjectStorageSecondaryAdapterFS,
    )
    from naas_abi_core.services.object_storage.ObjectStorageService import (
        ObjectStorageService,
    )

    storage = ObjectStorageService(ObjectStorageSecondaryAdapterFS(str(tmp_path)))
    monkeypatch.setattr(deck_check, "_STORE", None)
    monkeypatch.setattr(deck_check, "_engine_object_storage", lambda: storage)
    store = deck_check.capacity_store()
    assert isinstance(store, ObjectStorageCapacityStore)
    assert store.storage is storage
    assert deck_check.capacity_store() is store


def test_without_an_engine_measured_capacities_are_kept_on_disk(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from naas_abi.apps.nexus.slides.theme_capacities import DirectoryCapacityStore

    monkeypatch.setattr(deck_check, "_STORE", None)
    monkeypatch.setattr(deck_check, "_engine_object_storage", lambda: None)
    assert isinstance(deck_check.capacity_store(), DirectoryCapacityStore)

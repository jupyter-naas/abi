"""A Slides route that rewrites ``deck.json`` (apply-template) checks the deck first
(#2205): schema, structure and render, on its new theme. A failing save is refused
with the report (422) and nothing is committed; without Chromium it is refused with a
503, unless ``slides_render_check`` is ``optional`` (development)."""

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
    """A deck ``q3``; with ``title``, its cover holds it (written as the agent would)."""
    created = client.post(
        "/slides/projects",
        json={"workspace_id": "ws-check", "title": "Quarterly review", "slug": "q3"},
    )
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


def _commits(client: TestClient) -> int:
    history = client.get("/slides/projects/q3/history", params={"workspace_id": "ws-check"})
    return len(history.json())


def test_apply_template_checks_the_deck_on_its_theme() -> None:
    browser = CleanBrowser()
    client, source_control = _client(browser)
    _deck(client, source_control)
    assert _apply(client).status_code == 200
    (document,) = browser.documents
    assert 'data-slides-theme="default"' in document and "Quarterly review" in document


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
    response = _apply(client)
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
    response = _apply(client)
    assert response.status_code == 503, response.text
    assert "headless Chromium" in response.json()["detail"]
    assert "SLIDES_RENDER_CHECK=optional" in response.json()["detail"]
    assert _commits(client) == before


def test_optional_saves_after_the_schema_and_structure_checks(monkeypatch, caplog) -> None:
    monkeypatch.setattr(deck_check.settings, "slides_render_check", "optional")
    client, source_control = _client(MissingBrowser())
    _deck(client, source_control)
    assert _apply(client).status_code == 200
    assert "render check skipped" in caplog.text

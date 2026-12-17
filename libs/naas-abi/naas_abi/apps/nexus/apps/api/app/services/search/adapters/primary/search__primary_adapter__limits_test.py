"""Web search and its suggestions call fixed external hosts: limited per user
(#904, Bn11)."""

from __future__ import annotations

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import User
from naas_abi.apps.nexus.apps.api.app.core import config
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.search.adapters.primary import (
    search__primary_adapter__FastAPI as search_api,
)
from naas_abi.apps.nexus.apps.api.app.services.search.adapters.primary.search__primary_adapter__dependencies import (  # noqa: E501
    get_search_service,
)
from naas_abi.apps.nexus.apps.api.app.services.search.search__schema import WebSearchResponseData
from naas_abi.apps.nexus.usage_limits_config import RequestRate, UsageLimitsConfig


class FakeSearch:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def web_search(self, request) -> WebSearchResponseData:
        self.calls.append(f"web:{request.query}")
        return WebSearchResponseData(query=request.query, engine=request.engine, results=[])

    async def get_suggestions(self, query: str, limit: int) -> list[str]:
        self.calls.append(f"suggest:{query}")
        return []


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch):
    search = FakeSearch()
    monkeypatch.setattr(
        config.settings,
        "usage_limits",
        UsageLimitsConfig(
            web_search_per_user=RequestRate(requests=2, window_seconds=60),
            search_suggestions_per_user=RequestRate(requests=2, window_seconds=60),
        ),
    )

    async def allowed(*_args, **_kwargs) -> None:
        return None  # the engine is offered: decided in search__primary_adapter__iam_test

    monkeypatch.setattr(search_api.authz, "require", allowed)
    app = FastAPI()
    app.include_router(search_api.router, prefix="/api/search")
    app.dependency_overrides[get_search_service] = lambda: search

    def current_user(request: Request) -> User:
        return User.model_construct(id=request.headers["x-user"], email="u@example.com")

    app.dependency_overrides[get_current_user_required] = current_user
    return TestClient(app), search


def _web(http: TestClient, user: str):
    return http.post(
        "/api/search/web",
        json={"query": "nexus", "engine": "wikipedia", "workspace_id": "ws-1"},
        headers={"x-user": user},
    )


def test_web_search_is_refused_past_the_rate_of_a_user(world) -> None:
    http, search = world
    assert [_web(http, "alice").status_code for _ in range(3)] == [200, 200, 429]
    assert _web(http, "bob").status_code == 200
    assert search.calls.count("web:nexus") == 3


def test_suggestions_are_refused_past_the_rate_of_a_user(world) -> None:
    http, search = world

    codes = [
        http.get(
            "/api/search/suggestions?query=nex&workspace_id=ws-1", headers={"x-user": "alice"}
        ).status_code
        for _ in range(3)
    ]

    assert codes == [200, 200, 429]
    assert search.calls == ["suggest:nex", "suggest:nex"]

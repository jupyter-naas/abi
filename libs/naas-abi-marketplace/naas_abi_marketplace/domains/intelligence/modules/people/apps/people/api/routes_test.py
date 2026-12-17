"""Who may read People Search: in Nexus, the signed-in user; without Nexus, no
one. There is no shared deployment key."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.api import (
    routes,
)

OLD_KEY = "deployment-key"
PEOPLE_ROUTES = (
    "/api/people/search?q=ada",
    "/api/people/suggest?q=ada",
    "/api/people/people/ada",
    "/api/people/people/ada/connections",
)


def _client(monkeypatch: pytest.MonkeyPatch, current_user) -> TestClient:
    monkeypatch.setattr(routes, "_nexus_current_user", lambda: current_user)
    app = FastAPI()
    app.include_router(routes.build_router(), prefix="/api/people")
    return TestClient(app)


def test_people_without_nexus_answers_no_one(monkeypatch: pytest.MonkeyPatch) -> None:
    """The old deployment key opens nothing, even where it is still set."""
    monkeypatch.setenv("ABI_API" + "_KEY", OLD_KEY)
    client = _client(monkeypatch, None)

    for url in PEOPLE_ROUTES:
        for headers in ({}, {"Authorization": f"Bearer {OLD_KEY}"}):
            response = client.get(url, headers=headers)
            assert response.status_code == 401, (url, headers, response.text)
            assert response.headers["www-authenticate"] == "Bearer"


def test_people_in_nexus_asks_nexus_for_the_user(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In Nexus the dependency is Nexus's own check of the signed-in user: the
    old key is no user, and a request without one stops there."""
    seen: list[str] = []

    def current_user(authorization: str = Header("")) -> SimpleNamespace:
        seen.append(authorization)
        raise HTTPException(status_code=401, detail="Not authenticated")

    client = _client(monkeypatch, current_user)

    response = client.get(
        "/api/people/search?q=ada", headers={"Authorization": f"Bearer {OLD_KEY}"}
    )

    assert response.status_code == 401
    assert seen == [f"Bearer {OLD_KEY}"]

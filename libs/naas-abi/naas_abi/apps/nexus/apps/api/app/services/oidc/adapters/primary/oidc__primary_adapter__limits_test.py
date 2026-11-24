"""The public sign-in routes are limited per client address (#904, An6):
``GET /login`` (a database row and an engine call) and ``POST /route``."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.core import config
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from naas_abi.apps.nexus.apps.api.app.services.oidc import runtime
from naas_abi.apps.nexus.apps.api.app.services.oidc.adapters.primary import (
    oidc__primary_adapter__FastAPI as oidc_api,
)
from naas_abi.apps.nexus.usage_limits_config import RequestRate, UsageLimitsConfig


class FakeSignIn:
    def __init__(self, calls: list[str]) -> None:
        self.calls = calls

    async def route(self, email: str) -> str:
        self.calls.append(f"route:{email}")
        return "idp"

    async def begin(self, **kwargs) -> SimpleNamespace:
        self.calls.append("begin")
        return SimpleNamespace(authorization_url="https://idp.test/authorize", binding="b")


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch):
    calls: list[str] = []
    fake = SimpleNamespace(service=lambda db: FakeSignIn(calls))
    previous = runtime.configure(fake)  # type: ignore[arg-type]
    monkeypatch.setattr(
        config.settings,
        "usage_limits",
        UsageLimitsConfig(sign_in_per_ip=RequestRate(requests=2, window_seconds=300)),
    )
    app = FastAPI()
    app.include_router(oidc_api.router, prefix="/api/auth/oidc")

    async def no_db():
        yield None

    app.dependency_overrides[get_db] = no_db
    try:
        yield TestClient(app), calls
    finally:
        runtime.configure(previous)


def test_route_is_refused_past_the_limit_of_a_client_address(client) -> None:
    http, calls = client
    for _ in range(2):
        assert http.post("/api/auth/oidc/route", json={"email": "a@b.co"}).status_code == 200

    refused = http.post("/api/auth/oidc/route", json={"email": "a@b.co"})

    assert refused.status_code == 429
    assert refused.headers["Retry-After"]
    assert calls == ["route:a@b.co", "route:a@b.co"]


def test_login_past_the_limit_goes_back_to_the_login_page_without_starting(client) -> None:
    http, calls = client
    for _ in range(2):
        started = http.get("/api/auth/oidc/login", follow_redirects=False)
        assert started.headers["location"] == "https://idp.test/authorize"

    refused = http.get("/api/auth/oidc/login", follow_redirects=False)

    assert refused.status_code == 302
    assert "sso_error=too_many_attempts" in refused.headers["location"]
    assert calls == ["begin", "begin"]


def test_route_and_login_share_the_limit(client) -> None:
    http, calls = client
    http.post("/api/auth/oidc/route", json={"email": "a@b.co"})
    http.get("/api/auth/oidc/login", follow_redirects=False)

    assert http.post("/api/auth/oidc/route", json={"email": "a@b.co"}).status_code == 429

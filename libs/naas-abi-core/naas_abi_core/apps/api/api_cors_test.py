"""A2: the origins the engine's CORS trusts in production.

A credentialed ``http://`` origin lets a network attacker who injects script
into that page (no TLS, no HSTS) read the API's answers as the user. In
production (``ENVIRONMENT=production``, which the deploy templates set) only
``https://`` origins are trusted, whatever the config lists.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient

CONFIGURED = [
    "http://nexus.example.com",
    "https://nexus.example.com",
    "http://api.example.com",
    "https://api.example.com",
    "http://localhost:9879",
]


@pytest.mark.parametrize("environment", ["production", "Production"])
def test_production_trusts_https_origins_only(environment):
    from naas_abi_core.apps.api.api import trusted_cors_origins

    assert trusted_cors_origins(CONFIGURED, environment) == [
        "https://nexus.example.com",
        "https://api.example.com",
    ]


@pytest.mark.parametrize("environment", [None, "", "development"])
def test_development_keeps_the_configured_origins(environment):
    from naas_abi_core.apps.api.api import trusted_cors_origins

    assert trusted_cors_origins(CONFIGURED, environment) == CONFIGURED


def test_an_http_origin_gets_no_cors_answer_in_production():
    from naas_abi_core.apps.api.api import trusted_cors_origins

    app = FastAPI()

    @app.get("/ping")
    def ping() -> dict[str, bool]:
        return {"ok": True}

    app.add_middleware(
        CORSMiddleware,
        allow_origins=trusted_cors_origins(CONFIGURED, "production"),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    client = TestClient(app)
    for origin in ("http://nexus.example.com", "http://localhost:9879"):
        answer = client.get("/ping", headers={"Origin": origin})
        assert "access-control-allow-origin" not in answer.headers, origin
    answer = client.get("/ping", headers={"Origin": "https://nexus.example.com"})
    assert answer.headers["access-control-allow-origin"] == "https://nexus.example.com"

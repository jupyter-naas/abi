"""A2: a deployed Nexus (an https frontend, or ENVIRONMENT=production) sends
HSTS and trusts https origins only; the any-localhost origin rule is for
`abi dev` (development, plain-HTTP frontend) only.

A network attacker who injects script into a plain-HTTP page of an allowed,
credentialed origin reads ``/api/auth/oidc/session`` as the user. Without HSTS,
the web host itself can be such a page.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient
from naas_abi import ABIModule, NexusConfig
from naas_abi.apps.nexus.apps.api.app.core.transport_security import (
    allows_any_localhost_origin,
    is_loopback_host,
    sends_hsts,
    trusted_cors_origins,
)

FRONTEND = "https://nexus.example.com"
CONFIGURED = [
    "http://nexus.example.com",
    "https://nexus.example.com",
    "http://api.example.com",
    "https://api.example.com",
]


@pytest.mark.parametrize(
    "host",
    ["localhost", "LOCALHOST", "nexus.localhost", "127.0.0.1", "127.8.0.1", "::1", "[::1]"],
)
def test_loopback_hosts(host):
    assert is_loopback_host(host)


@pytest.mark.parametrize("host", ["nexus.example.com", "10.0.0.5", "localhost.example.com", ""])
def test_other_hosts(host):
    assert not is_loopback_host(host)


@pytest.mark.parametrize(
    ("environment", "frontend_url", "expected"),
    [
        ("development", "https://nexus.example.com", True),
        ("production", "https://nexus.example.com", True),
        ("production", "http://nexus.example.com", True),
        ("development", "http://localhost:3042", False),
        # A local stack's own TLS host (Caddy's internal certificate): HSTS
        # would pin a certificate the browser does not trust.
        ("production", "https://nexus.localhost", False),
        ("development", "https://127.0.0.1:8443", False),
    ],
)
def test_hsts_whenever_the_frontend_is_served_over_https(environment, frontend_url, expected):
    assert sends_hsts(environment, frontend_url) is expected


@pytest.mark.parametrize(
    ("environment", "frontend_url", "expected"),
    [
        ("development", "http://localhost:3042", True),  # abi dev
        ("development", "http://127.0.0.1:13042", True),
        ("development", "https://nexus.example.com", False),
        ("production", "http://localhost:3042", False),
        ("production", "https://nexus.localhost", False),
        ("staging", "http://localhost:3042", False),
    ],
)
def test_any_localhost_origin_for_development_only(environment, frontend_url, expected):
    assert allows_any_localhost_origin(environment, frontend_url) is expected


def test_a_deployed_nexus_trusts_https_origins_only():
    assert trusted_cors_origins(CONFIGURED, "development", FRONTEND) == [
        "https://nexus.example.com",
        "https://api.example.com",
    ]
    assert trusted_cors_origins(CONFIGURED, "production", "https://nexus.localhost") == [
        "https://nexus.example.com",
        "https://api.example.com",
    ]
    dev = ["http://localhost:3042", "http://127.0.0.1:3042"]
    assert trusted_cors_origins(dev, "development", "http://localhost:3042") == dev


@pytest.fixture
def main_module(monkeypatch):
    config = SimpleNamespace(configuration=SimpleNamespace(nexus_config=NexusConfig()))
    with patch.object(ABIModule, "get_instance", return_value=config):
        from naas_abi.apps.nexus.apps.api.app import main
    monkeypatch.setattr(main.settings, "enable_security_headers", True)
    return main


def _app(main, monkeypatch, *, environment: str, frontend_url: str, origins: list[str]):
    monkeypatch.setattr(main.settings, "environment", environment)
    monkeypatch.setattr(main.settings, "frontend_url", frontend_url)
    app = FastAPI()
    app.state.abi_cors_origins = origins

    @app.get("/api/auth/oidc/session")
    def session() -> dict[str, str]:
        return {"user": "u-1"}

    main._configure_middleware(app)
    return TestClient(app)


@pytest.mark.parametrize("environment", ["development", "production"])
def test_an_https_frontend_gets_hsts_and_no_plain_http_origin(
    main_module, monkeypatch, environment
):
    client = _app(
        main_module, monkeypatch, environment=environment, frontend_url=FRONTEND, origins=CONFIGURED
    )

    answer = client.get("/api/auth/oidc/session", headers={"Origin": FRONTEND})
    assert answer.headers["strict-transport-security"].startswith("max-age=")
    assert answer.headers["access-control-allow-origin"] == FRONTEND
    for origin in ("http://localhost:1234", "http://127.0.0.1:3042", "http://nexus.example.com"):
        answer = client.get("/api/auth/oidc/session", headers={"Origin": origin})
        assert "access-control-allow-origin" not in answer.headers, origin
        preflight = client.options(
            "/api/auth/oidc/session",
            headers={"Origin": origin, "Access-Control-Request-Method": "GET"},
        )
        assert "access-control-allow-origin" not in preflight.headers, origin


def test_abi_dev_keeps_any_localhost_origin(main_module, monkeypatch):
    """`abi dev up`: development, a plain-HTTP frontend on a port it picks."""
    client = _app(
        main_module,
        monkeypatch,
        environment="development",
        frontend_url="http://localhost:13042",
        origins=["http://localhost:13042"],
    )

    answer = client.get("/api/auth/oidc/session", headers={"Origin": "http://localhost:13043"})
    assert answer.headers["access-control-allow-origin"] == "http://localhost:13043"
    assert "strict-transport-security" not in answer.headers


LANDING_POLICY = "default-src 'none'; style-src 'sha256-abc='; img-src 'self'"


def _pages_app(main, monkeypatch, *, environment: str) -> TestClient:
    monkeypatch.setattr(main.settings, "environment", environment)
    monkeypatch.setattr(main.settings, "frontend_url", FRONTEND)
    monkeypatch.setattr(main.settings, "content_security_policy", None)
    app = FastAPI()

    @app.get("/")
    def landing() -> HTMLResponse:
        return HTMLResponse(
            "<style>h1{}</style><h1>ABI</h1>",
            headers={"Content-Security-Policy": LANDING_POLICY},
        )

    @app.get("/docs")
    def docs() -> HTMLResponse:
        return HTMLResponse("<script src='https://cdn.example/ui.js'></script>")

    @app.get("/api/data")
    def data() -> dict[str, str]:
        return {}

    app.add_middleware(main.SecurityHeadersMiddleware)
    return TestClient(app)


@pytest.mark.parametrize("environment", ["production", " Production "])
def test_the_engine_pages_keep_their_own_policy_in_production(
    main_module, monkeypatch, environment
):
    """Review of #914: the strict default CSP (no inline style) would leave the
    engine's landing page unstyled. It keeps the policy it sends; the docs pages
    (on only by ``api.docs_enabled`` in production) get no default policy."""
    client = _pages_app(main_module, monkeypatch, environment=environment)

    assert client.get("/").headers["content-security-policy"] == LANDING_POLICY
    assert "content-security-policy" not in client.get("/docs").headers
    # Every other answer still gets the default policy, whatever the case of
    # ENVIRONMENT: the same rule as HSTS.
    data = client.get("/api/data")
    assert "default-src 'self'" in data.headers["content-security-policy"]
    assert "strict-transport-security" in data.headers


@pytest.mark.parametrize(
    ("value", "production", "development"),
    [
        ("production", True, False),
        (" Production ", True, False),
        ("development", False, True),
        ("DEVELOPMENT", False, True),
        ("staging", False, False),
        (None, False, False),
    ],
)
def test_one_reading_of_environment(value, production, development):
    from naas_abi.apps.nexus.apps.api.app.core.transport_security import (
        is_development,
        is_production,
    )

    assert is_production(value) is production
    assert is_development(value) is development

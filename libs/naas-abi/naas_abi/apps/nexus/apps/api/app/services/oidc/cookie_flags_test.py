"""The sign-in cookies: Secure and ``__Host-`` prefixed, but for a deployment on plain
http locally; and how the session cookie is read (#904 A3)."""

import pytest
from naas_abi.apps.nexus.apps.api.app.core.config import settings
from naas_abi.apps.nexus.apps.api.app.services.oidc import runtime
from naas_abi.apps.nexus.apps.api.app.services.oidc.adapters.primary import (
    oidc__primary_adapter__FastAPI as oidc_api,
)
from starlette.datastructures import Headers


@pytest.mark.parametrize(
    ("frontend_url", "secure"),
    [
        ("https://abi.example.com", True),
        ("https://localhost:3000", True),
        ("http://abi.example.com", True),  # plain http anywhere but here
        ("http://localhost:3000", False),
        ("http://127.0.0.1:12136", False),
    ],
)
def test_cookies_are_secure_unless_served_over_http_locally(
    monkeypatch, frontend_url: str, secure: bool
) -> None:
    monkeypatch.setattr(settings, "frontend_url", frontend_url)

    assert oidc_api._cookie_options()["secure"] is secure
    assert oidc_api._cookie_options()["httponly"] is True


# -- #904 A3: no cookie a sibling subdomain plants names a session ---------------------


def _secret(cookie: str) -> str | None:
    return runtime.session_secret(Headers({"cookie": cookie}))


def test_the_cookies_are_host_prefixed_when_secure(monkeypatch) -> None:
    monkeypatch.setattr(settings, "frontend_url", "https://abi.example.com")
    # ``__Host-``: Secure, Path=/ and no Domain, so a browser refuses one a sibling
    # subdomain (a Coder app on ``*.coder.<host>``) tries to set.
    assert runtime.session_cookie_name() == f"__Host-{settings.oidc_session_cookie}"
    assert runtime.binding_cookie_name() == "__Host-nexus_oidc_binding"


def test_the_cookies_keep_their_names_over_plain_http_locally(monkeypatch) -> None:
    # A browser keeps no Secure (so no ``__Host-``) cookie on plain http everywhere.
    monkeypatch.setattr(settings, "frontend_url", "http://localhost:3000")
    assert runtime.session_cookie_name() == settings.oidc_session_cookie
    assert runtime.binding_cookie_name() == "nexus_oidc_binding"


def test_the_session_cookie_is_read_past_a_malformed_one(monkeypatch) -> None:
    monkeypatch.setattr(settings, "frontend_url", "https://abi.example.com")
    name = runtime.session_cookie_name()
    assert _secret(f"{name}=s3cret") == "s3cret"
    # A tossed malformed cookie before the real one no longer signs everyone out.
    assert _secret(f'junk"=x; bad cookie; =; {name}=s3cret') == "s3cret"
    assert _secret(f"a=1;{name}=s3cret ; b=2") == "s3cret"


def test_several_session_cookies_name_no_session(monkeypatch) -> None:
    monkeypatch.setattr(settings, "frontend_url", "https://abi.example.com")
    name = runtime.session_cookie_name()
    assert _secret(f"{name}=attacker; {name}=victim") is None
    assert _secret(f"{name}=same; {name}=same") is None


def test_an_unprefixed_session_cookie_is_ignored_when_secure(monkeypatch) -> None:
    """The old name is what a sibling subdomain can still set (``Domain=<parent>``):
    it is never read, so sessions of before end and people sign in again once."""
    monkeypatch.setattr(settings, "frontend_url", "https://abi.example.com")
    assert _secret(f"{settings.oidc_session_cookie}=planted") is None
    assert _secret("") is None


def test_the_binding_cookie_of_before_is_cleared_over_local_http(monkeypatch) -> None:
    """#906 review: over plain http the binding cookie keeps its name but moved from
    ``/api/auth/oidc`` to ``/``; one left at the old path would make two, and the
    next callback ``browser_mismatch``."""
    from fastapi.responses import Response

    monkeypatch.setattr(settings, "frontend_url", "http://localhost:3000")
    response = Response()
    oidc_api._drop_binding(response)
    cleared = [
        c for c in response.headers.getlist("set-cookie") if c.startswith("nexus_oidc_binding=")
    ]
    assert any(f"Path={settings.api_prefix}/auth/oidc" in c for c in cleared)
    assert any("Path=/;" in c or c.endswith("Path=/") for c in cleared)

"""Pages SSO tokens: ES256, for one app, bound to an organization and its own portals (#904 C13)."""

from __future__ import annotations

import base64
import json

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from naas_abi.apps.nexus.apps.api.app.services.apps.pages_sso import (
    PagesSsoPortal,
    dev_app_url,
    is_loopback_host,
    mint_pages_sso_token,
    normalize_hostname,
    pages_sso_audiences,
    parse_dev_app_urls,
    portal_hostnames,
    public_jwks,
    retired_secret_warning,
    verify_pages_sso_token,
)

APP = "acme.portal:site"
OTHER = "acme.portal:other"


def _pem(curve: ec.EllipticCurve | None = None) -> str:
    key = ec.generate_private_key(curve or ec.SECP256R1())
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()


KEY = _pem()
JWKS = public_jwks(KEY)


def _mint(**fields):
    values = {
        "email": "Alex.Rivera@example.com",
        "user_id": "u-1",
        "organization_id": "org-a",
        "app_id": APP,
        "audience": "portal.a.example",
        "signing_key": KEY,
        "expires_seconds": 120,
    }
    return mint_pages_sso_token(**{**values, **fields})


def test_a_portal_of_the_organization_verifies_the_token() -> None:
    token, lifetime = _mint()
    assert lifetime == 120
    assert (
        verify_pages_sso_token(
            token, jwks=JWKS, audience="portal.a.example", organization_id="org-a"
        )
        == "alex.rivera@example.com"
    )


def test_a_token_minted_for_org_a_fails_at_org_bs_portal() -> None:
    token, _ = _mint()
    assert (
        verify_pages_sso_token(
            token, jwks=JWKS, audience="portal.a.example", organization_id="org-b"
        )
        is None
    )
    assert (
        verify_pages_sso_token(
            token, jwks=JWKS, audience="portal.b.example", organization_id="org-a"
        )
        is None
    )


def test_portals_hold_a_public_key_and_cannot_sign() -> None:
    """One shared HMAC secret let any portal forge tokens for all the others."""
    assert all(set(key) >= {"kty", "crv", "x", "y", "kid"} for key in JWKS["keys"])
    assert all("d" not in key for key in JWKS["keys"])
    assert all(key["alg"] == "ES256" and key["use"] == "sig" for key in JWKS["keys"])
    token, _ = _mint()
    header = json.loads(base64.urlsafe_b64decode(token.split(".")[0] + "=="))
    assert header["alg"] == "ES256" and header["kid"] == JWKS["keys"][0]["kid"]


def test_a_token_signed_by_another_key_or_tampered_with_is_refused() -> None:
    forged, _ = _mint(signing_key=_pem())
    assert (
        verify_pages_sso_token(
            forged, jwks=JWKS, audience="portal.a.example", organization_id="org-a"
        )
        is None
    )
    token, _ = _mint()
    head, body, sig = token.split(".")
    claims = json.loads(base64.urlsafe_b64decode(body + "=="))
    claims["org"] = "org-b"
    swapped = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    assert (
        verify_pages_sso_token(
            f"{head}.{swapped}.{sig}",
            jwks=JWKS,
            audience="portal.a.example",
            organization_id="org-b",
        )
        is None
    )
    for not_a_token in ("", "a.b", "a.b.c", "HMAC.sig"):
        assert (
            verify_pages_sso_token(
                not_a_token, jwks=JWKS, audience="portal.a.example", organization_id="org-a"
            )
            is None
        )


def test_only_a_p256_key_signs() -> None:
    with pytest.raises(ValueError):
        _mint(signing_key=_pem(ec.SECP384R1()))
    with pytest.raises(ValueError):
        _mint(signing_key="")
    with pytest.raises(ValueError):
        _mint(signing_key="not a key")


def test_the_audience_is_a_hostname() -> None:
    for audience in ("https://portal.a.example", "portal.a.example/x", "portal:443", "", "a b"):
        with pytest.raises(ValueError, match="hostname"):
            _mint(audience=audience)
    assert normalize_hostname(" Portal.A.Example. ") == "portal.a.example"


def test_the_token_lasts_fifteen_minutes_at_most() -> None:
    _, lifetime = _mint(expires_seconds=24 * 3600)
    assert lifetime == 15 * 60


def test_each_organization_registers_its_own_portals() -> None:
    portals = [
        PagesSsoPortal(organization="org-a", hostnames=["Portal.A.Example"]),
        PagesSsoPortal(organization="acme", hostnames=["docs.acme.example"]),
        PagesSsoPortal(organization="org-b", hostnames=["portal.b.example"]),
    ]
    # An organization is named by its id or its slug.
    assert portal_hostnames(portals, "org-a", "acme") == {"portal.a.example", "docs.acme.example"}
    assert portal_hostnames(portals, "org-b", "beta") == {"portal.b.example"}
    assert portal_hostnames(portals, "org-c", "gamma") == frozenset()


def test_audiences_are_the_portal_hosts() -> None:
    assert pages_sso_audiences("https://portal.example.com/login") == frozenset(
        {"portal.example.com"}
    )
    assert pages_sso_audiences("https://portal.example.com", "http://localhost:9") == frozenset(
        {"portal.example.com", "localhost"}
    )
    assert pages_sso_audiences(None, "") == frozenset()


def test_dev_app_urls_have_no_built_in_entry() -> None:
    assert parse_dev_app_urls(None) == {}
    assert parse_dev_app_urls("") == {}
    assert parse_dev_app_urls(
        "acme.portal:site=http://localhost:9, other.app=http://127.0.0.1:8080"
    ) == {
        "acme.portal:site": "http://localhost:9",
        "other.app": "http://127.0.0.1:8080",
    }


def test_loopback_hosts() -> None:
    for host in (
        "localhost",
        "LOCALHOST",
        "nexus.localhost",
        "127.0.0.1",
        "127.1.2.3",
        "::1",
        "[::1]",
    ):
        assert is_loopback_host(host), host
    for host in (
        "",
        "nexus.example.com",
        "localhost.example.com",
        "10.0.0.1",
        "0.0.0.0",  # nosec B104 - a host the loopback check refuses, not a bind
        "evil-localhost",
    ):
        assert not is_loopback_host(host), host


def test_a_dev_origin_counts_only_on_a_local_nexus_on_loopback() -> None:
    """``nexus_env`` defaults to ``local`` everywhere, so it is not enough alone:
    the Nexus web app must also be on a loopback host, which no deployed one is."""
    urls = "acme.portal:site=http://localhost:9"
    local = {"dev_app_urls": urls, "nexus_env": "local"}
    for frontend in ("http://localhost:3042", "https://nexus.localhost", "http://127.0.0.1:3000"):
        assert (
            dev_app_url("acme.portal:site", frontend_url=frontend, **local) == "http://localhost:9"
        )
    assert dev_app_url("acme.portal:other", frontend_url="http://localhost:3042", **local) is None
    for frontend in ("https://nexus.example.com", "", None):
        assert dev_app_url("acme.portal:site", frontend_url=frontend, **local) is None, frontend
    for env in ("staging", "cloudflare", "", None):
        assert (
            dev_app_url(
                "acme.portal:site",
                dev_app_urls=urls,
                nexus_env=env,
                frontend_url="http://localhost:3042",
            )
            is None
        ), env
    assert (
        dev_app_url(
            "acme.portal:site",
            dev_app_urls="",
            nexus_env="local",
            frontend_url="http://localhost:3042",
        )
        is None
    )


def _claims(token: str) -> dict:
    body = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))


def test_a_token_names_its_app_and_a_portal_may_check_it_or_not() -> None:
    """``app`` is the app id. A portal that does not name the app still accepts
    the token; one that names it accepts it for that app alone."""
    token, _ = _mint()
    assert _claims(token)["app"] == APP
    check = {"jwks": JWKS, "audience": "portal.a.example", "organization_id": "org-a"}
    assert verify_pages_sso_token(token, **check) == "alex.rivera@example.com"
    assert verify_pages_sso_token(token, app_id=APP, **check) == "alex.rivera@example.com"
    assert verify_pages_sso_token(token, app_id=OTHER, **check) is None
    assert verify_pages_sso_token(token, app_id="", **check) is None


def test_a_token_is_for_one_app_even_on_a_shared_host() -> None:
    """Two apps on ``localhost`` (one through the dev map): A's token is refused
    by a portal that checks it is B's."""
    token, _ = _mint(audience="localhost")
    check = {"jwks": JWKS, "audience": "localhost", "organization_id": "org-a"}
    assert verify_pages_sso_token(token, app_id=APP, **check) == "alex.rivera@example.com"
    assert verify_pages_sso_token(token, app_id=OTHER, **check) is None


@pytest.mark.parametrize("app_id", ["", "  "])
def test_a_token_without_an_app_is_not_minted(app_id: str) -> None:
    with pytest.raises(ValueError, match="names its app"):
        _mint(app_id=app_id)


def test_the_retired_hmac_secrets_left_in_the_environment_are_said_at_start() -> None:
    assert retired_secret_warning({}) is None
    assert retired_secret_warning({"PAGES_SSO_SECRET": " ", "PAGES_SSO_SECRETS": ""}) is None
    message = retired_secret_warning({"PAGES_SSO_SECRET": "zq-old-shared-value"})
    assert message is not None
    assert "PAGES_SSO_SECRET is set and sign nothing" not in message
    assert message.startswith("PAGES_SSO_SECRET is set")
    assert "pages_sso_signing_key" in message and "jwks.json" in message
    assert "zq-old-shared-value" not in message
    both = retired_secret_warning(
        {"PAGES_SSO_SECRET": "zq-a", "PAGES_SSO_SECRETS": '{"acme.portal:site": "zq-b"}'}
    )
    assert both is not None and both.startswith("PAGES_SSO_SECRET and PAGES_SSO_SECRETS are set")
    assert "zq-a" not in both and "zq-b" not in both


def test_a_retired_secret_is_found_whatever_the_case_of_its_name() -> None:
    """``Settings`` read names without case, so a lowercase ``.env`` entry counted."""
    assert retired_secret_warning({"pages_sso_secrets": "{}"}) is not None

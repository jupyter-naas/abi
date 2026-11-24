"""Pages SSO tokens: ES256, bound to an organization and its own portals (#904 C13)."""

from __future__ import annotations

import base64
import json

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from naas_abi.apps.nexus.apps.api.app.services.apps.pages_sso import (
    PagesSsoPortal,
    mint_pages_sso_token,
    normalize_hostname,
    portal_hostnames,
    public_jwks,
    verify_pages_sso_token,
)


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
        with pytest.raises(ValueError):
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

"""Tokens that let a Nexus user open a Pages portal of their organization.

A portal is a site of one organization (a Cloudflare Pages site, say) that signs
the user in from Nexus without a second login. The token, minted by
``POST /api/apps/sso-token`` (``adapters/primary``), is:

* **for a portal of the organization it is asked in**: the configuration
  registers each portal's hostnames to one organization (``pages_sso_portals``),
  and a hostname that is not one of the workspace's organization gets nothing;
* **bound to that organization and that hostname**: ``org`` and ``aud``, which
  the portal checks (``verify_pages_sso_token``), so a portal of one
  organization refuses the users of another;
* **signed with ES256** by a key only Nexus holds (``pages_sso_signing_key``,
  a P-256 private key in PEM): portals verify with the public key set Nexus
  publishes (``GET /api/apps/pages-sso/jwks.json``), so no portal can mint a
  token, for itself or for another;
* short: fifteen minutes at most (``pages_sso_expire_seconds``, five by default).

Claims: ``iss`` (``ISSUER``), ``aud`` (the portal's hostname), ``org``, ``sub``
(the user's id), ``email``, ``scope`` (``pages-sso``), ``iat``, ``exp``, ``jti``.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import time
from collections.abc import Iterable
from typing import Any

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from naas_abi.apps.nexus.pages_sso_config import PagesSsoPortal

PAGES_SSO_SCOPE = "pages-sso"
ISSUER = "abi-nexus/pages-sso"
ALGORITHM = "ES256"
MAX_SECONDS = 15 * 60
_HOSTNAME = re.compile(
    r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$"
)


__all__ = [
    "PagesSsoPortal",
    "mint_pages_sso_token",
    "normalize_hostname",
    "portal_hostnames",
    "public_jwks",
    "verify_pages_sso_token",
]


def normalize_hostname(value: str) -> str | None:
    """``value`` as a bare hostname (lower case, no trailing dot); None for
    anything else (a URL, a port, a path)."""
    host = str(value or "").strip().lower().rstrip(".")
    return host if _HOSTNAME.fullmatch(host) else None


def portal_hostnames(
    portals: Iterable[PagesSsoPortal], organization_id: str, organization_slug: str | None = None
) -> frozenset[str]:
    """The portal hostnames registered to the organization."""
    names = {organization_id, organization_slug} - {None, ""}
    found: set[str] = set()
    for portal in portals:
        if portal.organization in names:
            found.update(h for h in map(normalize_hostname, portal.hostnames) if h)
    return frozenset(found)


def _private_key(pem: str) -> ec.EllipticCurvePrivateKey:
    try:
        key = serialization.load_pem_private_key(str(pem or "").encode(), password=None)
    except (ValueError, TypeError) as exc:
        raise ValueError("pages_sso_signing_key is not a PEM private key") from exc
    if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
        raise ValueError("pages_sso_signing_key must be a P-256 (ES256) key")
    return key


def _b64(value: int) -> str:
    return base64.urlsafe_b64encode(value.to_bytes(32, "big")).decode().rstrip("=")


def _public_jwk(key: ec.EllipticCurvePrivateKey) -> dict[str, str]:
    numbers = key.public_key().public_numbers()
    jwk = {"crv": "P-256", "kty": "EC", "x": _b64(numbers.x), "y": _b64(numbers.y)}
    # RFC 7638 thumbprint: the key's id, the same wherever it is computed.
    thumbprint = hashlib.sha256(json.dumps(jwk, separators=(",", ":"), sort_keys=True).encode())
    kid = base64.urlsafe_b64encode(thumbprint.digest()).decode().rstrip("=")
    return {**jwk, "kid": kid, "alg": ALGORITHM, "use": "sig"}


def public_jwks(signing_key: str) -> dict[str, list[dict[str, str]]]:
    """The public key set portals verify with: no private part."""
    return {"keys": [_public_jwk(_private_key(signing_key))]}


def mint_pages_sso_token(
    *,
    email: str,
    user_id: str,
    organization_id: str,
    audience: str,
    signing_key: str,
    expires_seconds: int = 300,
) -> tuple[str, int]:
    """``(token, seconds it lasts)`` for one portal of one organization."""
    key = _private_key(signing_key)
    host = normalize_hostname(audience)
    if host is None:
        raise ValueError("audience must be a hostname")
    if not organization_id or not user_id:
        raise ValueError("a Pages SSO token names its organization and its user")
    lifetime = max(30, min(int(expires_seconds), MAX_SECONDS))
    now = int(time.time())
    claims = {
        "iss": ISSUER,
        "aud": host,
        "org": organization_id,
        "sub": user_id,
        "email": email.strip().lower(),
        "scope": PAGES_SSO_SCOPE,
        "iat": now,
        "exp": now + lifetime,
        "jti": secrets.token_urlsafe(12),
    }
    token = jwt.encode(claims, key, algorithm=ALGORITHM, headers={"kid": _public_jwk(key)["kid"]})
    return token, lifetime


def verify_pages_sso_token(
    token: str,
    *,
    jwks: dict[str, Any],
    audience: str,
    organization_id: str,
) -> str | None:
    """What a portal checks: the email when the token is valid for this portal
    (``audience``) of this organization, else None. Reference implementation
    for portals, which hold ``jwks`` (public keys) only."""
    host = normalize_hostname(audience)
    if not token or host is None or not organization_id:
        return None
    try:
        kid = jwt.get_unverified_header(token).get("kid")
        found = next((k for k in jwks.get("keys", []) if k.get("kid") == kid), None)
        if found is None:
            return None
        claims = jwt.decode(
            token,
            jwt.PyJWK(found, algorithm=ALGORITHM).key,
            algorithms=[ALGORITHM],
            audience=host,
            issuer=ISSUER,
            options={"require": ["exp", "iat", "aud", "iss", "sub"]},
        )
    except (jwt.InvalidTokenError, jwt.PyJWKError, ValueError, TypeError):
        return None
    if claims.get("scope") != PAGES_SSO_SCOPE or claims.get("org") != organization_id:
        return None
    email = str(claims.get("email") or "").strip().lower()
    return email if "@" in email else None

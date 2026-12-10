"""Tokens that let a Nexus user open the portal of one module app, in their organization.

A portal is a site of one organization (a Cloudflare Pages site, say) that signs
the user in from Nexus without a second login. The token, minted by
``POST /api/apps/sso-token`` (``adapters/primary``), is:

* **for one app the caller may open**: it names the app (``app``, the
  ``<module_path>:<app_dir>`` id) and its ``aud`` is that app's hostname (on a
  local Nexus on loopback, the host of its dev origin may be too: ``dev_app_url``);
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

Claims: ``iss`` (``ISSUER``), ``aud`` (the portal's hostname), ``app``, ``org``,
``sub`` (the user's id), ``email``, ``scope`` (``pages-sso``), ``iat``, ``exp``,
``jti``.

The HMAC secrets are retired: the shared ``pages_sso_secret`` and the per-app
``pages_sso_secrets`` sign nothing (``RETIRED_SECRET_SETTINGS``).
"""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import re
import secrets
import time
from collections.abc import Iterable, Mapping
from typing import Any
from urllib.parse import urlparse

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

# The HMAC secrets of the earlier forms: the one every portal shared, then one
# per app. Both signed and verified, so a portal could mint its own sign-ins.
RETIRED_SECRET_SETTINGS = ("pages_sso_secret", "pages_sso_secrets")
MOVE_TO_THE_SIGNING_KEY = (
    "No portal gets a token from an HMAC secret any more: Nexus signs Pages SSO tokens "
    "with ES256 (pages_sso_signing_key, a P-256 private key in PEM), each organization "
    "registers its portals' hostnames (pages_sso_portals), and portals verify with "
    "/api/apps/pages-sso/jwks.json."
)


__all__ = [
    "PagesSsoPortal",
    "dev_app_url",
    "is_loopback_host",
    "mint_pages_sso_token",
    "normalize_hostname",
    "pages_sso_audiences",
    "parse_dev_app_urls",
    "portal_hostnames",
    "public_jwks",
    "retired_secret_warning",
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


def retired_secret_warning(environ: Mapping[str, str]) -> str | None:
    """What to say at start while ``PAGES_SSO_SECRET`` or ``PAGES_SSO_SECRETS`` is
    still set, else None. Names are matched without case, as ``Settings`` read them."""
    retired = {name.upper() for name in RETIRED_SECRET_SETTINGS}
    found = sorted(
        {
            name.upper()
            for name, value in environ.items()
            if name.upper() in retired and str(value or "").strip()
        }
    )
    if not found:
        return None
    verb = "is set and signs" if len(found) == 1 else "are set and sign"
    return f"{' and '.join(found)} {verb} nothing. {MOVE_TO_THE_SIGNING_KEY}"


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
    app_id: str,
    audience: str,
    signing_key: str,
    expires_seconds: int = 300,
) -> tuple[str, int]:
    """``(token, seconds it lasts)`` for the portal of one app, in one organization."""
    key = _private_key(signing_key)
    host = normalize_hostname(audience)
    if host is None:
        raise ValueError("audience must be a hostname")
    app = str(app_id or "").strip()
    if not app:
        raise ValueError("a Pages SSO token names its app")
    if not organization_id or not user_id:
        raise ValueError("a Pages SSO token names its organization and its user")
    lifetime = max(30, min(int(expires_seconds), MAX_SECONDS))
    now = int(time.time())
    claims = {
        "iss": ISSUER,
        "aud": host,
        "app": app,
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
    app_id: str | None = None,
) -> str | None:
    """What a portal checks: the email when the token is valid for this portal
    (``audience``) of this organization, else None. With ``app_id``, the token's
    ``app`` claim must also be that app. Reference implementation for portals,
    which hold ``jwks`` (public keys) only."""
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
    if app_id is not None and claims.get("app") != app_id.strip():
        return None
    email = str(claims.get("email") or "").strip().lower()
    return email if "@" in email else None


def pages_sso_audiences(*urls: str | None) -> frozenset[str]:
    """Hostnames of the portal URLs a proof may name. The port is not part of it."""
    hosts: set[str] = set()
    for url in urls:
        if not url:
            continue
        hostname = (urlparse(url).hostname or "").strip().lower()
        if hostname:
            hosts.add(hostname)
    return frozenset(hosts)


def parse_dev_app_urls(raw: str | None) -> dict[str, str]:
    """``id=url`` pairs, comma-separated. The first ``=`` splits id from URL.

    Empty when unset. Callers pass an entry only for the app being opened, and
    only while Nexus is local. There is no built-in catalog id.
    """
    out: dict[str, str] = {}
    if not raw:
        return out
    for part in raw.split(","):
        trimmed = part.strip()
        eq = trimmed.find("=")
        if eq <= 0:
            continue
        app_id = trimmed[:eq].strip()
        target = trimmed[eq + 1 :].strip()
        if app_id and target:
            out[app_id] = target
    return out


def is_loopback_host(host: str | None) -> bool:
    """``localhost``, a ``*.localhost`` name or a loopback address."""
    name = (host or "").strip().lower().rstrip(".")
    if name.startswith("[") and name.endswith("]"):
        name = name[1:-1]
    if name == "localhost" or name.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


def dev_app_url(
    app_id: str,
    *,
    dev_app_urls: str | None,
    nexus_env: str | None,
    frontend_url: str | None,
) -> str | None:
    """The dev origin ``NEXUS_DEV_APP_URLS`` names for ``app_id`` on a local Nexus, else None.

    ``nexus_env`` is ``local`` by default on every install, deployed ones
    included, so it is not enough alone: the Nexus web app (``frontend_url``)
    must also be on a loopback host, which no deployed Nexus is.
    """
    if str(nexus_env or "").strip().lower() != "local":
        return None
    if not is_loopback_host(urlparse(frontend_url or "").hostname):
        return None
    return parse_dev_app_urls(dev_app_urls).get(app_id)

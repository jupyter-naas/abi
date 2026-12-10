"""Build the sign-in service, and resolve the session cookie of a request.

``RUNTIME`` reads the engine's identity and IAM services; tests replace it
with ``configure``.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from urllib.parse import urlparse

from fastapi import HTTPException
from naas_abi.apps.nexus.apps.api.app.core.config import settings
from naas_abi.apps.nexus.apps.api.app.services.oidc.adapters.secondary.engine import (
    EngineIAMPrincipals,
    EngineIdentityGateway,
    default_iam,
    default_identity,
)
from naas_abi.apps.nexus.apps.api.app.services.oidc.adapters.secondary.postgres import (
    OidcSessionSecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.oidc.service import (
    ActiveSession,
    OidcSignInService,
    SessionRefreshUnavailable,
    csrf_matches,
)
from naas_abi.apps.nexus.apps.api.app.services.secrets_crypto import (
    encrypt_secret_value,
    try_decrypt_secret_value,
)
from naas_abi_core import logger
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import Headers
from starlette.types import Scope

CSRF_HEADER = "x-csrf-token"
BINDING_COOKIE = "nexus_oidc_binding"
# ``__Host-``: a browser keeps a cookie of this prefix only when it is Secure, has
# Path=/ and no Domain, so no other origin of the site (a Coder app on a sibling
# subdomain) can set one in its place (#904 A3).
HOST_PREFIX = "__Host-"
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
# Around a cookie pair, only what HTTP allows (space, tab); a name is visible ASCII.
_OWS = " \t"
_TOKEN_NAME = re.compile(r"[\x21-\x7e]+")
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# What a request is for, as the browser states it (``Sec-Fetch-Dest``): a page
# or a frame showing an API response. The cookie never authenticates one: a link
# to ``/api/...`` must not act as the user, whatever it serves.
_DOCUMENT_DESTINATIONS = frozenset(
    {"document", "iframe", "frame", "embed", "object", "fencedframe"}
)


def is_document_request(headers: Headers) -> bool:
    """A navigation, or a frame, embed or object, rather than a ``fetch`` of the web app."""
    return (
        headers.get("sec-fetch-dest", "").strip().lower() in _DOCUMENT_DESTINATIONS
        or headers.get("sec-fetch-mode", "").strip().lower() == "navigate"
    )


def secure_cookies() -> bool:
    """Secure, except for a deployment served over plain http on this machine
    (``abi dev``): a browser may keep a Secure cookie on http://localhost, but
    Safari, scripts and proxies do not, and the sign-in would end in
    ``browser_mismatch``. Anything else is Secure."""
    url = urlparse(settings.frontend_url)
    return not (url.scheme == "http" and url.hostname in _LOCAL_HOSTS)


def _cookie_name(name: str) -> str:
    return f"{HOST_PREFIX}{name}" if secure_cookies() else name


def session_cookie_name() -> str:
    """``__Host-<oidc_session_cookie>`` (``__Host-nexus_session``) wherever cookies
    are Secure; the bare name only over plain http on this machine. A cookie of
    the bare name is never read where the prefixed one is used: it is the one a
    sibling subdomain can still plant."""
    return _cookie_name(settings.oidc_session_cookie)


def binding_cookie_name() -> str:
    """The cookie binding a sign-in in flight to its browser, prefixed alike."""
    return _cookie_name(BINDING_COOKIE)


def redirect_uri() -> str:
    return settings.oidc_redirect_uri or (
        f"{settings.api_url.rstrip('/')}{settings.api_prefix}/auth/oidc/callback"
    )


class OidcRuntime:
    def __init__(
        self,
        identity: Callable[[], Any | None] = default_identity,
        iam: Callable[[], Any | None] = default_iam,
    ) -> None:
        self.identity = EngineIdentityGateway(identity)
        self.principals = EngineIAMPrincipals(iam)

    def service(self, db: AsyncSession) -> OidcSignInService:
        from naas_abi.apps.nexus.apps.api.app.services.invites import runtime as invites

        claim = invites.RUNTIME.claimer(db)
        return OidcSignInService(
            OidcSessionSecondaryAdapterPostgres(db),
            self.identity,
            self.principals,
            redirect_uri=redirect_uri(),
            session_max_age=timedelta(hours=settings.oidc_session_max_age_hours),
            encrypt=encrypt_secret_value,
            decrypt=try_decrypt_secret_value,
            on_signed_in=claim,
        )


RUNTIME = OidcRuntime()


def configure(runtime: OidcRuntime) -> OidcRuntime:
    """Replace the runtime (tests); returns the previous one."""
    global RUNTIME
    previous, RUNTIME = RUNTIME, runtime
    return previous


@dataclass(frozen=True)
class CookieAuth:
    """What a request's session cookie established."""

    session: ActiveSession | None
    # The cookie names a live session, but the request changes state without
    # the session's CSRF token: it is not authenticated.
    csrf_failed: bool = False
    # The session is due and its provider could not refresh it just now: it is
    # kept, and the request is answered 503, retryable (#1789).
    unavailable: bool = False


# Seconds a client waits before retrying a request whose session could not be
# refreshed (``refresh_unavailable``).
REFRESH_RETRY_AFTER_SECONDS = 2


def refresh_unavailable(request: Any) -> HTTPException | None:
    """503, retryable, when the request's session is due and its provider could
    not refresh it just now (``RequestIdentityMiddleware`` marks it
    ``nexus_session_unavailable``): the session is kept, and the web app retries
    rather than signing out, which it does on a 401 only (#1789)."""
    if not getattr(request.state, "nexus_session_unavailable", False):
        return None
    return HTTPException(
        status_code=503,
        detail="The session could not be refreshed just now; retry",
        headers={"Retry-After": str(REFRESH_RETRY_AFTER_SECONDS)},
    )


def cookie_values(raw: str | None, name: str) -> list[str]:
    """Every value of the cookie ``name`` in a ``Cookie`` header, in order. Lenient:
    a malformed pair (no ``=``, a stray quote) is skipped, never the end of the
    header, so a junk cookie set before the real one hides nothing (#904 A3).

    Only space and tab are trimmed around a name (RFC 6265's OWS), and a name with a
    byte outside a token's ``0x21-0x7E`` is no cookie of ours: Starlette decodes the
    header as Latin-1, and ``str.strip()`` would turn a cookie a browser keeps as
    ``\xa0__Host-nexus_session`` (an ordinary name, so a sibling subdomain may set it
    with ``Domain=``) into ``__Host-nexus_session`` (#906 security review)."""
    found: list[str] = []
    for pair in (raw or "").split(";"):
        key, separator, value = pair.partition("=")
        key = key.strip(_OWS)
        if separator and key == name and _TOKEN_NAME.fullmatch(key):
            found.append(value.strip(_OWS))
    return found


def session_secret(headers: Headers) -> str | None:
    """The secret of the request's session cookie, None without exactly one. Two
    cookies of the name (one set with ``Domain=`` by another origin of the site,
    or a path-scoped one) name no session: which one is the browser's own cannot
    be told, and neither is used."""
    values = [
        v for raw in headers.getlist("cookie") for v in cookie_values(raw, session_cookie_name())
    ]
    if len(values) != 1 or not values[0]:
        return None
    return values[0]


async def cookie_auth(scope: Scope) -> CookieAuth | None:
    """The session a request's cookie names, None without one. Fails closed:
    a lookup that fails authenticates nobody."""
    headers = Headers(scope=scope)
    secret = session_secret(headers)
    if secret is None:
        return None
    if is_document_request(headers):
        return CookieAuth(session=None)
    from naas_abi.apps.nexus.apps.api.app.core.database import AsyncSessionLocal

    try:
        async with AsyncSessionLocal() as db:
            session = await RUNTIME.service(db).resolve(secret)
    except SessionRefreshUnavailable:
        return CookieAuth(session=None, unavailable=True)
    except Exception as exc:  # noqa: BLE001 - fail closed
        logger.warning(f"Session lookup failed; the request names no user: {exc}")
        return CookieAuth(session=None)
    if session is None:
        return CookieAuth(session=None)
    method = str(scope.get("method", "GET")).upper()
    if method not in _SAFE_METHODS and not csrf_matches(secret, headers.get(CSRF_HEADER)):
        return CookieAuth(session=None, csrf_failed=True)
    return CookieAuth(session=session)

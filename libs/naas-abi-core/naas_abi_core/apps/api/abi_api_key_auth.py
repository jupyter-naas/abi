"""The deployment's key (``ABI_API_KEY``): its strength, and the checks of the
engine's routes and of ``/app-html/`` assets (the key, or a validator's grant)."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
from collections.abc import Callable
from typing import NamedTuple

from fastapi import HTTPException, status
from fastapi.security.utils import get_authorization_scheme_param
from starlette.requests import HTTPConnection, Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

logger = logging.getLogger(__name__)

# The cookie ``/app-html/`` once stamped from a ``?token=`` link. It is no
# credential any more (a crafted link planted someone else's grant with it): the
# name stays reserved, so no app sets a cookie of that name.
APP_HTML_TOKEN_COOKIE = "abi_app_html_token"

# Extra validators (e.g. Nexus JWT) registered at startup. Signature:
# ``(token, request) -> bool``.
_EXTRA_APP_HTML_TOKEN_VALIDATORS: list[Callable[[str, Request], bool]] = []


def register_app_html_token_validator(
    validator: Callable[[str, Request], bool],
) -> None:
    """Register an additional ``/app-html/`` token checker (Nexus JWT, etc.)."""
    _EXTRA_APP_HTML_TOKEN_VALIDATORS.append(validator)


def clear_app_html_token_validators() -> None:
    """Test helper — wipe registered validators."""
    _EXTRA_APP_HTML_TOKEN_VALIDATORS.clear()


def routed_path(request: Request) -> str:
    """The path the router dispatches on (``scope["path"]``).

    Access checks decide on this, never on ``request.url``: the URL is rebuilt
    from the ``Host`` header, which the client chooses."""
    return str(request.scope.get("path") or "")


def extract_bearer_token(request: HTTPConnection) -> str | None:
    """The ``Authorization: Bearer`` credential of the request, or None. The
    one place the deployment's key (``ABI_API_KEY``) is read from: a URL ends
    in access logs, browser history and ``Referer`` headers.

    A bearer equal to a ``?token=`` of the same request came from the URL: a
    proxy copied it (the web host's ``/app-html/`` route does). It is a query
    credential, so None here."""
    authorization = request.headers.get("Authorization")
    if authorization:
        scheme, header_token = get_authorization_scheme_param(authorization)
        if scheme.lower() == "bearer" and header_token:
            if any(
                hmac.compare_digest(header_token.encode(), value.encode())
                for value in request.query_params.getlist("token")
            ):
                return None
            return header_token
    return None


def extract_abi_api_token(request: HTTPConnection) -> str | None:
    """The bearer or ``?token=`` credential of the request: a grant a
    registered validator checks (an ``/app-html/`` link opens from a URL). Never
    the deployment's key, which counts from the header only
    (``extract_bearer_token``). No cookie: a credential in a cookie would come
    with requests the user did not make."""
    authorization = request.headers.get("Authorization")
    if authorization:
        scheme, header_token = get_authorization_scheme_param(authorization)
        if scheme.lower() == "bearer" and header_token:
            return header_token

    query_token = request.query_params.get("token")
    if query_token:
        return query_token
    return None


# SHA-256 of values that are retired as ``ABI_API_KEY``: they were published,
# so no deployment may use them. Kept as hashes: the values are not in source.
RETIRED_ABI_API_KEY_SHA256 = frozenset(
    {
        "bc51a115e98eb5b83037f309dc191fb933679a10c5d9017534f9f443d6fad8f6",
    }
)


# The fewest characters a deployment key has: `abi` generates 43
# (``secrets.token_urlsafe(32)``) or 36 (a UUID).
MIN_ABI_API_KEY_LENGTH = 32
# Fewer distinct characters than this is no random key, whatever its length.
_MIN_DISTINCT_CHARACTERS = 8
# Values templates and guides wrote as a stand-in. Most are short, so the
# length check refuses them anyway; listed so the reason is plain.
PLACEHOLDER_ABI_API_KEYS = frozenset(
    value.casefold()
    for value in (
        "placeholder",
        "changeme",
        "change-me",
        "change_me",
        "secret",
        "password",
        "abi",
        "admin",
        "test",
        "example",
        "your-api-key",
        "your_api_key",
    )
)


class WeakAbiApiKeyError(RuntimeError):
    """``ABI_API_KEY`` holds a weak value: the API does not start with it."""


class RetiredAbiApiKeyError(WeakAbiApiKeyError):
    """``ABI_API_KEY`` holds a retired value: the API does not start with it."""


def is_retired_abi_api_key(value: str | None) -> bool:
    """Whether ``value`` is a retired API key, compared by hash."""
    if not value:
        return False
    digest = hashlib.sha256(value.strip().encode()).hexdigest()
    return any(
        hmac.compare_digest(digest, known) for known in RETIRED_ABI_API_KEY_SHA256
    )


def is_weak_abi_api_key(value: str | None) -> bool:
    """Whether ``value``, set, is no key a deployment may use: retired, a known
    placeholder, shorter than ``MIN_ABI_API_KEY_LENGTH`` or made of a few
    characters. An unset value is no key at all, not a weak one."""
    if not value or not value.strip():
        return False
    stripped = value.strip()
    return (
        is_retired_abi_api_key(stripped)
        or stripped.casefold() in PLACEHOLDER_ABI_API_KEYS
        or len(stripped) < MIN_ABI_API_KEY_LENGTH
        or len(set(stripped)) < _MIN_DISTINCT_CHARACTERS
    )


_NEW_KEY_HINT = (
    "set a new, random key of at least "
    f"{MIN_ABI_API_KEY_LENGTH} characters (`abi stack start`, `abi dev up` and "
    "`abi deploy local` generate one into .env; or `python -c 'import secrets; "
    "print(secrets.token_urlsafe(32))'`) and restart"
)


def refuse_weak_abi_api_key() -> None:
    """Raise when the configured ``ABI_API_KEY`` is weak or retired. Called
    before the API starts. The error never holds the value."""
    value = os.environ.get("ABI_API_KEY")
    if is_retired_abi_api_key(value):
        raise RetiredAbiApiKeyError(
            f"ABI_API_KEY holds a retired value that was published: {_NEW_KEY_HINT}"
        )
    if is_weak_abi_api_key(value):
        raise WeakAbiApiKeyError(
            "ABI_API_KEY holds a known stand-in or a short value, which anyone could "
            f"guess: {_NEW_KEY_HINT}"
        )


def expected_abi_api_key() -> str | None:
    """The configured ``ABI_API_KEY``; never a weak or retired value."""
    value = os.environ.get("ABI_API_KEY")
    if not value or is_weak_abi_api_key(value):
        return None
    return value


def is_abi_api_token_valid(token: str | None) -> bool:
    expected = expected_abi_api_key()
    if not expected or not token:
        return False
    return hmac.compare_digest(token.encode(), expected.encode())


class AppHtmlCheck(NamedTuple):
    """What a request to ``/app-html/`` presents, checked once."""

    token: str | None
    authorized: bool


def check_app_html_request(request: Request) -> AppHtmlCheck:
    """Whether the request's bearer is ``ABI_API_KEY`` or a registered
    validator accepts its credential (a bearer or a ``?token=`` link). The key
    counts from the header only. The validators may ask IAM: this runs once
    per request, and off the event loop when called from the middleware."""
    bearer = extract_bearer_token(request)
    if is_abi_api_token_valid(bearer):
        return AppHtmlCheck(bearer, True)
    token = extract_abi_api_token(request)
    if not token:
        return AppHtmlCheck(token, False)
    for validator in tuple(_EXTRA_APP_HTML_TOKEN_VALIDATORS):
        try:
            if validator(token, request):
                return AppHtmlCheck(token, True)
        except Exception as exc:  # noqa: BLE001 — never fail open on validator bugs
            logger.debug("app-html token validator error: %s", exc)
    return AppHtmlCheck(token, False)


def is_app_html_request_authorized(request: Request) -> bool:
    """True when ``ABI_API_KEY`` matches or any registered JWT validator accepts."""
    return check_app_html_request(request).authorized


def require_abi_api_token(request: Request) -> None:
    """Raise ``401`` when the request is missing a valid app-html credential."""
    if not is_app_html_request_authorized(request):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )


class AppHtmlAbiKeyMiddleware:
    """Require a credential for everything under ``/app-html/``: HTTP requests
    and WebSockets alike (an ASGI middleware, so no scope slips past it).

    Accepted credentials: ``ABI_API_KEY`` as a bearer (as on ``/agents``), or
    one a registered validator accepts, as a bearer or ``?token=`` (a Nexus
    link to the app). No cookie is one. CORS preflight (``OPTIONS``)
    passes; a refused WebSocket is closed with 1008.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        kind = scope["type"]
        if kind not in ("http", "websocket") or not str(
            scope.get("path") or ""
        ).startswith("/app-html/"):
            await self.app(scope, receive, send)
            return
        if kind == "http" and scope.get("method") == "OPTIONS":
            await self.app(scope, receive, send)
            return
        # The validators read the request's headers, query and routed path only.
        check = await asyncio.to_thread(
            check_app_html_request, Request({**scope, "type": "http"})
        )
        if check.authorized:
            await self.app(scope, receive, send)
            return
        if kind == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        response = JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content={"detail": "Invalid authentication credentials"},
            headers={"WWW-Authenticate": "Bearer"},
        )
        await response(scope, receive, send)

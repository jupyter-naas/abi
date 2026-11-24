"""Shared ABI API key (+ optional JWT) checks for ``/app-html/`` assets."""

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


def extract_abi_api_token(request: HTTPConnection) -> str | None:
    """The bearer or ``?token=`` credential of the request (agent parity). No
    cookie: a credential in a cookie would come with requests the user did not
    make."""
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


class RetiredAbiApiKeyError(RuntimeError):
    """``ABI_API_KEY`` holds a retired value: the API does not start with it."""


def is_retired_abi_api_key(value: str | None) -> bool:
    """Whether ``value`` is a retired API key, compared by hash."""
    if not value:
        return False
    digest = hashlib.sha256(value.strip().encode()).hexdigest()
    return any(
        hmac.compare_digest(digest, known) for known in RETIRED_ABI_API_KEY_SHA256
    )


def refuse_retired_abi_api_key() -> None:
    """Raise when the configured ``ABI_API_KEY`` is a retired value. Called
    before the API starts: set a new key (``abi`` generates one) and restart."""
    if is_retired_abi_api_key(os.environ.get("ABI_API_KEY")):
        raise RetiredAbiApiKeyError(
            "ABI_API_KEY holds a retired value that was published: set a new, "
            "random key (for example `python -c 'import secrets; "
            "print(secrets.token_urlsafe(32))'`) and restart"
        )


def expected_abi_api_key() -> str | None:
    """The configured ``ABI_API_KEY``; never a retired value."""
    value = os.environ.get("ABI_API_KEY")
    if not value or is_retired_abi_api_key(value):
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
    """Whether ``ABI_API_KEY`` matches or a registered validator accepts. The
    validators may ask IAM: this runs once per request, and off the event loop
    when called from the middleware."""
    token = extract_abi_api_token(request)
    if is_abi_api_token_valid(token):
        return AppHtmlCheck(token, True)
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

    Accepted credentials (same channels as ``/agents``), as a bearer or
    ``?token=``: ``ABI_API_KEY``, or one a registered validator accepts (a
    Nexus link to the app). No cookie is one. CORS preflight (``OPTIONS``)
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

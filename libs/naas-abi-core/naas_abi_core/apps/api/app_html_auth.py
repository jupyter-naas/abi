"""Credential checks for ``/app-html/`` and the module routes the engine guards.

The engine has no shared key. A request passes only when a registered validator
accepts the credential it presents: Nexus registers one for app and preview
links (``abi_gk_``, IAM grants), each for the ``/app-html/`` path it opens. With
no validator registered, nothing passes. No cookie is a credential: a cookie
comes with requests the user did not make.
"""

from __future__ import annotations

import asyncio
import logging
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

# Validators (e.g. Nexus links) registered at startup. Signature:
# ``(token, request) -> bool``.
_EXTRA_APP_HTML_TOKEN_VALIDATORS: list[Callable[[str, Request], bool]] = []


def register_app_html_token_validator(
    validator: Callable[[str, Request], bool],
) -> None:
    """Register a ``/app-html/`` token checker (Nexus links, etc.)."""
    _EXTRA_APP_HTML_TOKEN_VALIDATORS.append(validator)


def clear_app_html_token_validators() -> None:
    """Test helper — wipe registered validators."""
    _EXTRA_APP_HTML_TOKEN_VALIDATORS.clear()


def routed_path(request: Request) -> str:
    """The path the router dispatches on (``scope["path"]``).

    Access checks decide on this, never on ``request.url``: the URL is rebuilt
    from the ``Host`` header, which the client chooses."""
    return str(request.scope.get("path") or "")


def extract_app_html_token(request: HTTPConnection) -> str | None:
    """The bearer or ``?token=`` credential of the request: a grant a
    registered validator checks (an ``/app-html/`` link opens from a URL). No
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


class AppHtmlCheck(NamedTuple):
    """What a request to ``/app-html/`` presents, checked once."""

    token: str | None
    authorized: bool


def check_app_html_request(request: Request) -> AppHtmlCheck:
    """Whether a registered validator accepts the request's credential (a
    bearer or a ``?token=`` link). The validators may ask IAM: this runs once
    per request, and off the event loop when called from the middleware."""
    token = extract_app_html_token(request)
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
    """True when a registered validator accepts the request's credential."""
    return check_app_html_request(request).authorized


def require_app_html_token(request: Request) -> None:
    """Raise ``401`` when the request is missing a valid app-html credential."""
    if not is_app_html_request_authorized(request):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )


class AppHtmlAuthMiddleware:
    """Require a credential for everything under ``/app-html/``: HTTP requests
    and WebSockets alike (an ASGI middleware, so no scope slips past it).

    Accepted credentials: one a registered validator accepts, as a bearer or
    ``?token=`` (an ``abi_gk_`` link to the app). No cookie is one. CORS
    preflight (``OPTIONS``) passes; a refused WebSocket is closed with 1008.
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

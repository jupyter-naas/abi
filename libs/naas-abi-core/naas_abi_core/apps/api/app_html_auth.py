"""Credential checks for ``/app-html/`` and the module routes the engine guards.

The engine has no shared key. A request passes only when a registered validator
accepts the credential it presents: Nexus registers one for app and preview
links (``abi_gk_``, IAM grants), each for the ``/app-html/`` path it opens. With
no validator registered, nothing passes.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import NamedTuple

from fastapi import HTTPException, status
from fastapi.security.utils import get_authorization_scheme_param
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import HTTPConnection, Request
from starlette.responses import JSONResponse, Response

logger = logging.getLogger(__name__)

# Cookie stamped when a ``?token=`` link opens ``/app-html/`` so SPA asset and
# soft-nav requests keep working without re-attaching the query param.
APP_HTML_TOKEN_COOKIE = "abi_app_html_token"
# A link is an IAM grant, eight hours at most; the cookie matches that ceiling.
APP_HTML_TOKEN_COOKIE_MAX_AGE = 8 * 60 * 60

# Validators (e.g. Nexus links) registered at startup. Signature:
# ``(token, connection) -> bool``: a request, or a WebSocket's handshake.
_EXTRA_APP_HTML_TOKEN_VALIDATORS: list[Callable[[str, HTTPConnection], bool]] = []


def register_app_html_token_validator(
    validator: Callable[[str, HTTPConnection], bool],
) -> None:
    """Register a ``/app-html/`` token checker (Nexus links, etc.)."""
    _EXTRA_APP_HTML_TOKEN_VALIDATORS.append(validator)


def clear_app_html_token_validators() -> None:
    """Test helper — wipe registered validators."""
    _EXTRA_APP_HTML_TOKEN_VALIDATORS.clear()


def routed_path(request: HTTPConnection) -> str:
    """The path the router dispatches on (``scope["path"]``).

    Access checks decide on this, never on ``request.url``: the URL is rebuilt
    from the ``Host`` header, which the client chooses."""
    return str(request.scope.get("path") or "")


def extract_app_html_token(request: HTTPConnection) -> str | None:
    """Return the bearer, ``?token=`` or scoped cookie credential."""
    authorization = request.headers.get("Authorization")
    if authorization:
        scheme, header_token = get_authorization_scheme_param(authorization)
        if scheme.lower() == "bearer" and header_token:
            return header_token

    query_token = request.query_params.get("token")
    if query_token:
        return query_token

    cookie_token = request.cookies.get(APP_HTML_TOKEN_COOKIE)
    if cookie_token:
        return cookie_token
    return None


class AppHtmlCheck(NamedTuple):
    """What a request to ``/app-html/`` presents, checked once."""

    token: str | None
    authorized: bool
    # A credential that arrived as ``?token=``: it is kept in a cookie so the
    # page's own requests carry it.
    stamp: bool


def check_app_html_request(request: HTTPConnection) -> AppHtmlCheck:
    """Whether a registered validator accepts the credential, and whether the
    credential is to be stamped into the cookie. The validators may ask IAM:
    this runs once per request (or WebSocket handshake), and off the event loop
    when called from the middleware."""
    token = extract_app_html_token(request)
    if not token:
        return AppHtmlCheck(token, False, False)
    for validator in tuple(_EXTRA_APP_HTML_TOKEN_VALIDATORS):
        try:
            if validator(token, request):
                return AppHtmlCheck(
                    token, True, request.query_params.get("token") == token
                )
        except Exception as exc:  # noqa: BLE001 — never fail open on validator bugs
            logger.debug("app-html token validator error: %s", exc)
    return AppHtmlCheck(token, False, False)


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


def _stamp_app_html_token_cookie(
    response: Response,
    *,
    token: str,
    request: Request,
) -> None:
    response.set_cookie(
        key=APP_HTML_TOKEN_COOKIE,
        value=token,
        max_age=APP_HTML_TOKEN_COOKIE_MAX_AGE,
        path="/app-html/",
        httponly=True,
        samesite="lax",
        secure=request.scope.get("scheme") == "https",
    )


class AppHtmlAuthMiddleware(BaseHTTPMiddleware):
    """Require a credential for every ``/app-html/`` request.

    Accepted credentials, each one checked by a registered validator:
    * ``Authorization: Bearer <link>`` or ``?token=<link>`` (an ``abi_gk_`` link)
    * HttpOnly cookie ``abi_app_html_token`` stamped from a prior ``?token=``

    CORS preflight (``OPTIONS``) is allowed through.
    """

    async def dispatch(self, request: Request, call_next) -> Response:
        path = routed_path(request)
        if path.startswith("/app-html/") and request.method != "OPTIONS":
            check = await asyncio.to_thread(check_app_html_request, request)
            if not check.authorized:
                return JSONResponse(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    content={"detail": "Invalid authentication credentials"},
                    headers={"WWW-Authenticate": "Bearer"},
                )
            response = await call_next(request)
            if check.stamp and check.token is not None:
                _stamp_app_html_token_cookie(
                    response, token=check.token, request=request
                )
            return response
        return await call_next(request)

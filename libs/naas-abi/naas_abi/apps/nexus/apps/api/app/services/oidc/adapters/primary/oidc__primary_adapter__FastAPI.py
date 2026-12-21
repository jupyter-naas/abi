"""``/api/auth/oidc``: sign-in through the engine's identity providers.

* ``GET  /providers``  the providers a login page offers (public).
* ``POST /route``      the provider an email goes to (public).
* ``GET  /login``      start a sign-in: 302 to the provider, with a browser-binding cookie.
* ``GET  /callback``   the provider's redirect: the session cookie, then 302 to the web app.
* ``GET  /session``    the signed-in user, the session's CSRF token and its view (or null).
* ``POST /logout``     end the session (CSRF-checked like every cookie request).
* ``POST /web-pass``   a pass for the web app's own server routes (``web_pass.py``), CSRF-checked.
* ``GET  /web-pass``   whose pass ``X-Web-Pass`` is, while it is live (the pass is the credential).

The session cookie is httpOnly, Secure (but on plain http on this machine) and SameSite; nothing the browser can
read holds a token.
"""

from __future__ import annotations

from urllib.parse import urlencode, urlparse

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse, RedirectResponse
from naas_abi.apps.nexus.apps.api.app.core.config import settings
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from naas_abi.apps.nexus.apps.api.app.services.apps import links
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    to_signed_in_user,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.secondary.postgres import (
    AuthSecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.oidc import runtime, sign_in_log
from naas_abi.apps.nexus.apps.api.app.services.oidc.service import (
    OidcLoginError,
    csrf_token,
)
from naas_abi.apps.nexus.apps.api.app.services.oidc.web_pass import (
    MAX_PASS_LENGTH,
    WEB_PASS_HEADER,
    mint_web_pass,
    read_web_pass,
)
from naas_abi.apps.nexus.apps.api.app.services.view_as import runtime as view_as_runtime
from naas_abi.apps.nexus.apps.api.app.services.view_as.views import view_json
from naas_abi_core import logger
from naas_abi_core.services.identity.IdentityPorts import ProviderUnavailableError
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter()

BINDING_COOKIE = "nexus_oidc_binding"
_BINDING_PATH = f"{settings.api_prefix}/auth/oidc"


class RouteRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)


def _frontend(path: str, **query: str) -> str:
    base = settings.frontend_url.rstrip("/")
    return f"{base}{path}" + (f"?{urlencode(query)}" if query else "")


_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _secure_cookies() -> bool:
    """Secure, except for a deployment served over plain http on this machine
    (``abi dev``): a browser may keep a Secure cookie on http://localhost, but
    Safari, scripts and proxies do not, and the sign-in would end in
    ``browser_mismatch``. Anything else is Secure."""
    url = urlparse(settings.frontend_url)
    return not (url.scheme == "http" and url.hostname in _LOCAL_HOSTS)


def _cookie_options() -> dict:
    return {
        "httponly": True,
        "secure": _secure_cookies(),
        "samesite": settings.oidc_cookie_samesite,
    }


@router.get("/providers")
async def list_providers() -> dict:
    try:
        providers, default = await runtime.RUNTIME.identity.providers()
    except ProviderUnavailableError:
        return {"providers": [], "default_provider": None}
    return {
        "providers": [{"name": p.name, "display_name": p.display_name} for p in providers],
        "default_provider": default,
    }


@router.post("/route")
async def route_email(payload: RouteRequest, db: AsyncSession = Depends(get_db)) -> dict:
    try:
        provider = await runtime.RUNTIME.service(db).route(payload.email)
    except ProviderUnavailableError:
        provider = None
    return {"provider": provider}


@router.get("/login")
async def login(
    provider: str | None = Query(default=None, max_length=32),
    email: str | None = Query(default=None, max_length=320),
    next: str | None = Query(default=None, max_length=2048),  # noqa: A002 - the web app's name
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    try:
        started = await runtime.RUNTIME.service(db).begin(
            provider=provider, email=email, next_path=next
        )
    except OidcLoginError as exc:
        return RedirectResponse(_frontend("/auth/login", sso_error=exc.code), status_code=302)
    response = RedirectResponse(started.authorization_url, status_code=302)
    response.set_cookie(
        BINDING_COOKIE,
        started.binding,
        max_age=600,
        path=_BINDING_PATH,
        # Lax at least: it must come back on the provider's top-level redirect.
        **{**_cookie_options(), "samesite": "lax"},
    )
    return response


@router.get("/callback")
async def callback(
    request: Request,
    code: str | None = Query(default=None, max_length=4096),
    state: str | None = Query(default=None, max_length=512),
    error: str | None = Query(default=None, max_length=256),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    if error or not code or not state:
        response = RedirectResponse(
            _frontend("/auth/login", sso_error=error or "sign_in_failed"), status_code=302
        )
        response.delete_cookie(BINDING_COOKIE, path=_BINDING_PATH)
        return response
    try:
        signed_in = await runtime.RUNTIME.service(db).complete(
            code=code,
            state=state,
            binding=request.cookies.get(BINDING_COOKIE),
            user_agent=request.headers.get("user-agent"),
        )
    except OidcLoginError as exc:
        if not exc.recorded:
            # A refusal of Nexus's own; the identity service records the rest (#1941).
            sign_in_log.record(
                sign_in_log.sign_in_refused(exc.provider, exc.code, user_id=exc.user_id)
            )
        response = RedirectResponse(_frontend("/auth/login", sso_error=exc.code), status_code=302)
        response.delete_cookie(BINDING_COOKIE, path=_BINDING_PATH)
        return response
    # The code exchange is the identity service's identity:SignIn; the session Nexus
    # opened after it is this one fact (#2136).
    sign_in_log.record(sign_in_log.session_opened(signed_in.provider, signed_in.user_id))
    response = RedirectResponse(
        _frontend("/auth/callback", next=signed_in.next_path), status_code=302
    )
    response.delete_cookie(BINDING_COOKIE, path=_BINDING_PATH)
    response.set_cookie(
        settings.oidc_session_cookie,
        signed_in.session_secret,
        max_age=settings.oidc_session_max_age_hours * 3600,
        path="/",
        **_cookie_options(),
    )
    return response


@router.get("/session")
async def get_session(request: Request, db: AsyncSession = Depends(get_db)) -> dict:
    """The cookie session's user and CSRF token. The web app keeps the token in
    memory and sends it as ``X-CSRF-Token`` on every request that changes state."""
    unavailable = runtime.refresh_unavailable(request)
    if unavailable is not None:
        raise unavailable
    session = getattr(request.state, "nexus_session", None)
    secret = runtime.session_secret(request.headers)
    if session is None or secret is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not signed in")
    record = await AuthSecondaryAdapterPostgres(db=db).get_user_by_id(session.user_id)
    if record is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not signed in")
    view = getattr(request.state, "nexus_view", None)
    return {
        "user": (await to_signed_in_user(record)).model_dump(mode="json"),
        "csrf_token": csrf_token(secret),
        "provider": session.provider,
        "refresh_at": session.refresh_at.isoformat(),
        # The view this session runs (services/view_as), or null. The user above is
        # still the viewer's: the web app shows the person from the other routes.
        "view": view_json(view) if view is not None else None,
    }


@router.post("/web-pass")
async def create_web_pass(request: Request) -> dict:
    """A pass for the web app's server routes, for the session cookie's user, ending
    no later than the session. The web app keeps it in an httpOnly cookie of its own
    host (``web_pass.py``)."""
    if getattr(request.state, "nexus_csrf_failed", False):
        raise HTTPException(status_code=403, detail="CSRF token missing or invalid")
    unavailable = runtime.refresh_unavailable(request)
    if unavailable is not None:
        raise unavailable
    session = getattr(request.state, "nexus_session", None)
    if session is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not signed in")
    try:
        value, expires_in = await mint_web_pass(
            session.user_id, not_after=getattr(session, "expires_at", None)
        )
    except ValueError as exc:  # the session ends within the second
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Not signed in"
        ) from exc
    except links.LinkLimitReached as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except links.LinksUnavailable as exc:
        raise HTTPException(status_code=503, detail="Web passes are unavailable") from exc
    return {"web_pass": value, "expires_in": expires_in}


@router.get("/web-pass")
async def check_web_pass(
    web_pass: str | None = Header(default=None, alias=WEB_PASS_HEADER, max_length=MAX_PASS_LENGTH),
) -> dict:
    """Whose pass this is and how long it lasts; 401 for anything but a live pass."""
    found = await read_web_pass(web_pass)
    if found is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not signed in")
    user_id, expires_in = found
    return {"user_id": user_id, "expires_in": expires_in}


async def _end_remote_app_grants(user_id: str) -> None:
    """A remote app's grant and a web pass end with the sign-out, on every device;
    the sign-out itself never fails for them."""
    try:
        await links.arevoke_remote_app_links(user_id)
    except Exception as exc:  # noqa: BLE001 - the session is ended anyway
        logger.warning(f"Remote app grants of user {user_id} were not ended at logout: {exc}")
    try:
        await links.arevoke_web_passes(user_id)
    except Exception as exc:  # noqa: BLE001 - the session is ended anyway
        logger.warning(f"Web passes of user {user_id} were not ended at logout: {exc}")


async def _push_endpoint(request: Request) -> str | None:
    """The push endpoint the browser names in the logout body (``{"push_endpoint"}``),
    if any: the body is optional, and a bad one is ignored."""
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001 - no body, or not JSON
        return None
    endpoint = body.get("push_endpoint") if isinstance(body, dict) else None
    return endpoint if isinstance(endpoint, str) else None


@router.post("/logout")
async def logout(request: Request, db: AsyncSession = Depends(get_db)) -> JSONResponse:
    if getattr(request.state, "nexus_csrf_failed", False):
        raise HTTPException(status_code=403, detail="CSRF token missing or invalid")
    session = getattr(request.state, "nexus_session", None)
    if session is not None:
        # This browser stops getting the pushes of the person signing out. The browser
        # sends the logout at once and does not wait for this (never raises).
        endpoint = await _push_endpoint(request)
        if endpoint:
            from naas_abi.apps.nexus.apps.api.app.services.notifications import (
                runtime as notifications_runtime,
            )

            await notifications_runtime.release_device_at_sign_out(
                request, session.user_id, endpoint
            )
        # The sign-out ends the session's view with it (recorded as "sign-out").
        await view_as_runtime.end_on_sign_out(session)
    end_session_url = await runtime.RUNTIME.service(db).logout(
        runtime.session_secret(request.headers),
        post_logout_redirect_uri=_frontend("/auth/login"),
    )
    if session is not None:
        await _end_remote_app_grants(session.user_id)
        # Best effort and off the request's path (#1941): the sign-out stands.
        sign_in_log.record(
            sign_in_log.signed_out(
                session.provider, getattr(session, "principal_id", None) or session.user_id
            )
        )
    response = JSONResponse({"status": "logged out", "end_session_url": end_session_url})
    response.delete_cookie(settings.oidc_session_cookie, path="/", **_cookie_options())
    return response

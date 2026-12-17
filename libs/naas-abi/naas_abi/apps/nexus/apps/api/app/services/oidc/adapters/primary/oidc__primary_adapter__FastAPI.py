"""``/api/auth/oidc``: sign-in through the engine's identity providers.

* ``GET  /providers``  the providers a login page offers (public).
* ``POST /route``      the provider an email goes to (public, limited per client address).
* ``GET  /login``      start a sign-in: 302 to the provider, with a browser-binding cookie
                       (public, limited per client address with ``/route``).
* ``GET  /callback``   the provider's redirect: the session cookie, then 302 to the web app.
* ``GET  /session``    the signed-in user, the session's CSRF token and its view (or null).
* ``POST /logout``     end the verified session (CSRF-checked; 403 for a cookie that names none).
* ``POST /web-pass``   a pass for the web app's own server routes (``web_pass.py``), CSRF-checked.
* ``GET  /web-pass``   whose pass ``X-Web-Pass`` is, while it is live (the pass is the credential).

The session cookie is ``__Host-nexus_session``: httpOnly, Secure, Path=/, no Domain, SameSite (on plain http on
this machine, ``nexus_session``, not Secure); nothing the browser can read holds a token.
"""

from __future__ import annotations

from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse, RedirectResponse
from naas_abi.apps.nexus.apps.api.app.core.config import settings
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from naas_abi.apps.nexus.apps.api.app.services import usage_limits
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
    csrf_matches,
    csrf_token,
    digest,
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

# ``__Host-`` cookies have Path=/: the binding cookie too (#904 A3).
_COOKIE_PATH = "/"
# Where the binding cookie lived before (bare name): cleared, or over plain http,
# where the name stays, a sign-in begun before the upgrade leaves two.
_OLD_BINDING_PATH = f"{settings.api_prefix}/auth/oidc"


class RouteRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)


def _frontend(path: str, **query: str) -> str:
    base = settings.frontend_url.rstrip("/")
    return f"{base}{path}" + (f"?{urlencode(query)}" if query else "")


def _cookie_options() -> dict:
    return {
        "httponly": True,
        "secure": runtime.secure_cookies(),
        "samesite": settings.oidc_cookie_samesite,
    }


def _binding_options() -> dict:
    # Lax at least: it must come back on the provider's top-level redirect.
    return {**_cookie_options(), "samesite": "lax"}


def _drop_binding(response: Response) -> None:
    """Clear the binding cookie, with the attributes it was set with: a browser
    ignores a ``__Host-`` cookie (even an expired one) that is not Secure."""
    response.delete_cookie(runtime.binding_cookie_name(), path=_COOKIE_PATH, **_binding_options())
    _drop_old_binding(response)


def _drop_old_binding(response: Response) -> None:
    response.delete_cookie(runtime.BINDING_COOKIE, path=_OLD_BINDING_PATH, **_binding_options())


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
async def route_email(
    payload: RouteRequest, request: Request, db: AsyncSession = Depends(get_db)
) -> dict:
    # Public: limited per client address, with /login (#904, An6).
    await usage_limits.sign_in(usage_limits.client_address(request))
    try:
        provider = await runtime.RUNTIME.service(db).route(payload.email)
    except ProviderUnavailableError:
        provider = None
    return {"provider": provider}


@router.get("/login")
async def login(
    request: Request,
    provider: str | None = Query(default=None, max_length=32),
    email: str | None = Query(default=None, max_length=320),
    next: str | None = Query(default=None, max_length=2048),  # noqa: A002 - the web app's name
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    # Public, and it writes a row and asks the engine: limited per client address
    # (#904, An6). A browser is sent back to the login page, which says why.
    try:
        await usage_limits.sign_in(usage_limits.client_address(request))
    except HTTPException as exc:
        if exc.status_code != status.HTTP_429_TOO_MANY_REQUESTS:
            raise
        response = RedirectResponse(
            _frontend("/auth/login", sso_error="too_many_attempts"), status_code=302
        )
        response.headers.update(exc.headers or {})
        return response
    try:
        started = await runtime.RUNTIME.service(db).begin(
            provider=provider, email=email, next_path=next
        )
    except OidcLoginError as exc:
        return RedirectResponse(_frontend("/auth/login", sso_error=exc.code), status_code=302)
    response = RedirectResponse(started.authorization_url, status_code=302)
    _drop_old_binding(response)
    response.set_cookie(
        runtime.binding_cookie_name(),
        started.binding,
        max_age=600,
        path=_COOKIE_PATH,
        **_binding_options(),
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
        _drop_binding(response)
        return response
    try:
        signed_in = await runtime.RUNTIME.service(db).complete(
            code=code,
            state=state,
            binding=_one_cookie(request, runtime.binding_cookie_name()),
            user_agent=request.headers.get("user-agent"),
        )
    except OidcLoginError as exc:
        if not exc.recorded:
            # A refusal of Nexus's own; the identity service records the rest (#1941).
            sign_in_log.record(
                sign_in_log.sign_in_refused(exc.provider, exc.code, user_id=exc.user_id)
            )
        response = RedirectResponse(_frontend("/auth/login", sso_error=exc.code), status_code=302)
        _drop_binding(response)
        return response
    # Recorded by the identity service's code exchange (identity:SignIn), not here.
    response = RedirectResponse(
        _frontend("/auth/callback", next=signed_in.next_path), status_code=302
    )
    _drop_binding(response)
    if runtime.session_cookie_name() != settings.oidc_session_cookie:
        # The cookie of before the ``__Host-`` rename (#904 A3) is read no more.
        response.delete_cookie(settings.oidc_session_cookie, path=_COOKIE_PATH, **_cookie_options())
    response.set_cookie(
        runtime.session_cookie_name(),
        signed_in.session_secret,
        max_age=settings.oidc_session_max_age_hours * 3600,
        path=_COOKIE_PATH,
        **_cookie_options(),
    )
    return response


@router.get("/session")
async def get_session(
    request: Request, response: Response, db: AsyncSession = Depends(get_db)
) -> dict:
    """The cookie session's user and CSRF token. The web app keeps the token in
    memory and sends it as ``X-CSRF-Token`` on every request that changes state.
    Never stored by a cache (#904 An1)."""
    response.headers["Cache-Control"] = "no-store"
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
    """An app's grant (a remote or a bundled app's) and a web pass end with the
    sign-out, on every device; the sign-out itself never fails for them."""
    try:
        await links.arevoke_app_links(user_id)
    except Exception as exc:  # noqa: BLE001 - the session is ended anyway
        logger.warning(f"App grants of user {user_id} were not ended at logout: {exc}")
    try:
        await links.arevoke_web_passes(user_id)
    except Exception as exc:  # noqa: BLE001 - the session is ended anyway
        logger.warning(f"Web passes of user {user_id} were not ended at logout: {exc}")


@router.post("/logout")
async def logout(request: Request, db: AsyncSession = Depends(get_db)) -> JSONResponse:
    """End the session the request verified (``request.state.nexus_session``: its
    cookie and its CSRF token), never from a cookie's raw value alone: a form another
    page posts (a navigation, no CSRF token) cannot sign the user out (#904 A4).

    A cookie whose session was not verified (its refresh is due and the provider
    cannot be reached, a lookup failed) is ended too when the request carries that
    cookie's CSRF token, which no other page can make: otherwise the web app shows
    the person signed out while the cookie signs the next one in once the provider
    is back. Without that token, a 403."""
    if getattr(request.state, "nexus_csrf_failed", False):
        raise HTTPException(status_code=403, detail="CSRF token missing or invalid")
    session = getattr(request.state, "nexus_session", None)
    if session is not None:
        session_id = session.id
    else:
        secret = runtime.session_secret(request.headers)
        if secret is None:
            return _signed_out(None)
        if not csrf_matches(secret, request.headers.get(runtime.CSRF_HEADER)):
            raise HTTPException(status_code=403, detail="CSRF token missing or invalid")
        session_id = digest(secret)
    # The sign-out ends the session's view with it (recorded as "sign-out").
    await view_as_runtime.end_on_sign_out(session_id)
    ended = await runtime.RUNTIME.service(db).logout(
        session_id, post_logout_redirect_uri=_frontend("/auth/login")
    )
    if ended is not None:
        await _end_remote_app_grants(ended.user_id)
        # Best effort and off the request's path (#1941): the sign-out stands.
        sign_in_log.record(
            sign_in_log.signed_out(ended.provider, ended.principal_id or ended.user_id)
        )
    return _signed_out(ended.end_session_url if ended is not None else None)


def _signed_out(end_session_url: str | None) -> JSONResponse:
    response = JSONResponse({"status": "logged out", "end_session_url": end_session_url})
    response.delete_cookie(runtime.session_cookie_name(), path=_COOKIE_PATH, **_cookie_options())
    return response


def _one_cookie(request: Request, name: str) -> str | None:
    """The value of the one cookie ``name`` of the request, None for none or several."""
    values = [
        v for raw in request.headers.getlist("cookie") for v in runtime.cookie_values(raw, name)
    ]
    return values[0] if len(values) == 1 and values[0] else None

"""The provider's public pages and endpoints, as an ASGI application.

Nexus serves it at the issuer URL (``https://<host>/idp``) over NATS, on a
dedicated route that carries no other credential than this module's own cookies:

* ``/.well-known/openid-configuration`` and ``/jwks.json``: discovery and keys;
* ``/authorize``: starts a sign-in, or finishes it at once when the browser holds
  the provider's own session; the login pages are ``/login/...``. A valid
  ``login_hint`` (the address the relying party already asked for) is mailed a
  code at once, and the browser is sent (303) to ``GET /login/code``, so the
  address is typed once and a reload sends no other code;
* ``/token``, ``/revoke``, ``/userinfo``, ``/logout``.

Every response says ``no-store``, sets a strict Content-Security-Policy, and no
page loads a script. Three cookies, all ``HttpOnly``, ``SameSite=Lax`` and
limited to the issuer's path: ``abi_idp_login`` names the authorization request
being signed in, ``abi_idp_session`` the provider's own session, and
``abi_idp_device`` a browser that signed in before (``device_days``), which the
budgets every browser of an address shares never refuse.

**Who the client is.** The app is served over NATS; the app host hands it the
caller discovery verified (``scope["abi"]``). Only Nexus's trusted route, the
service account ``api`` acting for nobody, says where a browser is
(``x-abi-client-ip``, from the connection as uvicorn resolved it). Any other
caller is its own client, ``principal:<id>``, whatever header it sends; outside
an app host (a test server), the connection's peer.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
from collections.abc import Mapping
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from authlib.oauth2.rfc6749 import OAuth2Error
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from naas_abi_idp import pages
from naas_abi_idp.oidc import (
    CLAIMS,
    SCOPES,
    TOKEN_AUTH_METHODS,
    HttpRequest,
    HttpResult,
    IdPAuthorizationServer,
    _KeySet,
    allow_local_issuer,
)
from naas_abi_idp.ports import IdPError, InvalidCode, RateLimited
from naas_abi_idp.service import IdPService, normalize_email

log = logging.getLogger(__name__)

LOGIN_COOKIE = "abi_idp_login"
SESSION_COOKIE = "abi_idp_session"
DEVICE_COOKIE = "abi_idp_device"
# The one caller whose word on the client's address counts: Nexus's route.
TRUSTED_ROUTE_ACCOUNT = "api"
MAX_FORM_BYTES = 64 * 1024
# What a sign-in page may load: nothing but its own styles inline and the logo.
BASE_CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; img-src 'self' https: data:; "
    "base-uri 'none'; frame-ancestors 'none'"
)


class IdPWeb:
    def __init__(self, service: IdPService) -> None:
        self.service = service
        self.config = service.configuration
        self.server = IdPAuthorizationServer(service)
        allow_local_issuer(self.config.issuer)
        parts = urlsplit(self.config.issuer)
        self.secure = parts.scheme == "https"
        self.cookie_path = parts.path or "/"

    # -- the application ----------------------------------------------------------

    def app(self) -> Starlette:
        routes = [
            Route("/.well-known/openid-configuration", self.discovery, methods=["GET"]),
            Route("/jwks.json", self.jwks, methods=["GET"]),
            Route("/authorize", self.authorize, methods=["GET"]),
            Route("/login", self.login_page, methods=["GET"]),
            Route("/login/email", self.login_email, methods=["POST"]),
            Route("/login/code", self.login_code, methods=["GET", "POST"]),
            Route("/login/password", self.login_password, methods=["GET", "POST"]),
            Route("/token", self.token, methods=["POST"]),
            Route("/revoke", self.revoke, methods=["POST"]),
            Route("/userinfo", self.userinfo, methods=["GET", "POST"]),
            Route("/logout", self.logout, methods=["GET", "POST"]),
            Route("/healthz", self.health, methods=["GET"]),
        ]
        return Starlette(routes=routes)

    # -- discovery ------------------------------------------------------------------

    async def discovery(self, request: Request) -> Response:
        issuer = self.config.issuer
        document = {
            "issuer": issuer,
            "authorization_endpoint": f"{issuer}/authorize",
            "token_endpoint": f"{issuer}/token",
            "userinfo_endpoint": f"{issuer}/userinfo",
            "jwks_uri": f"{issuer}/jwks.json",
            "revocation_endpoint": f"{issuer}/revoke",
            "end_session_endpoint": f"{issuer}/logout",
            "response_types_supported": ["code"],
            "response_modes_supported": ["query"],
            "grant_types_supported": [
                "authorization_code",
                "refresh_token",
                "client_credentials",
            ],
            "subject_types_supported": ["public"],
            "id_token_signing_alg_values_supported": ["ES256"],
            "scopes_supported": list(SCOPES),
            "claims_supported": list(CLAIMS),
            "token_endpoint_auth_methods_supported": TOKEN_AUTH_METHODS,
            "revocation_endpoint_auth_methods_supported": TOKEN_AUTH_METHODS,
            "code_challenge_methods_supported": ["S256"],
            "prompt_values_supported": ["none", "login"],
            "authorization_response_iss_parameter_supported": True,
        }
        return self._json(document, cache="public, max-age=300")

    async def jwks(self, request: Request) -> Response:
        keys = await run_in_threadpool(self.service.keys.jwks)
        return self._json(keys, cache="public, max-age=300")

    async def health(self, request: Request) -> Response:
        return Response("ok", media_type="text/plain", headers=self._headers())

    # -- authorization --------------------------------------------------------------

    async def authorize(self, request: Request) -> Response:
        return await run_in_threadpool(self._authorize, _Context.of(request, self))

    def _authorize(self, ctx: _Context) -> Response:
        items = ctx.query_items
        params = dict(items)
        if len(params) != len(items):
            return self._page(
                400,
                pages.message_page(
                    self.config.branding, "Invalid request", "A parameter was repeated."
                ),
            )
        session = self.service.get_session(ctx.cookies.get(SESSION_COOKIE))
        prompt = params.get("prompt", "").split()
        hint = _login_hint(params)
        device: str | None = None
        if session is not None:
            # A live session proves the browser signed in as its user: it is
            # known to that address, even if it is not used for this request
            # (a browser signed in before abi_idp_device existed, for one).
            device = self._remember(ctx.device, session[1].email)
            ctx.device = device or ctx.device
        if session is not None:
            max_age = params.get("max_age", "")
            now = self.service.clock()
            too_old = max_age.isdigit() and now - session[0].auth_time > int(max_age)
            # The application asks for another address than the session's: never
            # sign the browser in as someone else, as prompt=login.
            email = (session[1].email or "").strip().lower()
            other = hint is not None and bool(email) and email != hint
            if "login" in prompt or too_old or other:
                session = None
        oauth = self.server.create_oauth2_request(
            HttpRequest("GET", f"{self.config.issuer}/authorize", query=params)
        )
        user = session[1] if session is not None else None
        try:
            grant = self.server.get_consent_grant(request=oauth, end_user=user)
        except OAuth2Error as error:
            return self._oauth_error(oauth, error)
        if session is None:
            try:
                self.service.start_authorization(ctx.client_ip)
            except RateLimited as busy:
                return self._limited(
                    busy, self.config.branding_for(hint), self._form_origins(params)
                )
            rid, csrf = self.service.save_auth_request(params)
            # Another site's link mails nothing: its GET shows the filled form.
            cross_site = ctx.sec_fetch_site == "cross-site"
            if hint is not None and "none" not in prompt and not cross_site:
                # The address is known: mail the code now, then show the code
                # page by a redirect, so a reload of it sends nothing.
                limited = self._send_code(
                    hint, ctx.client_ip, params, requester=rid, device=ctx.device
                )
                response = (
                    limited
                    if limited is not None
                    else Response(
                        status_code=303,
                        headers={
                            **self._headers(),
                            "Location": f"{self.config.issuer}/login/code",
                        },
                    )
                )
            else:
                filled = hint if hint is not None and cross_site else ""
                response = self._email_page(params, csrf, email=filled)
            self._set_cookie(
                response, LOGIN_COOKIE, rid, self.config.authorization_request_seconds
            )
            self._keep_device(response, device)
            return response
        assert user is not None
        oauth.auth_time, oauth.amr = session[0].auth_time, list(session[0].amr)
        result = self.server.create_authorization_response(
            request=oauth, grant_user=user, grant=grant
        )
        response = self._result(result)
        self._keep_device(response, device)
        return response

    def _remember(self, device: str | None, email: str) -> str | None:
        """``remember_device``, or None when it fails: a known browser is a
        convenience, never a reason to fail a sign-in."""
        try:
            return self.service.remember_device(device, email)
        except Exception:
            log.debug("Could not remember the browser", exc_info=True)
            return None

    def _keep_device(self, response: Response, device: str | None) -> None:
        if device:
            self._set_cookie(
                response, DEVICE_COOKIE, device, self.config.device_days * 86400
            )

    # -- the login pages ---------------------------------------------------------------

    async def login_page(self, request: Request) -> Response:
        return await run_in_threadpool(self._login_page, _Context.of(request, self))

    def _login_page(self, ctx: _Context) -> Response:
        pending = self.service.get_auth_request(ctx.cookies.get(LOGIN_COOKIE))
        if pending is None:
            return self._expired()
        params, csrf = pending
        return self._email_page(params, csrf, email=_login_hint(params) or "")

    def _email_page(
        self, params: Mapping[str, str], csrf: str, *, email: str = ""
    ) -> Response:
        return self._page(
            200,
            pages.email_page(
                self.config.branding,
                action=f"{self.config.issuer}/login/email",
                csrf=csrf,
                email=email,
                password_action=self._password_url(),
            ),
            form_origins=self._form_origins(params),
        )

    def _send_code(
        self,
        email: str,
        client_ip: str | None,
        params: Mapping[str, str],
        *,
        requester: str | None,
        device: str | None = None,
    ) -> Response | None:
        """Mail a sign-in code to ``email``, for the pending sign-in
        ``requester``: the "Too many attempts" page when a limit is reached, else
        None, whether or not anything was sent (the page that follows says the
        same for every address). The address is never logged."""
        try:
            self.service.request_code(
                email, client_ip, requester=requester, device=device
            )
        except RateLimited as limited:
            return self._limited(
                limited, self.config.branding_for(email), self._form_origins(params)
            )
        except IdPError:
            # An address that is not one, or one that cannot be mailed: the page
            # says what it says for every address.
            log.info("Sign-in code not sent (invalid address)")
        except Exception:
            log.exception("Could not send a sign-in code")
        return None

    async def login_email(self, request: Request) -> Response:
        ctx = await _Context.read(request, self)
        return await run_in_threadpool(self._login_email, ctx)

    def _login_email(self, ctx: _Context) -> Response:
        pending = self._pending(ctx)
        if isinstance(pending, Response):
            return pending
        params, csrf = pending
        email = ctx.form.get("email", "")
        limited = self._send_code(
            email,
            ctx.client_ip,
            params,
            requester=ctx.cookies.get(LOGIN_COOKIE),
            device=ctx.device,
        )
        if limited is not None:
            return limited
        return self._code_page(params, csrf, email)

    def _code_page(
        self,
        params: Mapping[str, str],
        csrf: str,
        email: str,
        *,
        error: str | None = None,
        status: int = 200,
    ) -> Response:
        return self._page(
            status,
            pages.code_page(
                self.config.branding_for(email),
                action=f"{self.config.issuer}/login/code",
                again_action=f"{self.config.issuer}/login",
                csrf=csrf,
                email=email.strip().lower()[:254],
                error=error,
                code_length=self.config.code_length,
                mailbox_url=self.config.mailbox_url,
            ),
            form_origins=self._form_origins(params),
        )

    async def login_code(self, request: Request) -> Response:
        ctx = await _Context.read(request, self)
        return await run_in_threadpool(self._login_code, ctx)

    def _login_code(self, ctx: _Context) -> Response:
        if ctx.method == "GET":
            return self._hinted_code_page(ctx)
        pending = self._pending(ctx)
        if isinstance(pending, Response):
            return pending
        params, csrf = pending
        email = ctx.form.get("email", "")
        try:
            user = self.service.verify_code(
                email,
                ctx.form.get("code", ""),
                ctx.client_ip,
                requester=ctx.cookies.get(LOGIN_COOKIE),
                device=ctx.device,
            )
        except RateLimited as limited:
            return self._limited(
                limited, self.config.branding_for(email), self._form_origins(params)
            )
        except InvalidCode:
            return self._code_page(
                params,
                csrf,
                email,
                error="That code is not valid, or it has expired.",
                status=400,
            )
        return self._complete(ctx, params, user, ["otp"])

    def _hinted_code_page(self, ctx: _Context) -> Response:
        """Where ``/authorize`` sends the browser once it mailed the hinted
        address a code: the code page for that address. It sends nothing itself."""
        pending = self.service.get_auth_request(ctx.cookies.get(LOGIN_COOKIE))
        if pending is None:
            return self._expired()
        params, csrf = pending
        hint = _login_hint(params)
        if hint is None:
            return self._email_page(params, csrf)
        return self._code_page(params, csrf, hint)

    async def login_password(self, request: Request) -> Response:
        ctx = await _Context.read(request, self)
        return await run_in_threadpool(self._login_password, ctx)

    def _login_password(self, ctx: _Context) -> Response:
        if not self.config.password_login_enabled:
            return self._page(
                404,
                pages.message_page(
                    self.config.branding, "Not found", "Password sign-in is off."
                ),
            )
        pending = self._pending(ctx, check_csrf=ctx.method == "POST")
        if isinstance(pending, Response):
            return pending
        params, csrf = pending
        if ctx.method == "GET":
            email = _login_hint(params) or ""
        else:
            email = ctx.form.get("email", "")
        branding = self.config.branding_for(email)
        origins = self._form_origins(params)

        def form(error: str | None = None, status: int = 200) -> Response:
            return self._page(
                status,
                pages.password_page(
                    branding,
                    action=f"{self.config.issuer}/login/password",
                    email_action=f"{self.config.issuer}/login",
                    csrf=csrf,
                    email=email.strip().lower()[:254],
                    error=error,
                ),
                form_origins=origins,
            )

        if ctx.method == "GET":
            return form()
        try:
            user = self.service.verify_password(
                email, ctx.form.get("password", ""), ctx.client_ip, device=ctx.device
            )
        except RateLimited as limited:
            return self._limited(limited, branding, origins)
        except InvalidCode:
            return form("Incorrect email or password.", 400)
        return self._complete(ctx, params, user, ["pwd"])

    def _complete(
        self, ctx: _Context, params: dict[str, str], user: Any, amr: list[str]
    ) -> Response:
        """The user is signed in: finish the authorization request that was
        waiting, and keep the provider's own session."""
        oauth = self.server.create_oauth2_request(
            HttpRequest("GET", f"{self.config.issuer}/authorize", query=params)
        )
        try:
            grant = self.server.get_consent_grant(request=oauth, end_user=user)
        except OAuth2Error as error:
            return self._oauth_error(oauth, error)
        cookie, session = self.service.create_session(user, amr)
        oauth.auth_time, oauth.amr = session.auth_time, list(amr)
        result = self.server.create_authorization_response(
            request=oauth, grant_user=user, grant=grant
        )
        self.service.drop_auth_request(ctx.cookies.get(LOGIN_COOKIE))
        response = self._result(result)
        self._set_cookie(
            response, SESSION_COOKIE, cookie, self.config.session_hours * 3600
        )
        self._clear_cookie(response, LOGIN_COOKIE)
        self._keep_device(response, self._remember(ctx.device, user.email))
        return response

    def _pending(
        self, ctx: _Context, *, check_csrf: bool = True
    ) -> tuple[dict[str, str], str] | Response:
        pending = self.service.get_auth_request(ctx.cookies.get(LOGIN_COOKIE))
        if pending is None:
            return self._expired()
        if check_csrf and not hmac.compare_digest(
            ctx.form.get("csrf", "").encode(), pending[1].encode()
        ):
            return self._page(
                400,
                pages.message_page(
                    self.config.branding,
                    "Sign-in expired",
                    "This page is out of date. Go back to the application and sign in again.",
                ),
            )
        return pending

    # -- tokens --------------------------------------------------------------------------

    async def token(self, request: Request) -> Response:
        ctx = await _Context.read(request, self, strict_form=True)
        if ctx.form_error:
            return self._json(
                {"error": "invalid_request", "error_description": ctx.form_error},
                status=400,
            )
        http = HttpRequest(
            "POST", f"{self.config.issuer}/token", headers=ctx.headers, form=ctx.form
        )
        return await run_in_threadpool(
            self._client_authenticated,
            ctx,
            lambda: self.server.create_token_response(http),
        )

    async def revoke(self, request: Request) -> Response:
        ctx = await _Context.read(request, self, strict_form=True)
        if ctx.form_error:
            return self._json(
                {"error": "invalid_request", "error_description": ctx.form_error},
                status=400,
            )
        http = HttpRequest(
            "POST", f"{self.config.issuer}/revoke", headers=ctx.headers, form=ctx.form
        )
        return await run_in_threadpool(
            self._client_authenticated,
            ctx,
            lambda: self.server.create_endpoint_response("revocation", http),
        )

    def _client_authenticated(self, ctx: _Context, work: Any) -> Response:
        """Run a request that authenticates a client, within the client's budget
        of failed authentications (``rate_limit_client_auth_failures``): past
        it, 429 before any secret is checked."""
        try:
            self.service.check_client_authentication(ctx.client_ip)
        except RateLimited as limited:
            response = self._json(
                {
                    "error": "invalid_client",
                    "error_description": "Too many failed client authentications.",
                },
                status=429,
            )
            response.headers["Retry-After"] = str(limited.retry_after)
            return response
        result: HttpResult = work()
        if result.status in (400, 401) and _error_of(result) == "invalid_client":
            self.service.client_authentication_failed(ctx.client_ip)
        return self._result(result)

    async def userinfo(self, request: Request) -> Response:
        header = request.headers.get("authorization", "")
        scheme, _, token = header.partition(" ")
        if scheme.lower() != "bearer" or not token:
            return self._unauthorized()
        return await run_in_threadpool(self._userinfo, token.strip())

    def _userinfo(self, token: str) -> Response:
        claims = self.server.verify_access_token(token)
        if claims is None or claims.get("sub") == claims.get("client_id"):
            return self._unauthorized()
        try:
            user = self.service.get_user(claims["sub"])
        except IdPError:
            return self._unauthorized()
        if user.disabled or "openid" not in claims.get("scope", "").split():
            return self._unauthorized()
        return self._json(self.server.user_claims(user, claims.get("scope", "")))

    def _unauthorized(self) -> Response:
        return Response(
            status_code=401,
            headers={
                **self._headers(),
                "WWW-Authenticate": 'Bearer error="invalid_token"',
            },
        )

    # -- sign out -------------------------------------------------------------------------

    async def logout(self, request: Request) -> Response:
        ctx = await _Context.read(request, self)
        return await run_in_threadpool(self._logout, ctx)

    def _logout(self, ctx: _Context) -> Response:
        """RP-initiated logout. A GET with an ``id_token_hint`` this provider
        signed for the session's user (or with no session left) ends the session
        and goes back to the client's ``post_logout_redirect_uri`` when it is one
        the client registered, exactly. A GET without one ends nothing: it asks,
        and the answer is a POST carrying a token bound to the session cookie,
        which another site cannot read."""
        cookie = ctx.cookies.get(SESSION_COOKIE)
        session = self.service.get_session(cookie)
        if ctx.method == "POST":
            if session is not None:
                assert cookie is not None
                if ctx.form_error or not hmac.compare_digest(
                    ctx.form.get("csrf", "").encode(), _logout_csrf(cookie).encode()
                ):
                    return self._page(
                        400,
                        pages.message_page(
                            self.config.branding,
                            "Sign-out expired",
                            "This page is out of date. Sign out from the application again.",
                        ),
                    )
                self.service.end_session(cookie)
            return self._signed_out()
        hint = self._verified_hint(ctx.query.get("id_token_hint"))
        if session is not None and (hint is None or hint["sub"] != session[1].id):
            assert cookie is not None
            return self._page(
                200,
                pages.logout_page(
                    self.config.branding,
                    action=f"{self.config.issuer}/logout",
                    csrf=_logout_csrf(cookie),
                ),
            )
        if session is not None:
            self.service.end_session(cookie)
        target = self._post_logout_target(ctx.query, hint)
        if target is None:
            return self._signed_out()
        response = Response(
            status_code=302, headers={**self._headers(), "Location": target}
        )
        self._clear_cookie(response, SESSION_COOKIE)
        return response

    def _signed_out(self) -> Response:
        response = self._page(
            200,
            pages.message_page(
                self.config.branding,
                "Signed out",
                "You are signed out. You can close this tab.",
            ),
        )
        self._clear_cookie(response, SESSION_COOKIE)
        return response

    def _post_logout_target(
        self, query: Mapping[str, str], hint: dict[str, str] | None
    ) -> str | None:
        """``post_logout_redirect_uri`` when the client the verified hint names
        registered it, exactly (no prefix, no origin match)."""
        uri = query.get("post_logout_redirect_uri")
        if not uri or hint is None:
            return None
        client = self.service.get_client(hint["aud"])
        if client is None or uri not in client.post_logout_redirect_uris:
            return None
        if state := query.get("state"):
            from authlib.common.urls import add_params_to_uri

            uri = add_params_to_uri(uri, [("state", state)])
        return uri

    def _verified_hint(self, token: str | None) -> dict[str, str] | None:
        """An ID token this provider signed, even an expired one (a hint):
        its ``sub`` and its client (``aud``)."""
        if not token:
            return None
        from authlib.jose import JsonWebToken

        try:
            claims = JsonWebToken(["ES256"]).decode(token, _KeySet(self.service))
        except Exception:  # noqa: BLE001
            return None
        if claims.get("iss") != self.config.issuer:
            return None
        aud = claims.get("aud")
        aud = aud[0] if isinstance(aud, list) and aud else aud
        sub = claims.get("sub")
        if not isinstance(aud, str) or not isinstance(sub, str):
            return None
        return {"aud": aud, "sub": sub}

    # -- responses ---------------------------------------------------------------------------

    def _headers(self, csp: str = BASE_CSP) -> dict[str, str]:
        return {
            "Cache-Control": "no-store",
            "Pragma": "no-cache",
            "Content-Security-Policy": csp,
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer",
        }

    def _json(
        self, data: Any, *, status: int = 200, cache: str | None = None
    ) -> JSONResponse:
        headers = self._headers()
        if cache:
            headers["Cache-Control"] = cache
            headers.pop("Pragma")
        return JSONResponse(data, status_code=status, headers=headers)

    def _page(
        self, status: int, html: str, *, form_origins: list[str] | None = None
    ) -> Response:
        csp = BASE_CSP
        # A browser applies form-action to the redirect after a form post too:
        # the client's own origin must be allowed, or the sign-in ends on a block.
        csp += "; form-action 'self'" + "".join(f" {o}" for o in form_origins or [])
        return Response(
            html, status_code=status, media_type="text/html", headers=self._headers(csp)
        )

    def _result(self, result: HttpResult) -> Response:
        headers: dict[str, str] = {}
        for key, value in result.headers:
            headers[key] = value
        response = Response(result.body, status_code=result.status)
        for key, value in {**self._headers(), **headers}.items():
            response.headers[key] = value
        return response

    def _oauth_error(self, oauth: Any, error: OAuth2Error) -> Response:
        if error.redirect_uri:  # the client and its redirect URI were verified
            return self._result(self.server.handle_error_response(oauth, error))
        return self._page(
            400,
            pages.message_page(
                self.config.branding,
                "Cannot sign in",
                f"The application sent an invalid request ({error.error}).",
            ),
        )

    def _expired(self) -> Response:
        return self._page(
            400,
            pages.message_page(
                self.config.branding,
                "Sign-in expired",
                "Go back to the application and sign in again.",
            ),
        )

    def _limited(
        self, limited: RateLimited, branding: Any, origins: list[str]
    ) -> Response:
        minutes = max(1, (limited.retry_after + 59) // 60)
        response = self._page(
            429,
            pages.message_page(
                branding,
                "Too many attempts",
                f"Try again in {minutes} minute{'s' if minutes > 1 else ''}.",
            ),
            form_origins=origins,
        )
        response.headers["Retry-After"] = str(limited.retry_after)
        return response

    def _set_cookie(
        self, response: Response, name: str, value: str, max_age: int
    ) -> None:
        response.set_cookie(
            name,
            value,
            max_age=int(max_age),
            path=self.cookie_path,
            secure=self.secure,
            httponly=True,
            samesite="lax",
        )

    def _clear_cookie(self, response: Response, name: str) -> None:
        response.delete_cookie(
            name,
            path=self.cookie_path,
            secure=self.secure,
            httponly=True,
            samesite="lax",
        )

    def _password_url(self) -> str | None:
        return (
            f"{self.config.issuer}/login/password"
            if self.config.password_login_enabled
            else None
        )

    def _form_origins(self, params: Mapping[str, str]) -> list[str]:
        client = self.service.get_client(params.get("client_id", ""))
        if client is None:
            return []
        return sorted({o for o in (_origin(u) for u in client.redirect_uris) if o})


class _Context:
    """What a handler needs of a request, read once."""

    def __init__(self, request: Request, web: IdPWeb) -> None:
        self.method = request.method
        self.headers = request.headers  # case-insensitive, as authlib reads them
        self.cookies = dict(request.cookies)
        self.query_items = request.query_params.multi_items()
        self.query = dict(self.query_items)
        self.form: dict[str, str] = {}
        self.form_error: str | None = None
        self.client_ip = _client_of(request, web.config.client_ip_header)
        self.device = self.cookies.get(DEVICE_COOKIE) or None
        self.sec_fetch_site = (
            self.headers.get("sec-fetch-site") or ""
        ).strip().lower() or None

    @classmethod
    def of(cls, request: Request, web: IdPWeb) -> _Context:
        return cls(request, web)

    @classmethod
    async def read(
        cls, request: Request, web: IdPWeb, *, strict_form: bool = False
    ) -> _Context:
        ctx = cls(request, web)
        if request.method != "POST":
            return ctx
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > MAX_FORM_BYTES:
            ctx.form_error = "The request is too large."
            return ctx
        body = await request.body()
        if len(body) > MAX_FORM_BYTES:
            ctx.form_error = "The request is too large."
            return ctx
        kind = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if kind != "application/x-www-form-urlencoded":
            if strict_form or body:
                ctx.form_error = "Send application/x-www-form-urlencoded."
            return ctx
        try:
            items = parse_qsl(
                body.decode("utf-8"), keep_blank_values=True, strict_parsing=bool(body)
            )
        except (UnicodeDecodeError, ValueError):
            ctx.form_error = "The form is malformed."
            return ctx
        ctx.form = dict(items)
        if len(ctx.form) != len(items):
            ctx.form_error = "A parameter was repeated."
        return ctx


def _client_of(request: Request, header: str) -> str:
    """Who the per-client budgets count (see the module docstring): the address
    Nexus's route gives, else the caller itself. Never what a caller claims."""
    caller = request.scope.get("abi")
    if isinstance(caller, Mapping):
        principal = caller.get("principal")
        principal = principal if isinstance(principal, Mapping) else {}
        trusted = (
            principal.get("kind") == "service_account"
            and principal.get("name") == TRUSTED_ROUTE_ACCOUNT
            and not caller.get("user_id")
        )
        if trusted:
            address = (request.headers.get(header) or "").strip()[:64]
            if address:
                return address
        who = principal.get("id") or principal.get("name") or "anonymous"
        acting = caller.get("user_id")
        return f"principal:{who}" + (f":{acting}" if acting else "")
    peer = request.client.host if request.client is not None else ""
    return peer or "anonymous"


def _logout_csrf(session_cookie: str) -> str:
    """The sign-out form's token: bound to the session cookie, which only this
    browser holds (``HttpOnly``), so another site cannot make it."""
    return hmac.new(
        b"abi-idp-logout", session_cookie.encode(), hashlib.sha256
    ).hexdigest()


def _error_of(result: HttpResult) -> str | None:
    try:
        import json

        body = json.loads(result.body or b"{}")
    except ValueError:
        return None
    error = body.get("error") if isinstance(body, dict) else None
    return error if isinstance(error, str) else None


def _login_hint(params: Mapping[str, str]) -> str | None:
    """The address the relying party asked to sign in, normalized; None when
    there is none or it is not an address."""
    try:
        return normalize_email(params.get("login_hint", ""))
    except IdPError:
        return None


def _origin(uri: str) -> str | None:
    parts = urlsplit(uri)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    return f"{parts.scheme}://{parts.netloc}"

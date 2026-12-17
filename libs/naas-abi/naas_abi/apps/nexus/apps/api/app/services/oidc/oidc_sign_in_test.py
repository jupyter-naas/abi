"""Signing in to Nexus through an identity provider, end to end.

Nexus's migrations on SQLite, its request middleware, ``/api/auth`` and
``/api/auth/oidc``, the engine's identity service and IAM, and a provider over
real HTTP: the in-process ``FakeIdP`` always, Zitadel from its pinned native
binary when it is available (``ABI_REQUIRE_ZITADEL=1`` requires it).
"""

from __future__ import annotations

import asyncio
import os
from dataclasses import replace
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import pytest_asyncio
from fastapi import Depends, FastAPI, Response
from naas_abi.apps.nexus.apps.api.app.core import database
from naas_abi.apps.nexus.apps.api.app.core.config import settings
from naas_abi.apps.nexus.apps.api.app.models import (
    AuthSessionModel,
    OrganizationDomainModel,
    OrganizationModel,
    UserModel,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__FastAPI import (  # noqa: E501
    router as auth_router,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_events.middleware import (
    RequestIdentityMiddleware,
)
from naas_abi.apps.nexus.apps.api.app.services.oidc import runtime, sign_in_log
from naas_abi.apps.nexus.apps.api.app.services.oidc.adapters.primary.oidc__primary_adapter__FastAPI import (  # noqa: E501
    router as oidc_router,
)
from naas_abi.apps.nexus.apps.api.app.services.oidc.adapters.secondary.engine import (
    EngineIdentityGateway,
)
from naas_abi.apps.nexus.apps.api.app.services.oidc.adapters.secondary.postgres import (
    OidcSessionSecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.oidc.port import UserConflictError
from naas_abi_core.engine.call_context import as_service_account, current_call_context
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.identity.IdentityPorts import ProviderUnavailableError, SignInError
from naas_abi_core.services.identity.ontologies.modules.IdentityEventOntology import (
    SignIn,
    SignOut,
)
from naas_abi_core.services.identity.tests.fake_idp import FakeIdP
from naas_abi_core.services.identity.tests.identity_contract import (
    bootstrapped_iam,
    identity_service,
    provider_of,
)
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

API = "https://testserver"
WEB = "https://web.test"
CALLBACK = f"{API}/api/auth/oidc/callback"


def datetime_now():
    from naas_abi.apps.nexus.apps.api.app.services.oidc.service import now_naive

    return now_naive()


def _app() -> FastAPI:
    app = FastAPI()
    app.include_router(auth_router, prefix="/api/auth")
    app.include_router(oidc_router, prefix="/api/auth/oidc")
    # The drive profile sync of a profile change (best effort) has no object storage here.
    app.state.object_storage = object()

    @app.get("/api/whoami")
    async def whoami() -> dict:
        ctx = current_call_context()
        user = ctx.on_behalf_of
        return {
            "actor": ctx.principal.id,
            "user": user.id if user else None,
            "groups": sorted(user.groups) if user else [],
        }

    @app.get("/api/uploads/x.svg")
    async def uploaded_svg(user=Depends(get_current_user_required)) -> Response:
        """Stands for a member's upload, served to whoever may read it."""
        return Response("<svg xmlns='http://www.w3.org/2000/svg'/>", media_type="image/svg+xml")

    app.add_middleware(RequestIdentityMiddleware)
    return app


class Recorded:
    """What is recorded of the sign-ins (#1941): the engine identity service's events
    (``emit``) and Nexus's sign-in log (``publish_many``, its batches sent at once)."""

    def __init__(self) -> None:
        self.by_identity: list = []
        self.by_nexus: list = []
        self.log = sign_in_log.SignInLog(lambda: self)

    def emit(self, event) -> None:
        self.by_identity.append(event)

    def publish_many(self, batch) -> None:
        self.by_nexus.extend(batch)

    def nexus(self) -> list:
        self.log.flush()
        return self.by_nexus


class NexusHarness:
    """The fixtures of a sign-in against ``harness``, whose redirect URI is ``CALLBACK``."""

    # The ``provisioning`` setting the provider is configured with.
    provisioning = "none"

    @pytest.fixture
    def extra_providers(self):
        """Providers configured beside ``harness`` (none by default)."""
        return []

    @pytest.fixture
    def recorded(self):
        found = Recorded()
        previous = sign_in_log.configure(found.log)
        yield found
        found.log.close(timeout=0)
        sign_in_log.configure(previous)

    @pytest_asyncio.fixture
    async def nexus(self, harness, extra_providers, tmp_path, monkeypatch, recorded):
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'nexus.db'}")
        monkeypatch.setattr(database, "async_engine", engine)
        monkeypatch.setattr(database, "_is_sqlite", True)
        await database.init_db()
        await database.init_db()  # migrations rerun at every boot
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        monkeypatch.setattr(database, "AsyncSessionLocal", sessions)
        monkeypatch.setattr(settings, "api_url", API)
        monkeypatch.setattr(settings, "frontend_url", WEB)
        monkeypatch.setattr(settings, "oidc_redirect_uri", None)

        iam = bootstrapped_iam()
        provider = replace(provider_of(harness), provisioning=self.provisioning)
        identity = identity_service(harness, iam, providers=[provider, *extra_providers])
        identity.events = recorded
        test_runtime = runtime.OidcRuntime(lambda: identity, lambda: iam)
        test_runtime.principals._cache_seconds = 0
        previous = runtime.configure(test_runtime)
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=_app()), base_url=API, follow_redirects=False
        )
        try:
            yield client, iam, sessions
        finally:
            await client.aclose()
            runtime.configure(previous)
            await engine.dispose()

    async def _sign_in(self, client, harness, user, *, next_path="/workspace/w1", email=None):
        params = {"provider": harness.provider_name, "next": next_path}
        if email is not None:  # typed in the login form: the provider's login_hint
            params["email"] = email
        started = await client.get("/api/auth/oidc/login", params=params)
        assert started.status_code == 302, started.text
        (binding,) = [
            c
            for c in started.headers.get_list("set-cookie")
            if c.startswith(f"{runtime.binding_cookie_name()}=") and "max-age=600" in c.lower()
        ]
        assert "path=/;" in binding.lower() or binding.lower().endswith("path=/")
        callback = harness.sign_in(started.headers["location"], user)
        assert callback.startswith(CALLBACK)
        return await client.get(callback)


class NexusSignInContract(NexusHarness):
    """Every provider's sign-in: subclasses give the ``harness`` fixture."""

    # -- the sign-in ------------------------------------------------------------

    @pytest.mark.asyncio
    async def test_a_user_signs_in_and_becomes_an_iam_principal(self, nexus, harness):
        client, iam, sessions = nexus
        listed = (await client.get("/api/auth/oidc/providers")).json()
        assert harness.provider_name in [p["name"] for p in listed["providers"]]

        user = harness.create_user(f"ada-{os.urandom(3).hex()}@example.com")
        landed = await self._sign_in(client, harness, user)
        assert landed.status_code == 302
        assert landed.headers["location"] == f"{WEB}/auth/callback?next=%2Fworkspace%2Fw1"
        set_cookies = landed.headers.get_list("set-cookie")
        # Host-only, and no sibling subdomain can plant one of this name (#904 A3).
        (cookie,) = [c for c in set_cookies if c.startswith("__Host-nexus_session=")]
        for flag in ("HttpOnly", "Secure", "SameSite=lax", "Path=/"):
            assert flag.lower() in cookie.lower()
        assert "domain=" not in cookie.lower()
        # The binding cookie is cleared with its attributes, or a browser keeps it.
        (dropped,) = [c for c in set_cookies if c.startswith("__Host-nexus_oidc_binding=")]
        assert "max-age=0" in dropped.lower() and "secure" in dropped.lower()

        me = (await client.get("/api/auth/me")).json()
        record = iam.store.find_user(harness.issuer, user.subject)
        assert record is not None and record.status == "active"
        assert me["id"] == record.id  # one Nexus row per (issuer, sub): its principal
        assert me["email"] == user.email
        async with sessions() as db:
            row = (await db.execute(select(UserModel).where(UserModel.id == me["id"]))).scalar_one()
            assert (row.principal_id, row.idp_issuer, row.idp_subject) == (
                record.id,
                harness.issuer,
                user.subject,
            )

        # Every kernel call runs as api on behalf of the principal.
        assert (await client.get("/api/whoami")).json()["user"] == record.id
        assert (await client.get("/api/whoami")).json()["actor"] == "api"
        # Signing in grants nothing: a user holds the roles of its memberships only.
        attached = [a.policy_id for a in iam.store.list_attachments(principal_id=record.id)]
        assert attached == []

    @pytest.mark.asyncio
    async def test_sign_ins_and_outs_are_in_the_event_log_once(self, nexus, harness, recorded):
        """#1941: the identity service records the sign-in, Nexus the sign-out and the
        refusals the identity service never saw; nothing writes ``audit_logs``."""
        from sqlalchemy import text

        client, iam, sessions = nexus
        user = harness.create_user(f"aud-{os.urandom(3).hex()}@example.com")
        await self._sign_in(client, harness, user)
        principal = iam.store.find_user(harness.issuer, user.subject).id
        csrf = (await client.get("/api/auth/oidc/session")).json()["csrf_token"]
        await client.post("/api/auth/oidc/logout", headers={"X-CSRF-Token": csrf})
        started = await client.get(
            "/api/auth/oidc/login", params={"provider": harness.provider_name}
        )
        client.cookies.clear()
        await client.get(harness.sign_in(started.headers["location"], user))  # another browser

        # The sign-in, once: by the identity service's code exchange.
        (signed_in,) = [e for e in recorded.by_identity if isinstance(e, SignIn)]
        assert (signed_in.outcome, signed_in.user_id, signed_in.method) == (
            "signed_in",
            principal,
            "code",
        )
        signed_out, refused = recorded.nexus()
        assert isinstance(signed_out, SignOut)
        assert (signed_out.provider, signed_out.user_id, signed_out.method) == (
            harness.provider_name,
            principal,
            "session",
        )
        assert isinstance(refused, SignIn)
        assert (refused.provider, refused.outcome, refused.reason, refused.method) == (
            harness.provider_name,
            "failed",
            "browser_mismatch",
            "code",
        )
        # Stamped in their request: the sign-out names its person as the actor.
        assert signed_out.actor_user_id == principal
        assert signed_out.created_at is not None
        async with sessions() as db:
            (count,) = (await db.execute(text("SELECT COUNT(*) FROM audit_logs"))).one()
        assert count == 0

    @pytest.mark.asyncio
    async def test_a_refused_exchange_is_recorded_once_by_the_identity_service(
        self, nexus, harness, recorded
    ):
        client, _, _ = nexus
        user = harness.create_user(f"bad-{os.urandom(3).hex()}@example.com")
        started = await client.get(
            "/api/auth/oidc/login", params={"provider": harness.provider_name}
        )
        callback = harness.sign_in(started.headers["location"], user)
        query = parse_qs(urlsplit(callback).query)
        landed = await client.get(
            "/api/auth/oidc/callback", params={"code": "not-a-code", "state": query["state"][0]}
        )
        assert landed.headers["location"] == f"{WEB}/auth/login?sso_error=sign_in_failed"
        (failed,) = [e for e in recorded.by_identity if isinstance(e, SignIn)]
        assert failed.outcome == "failed" and failed.reason
        assert recorded.nexus() == []

    @pytest.mark.asyncio
    async def test_an_unavailable_event_log_never_blocks_a_sign_in_or_out(
        self, nexus, harness, recorded
    ):
        """Best effort (#1941): the sign-in log's sink and the identity service's
        both fail; the person signs in and out all the same."""

        class Broken:
            def emit(self, event):
                raise RuntimeError("event log down")

            def publish_many(self, batch):
                raise RuntimeError("event log down")

        warnings: list[str] = []
        failing = sign_in_log.SignInLog(lambda: Broken(), warn=warnings.append)
        sign_in_log.configure(failing)
        runtime.RUNTIME.identity._identity().events = Broken()
        client, _, _ = nexus
        user = harness.create_user(f"down-{os.urandom(3).hex()}@example.com")
        landed = await self._sign_in(client, harness, user)
        assert landed.headers["location"].startswith(f"{WEB}/auth/callback")
        assert (await client.get("/api/auth/me")).status_code == 200
        csrf = (await client.get("/api/auth/oidc/session")).json()["csrf_token"]
        out = await client.post("/api/auth/oidc/logout", headers={"X-CSRF-Token": csrf})
        assert out.status_code == 200
        assert (await client.get("/api/auth/me")).status_code == 401
        # The record was queued, then dropped with a warning when its batch failed.
        failing.flush()
        assert warnings and "not recorded" in warnings[0]
        failing.close(timeout=0)

    @pytest.mark.asyncio
    async def test_the_same_identity_signs_in_to_the_same_account(self, nexus, harness):
        client, _, _ = nexus
        user = harness.create_user(f"bea-{os.urandom(3).hex()}@example.com")
        await self._sign_in(client, harness, user)
        first = (await client.get("/api/auth/me")).json()["id"]
        client.cookies.clear()
        await self._sign_in(client, harness, user)
        assert (await client.get("/api/auth/me")).json()["id"] == first

    @pytest.mark.asyncio
    async def test_changes_need_the_sessions_csrf_token(self, nexus, harness):
        client, _, _ = nexus
        user = harness.create_user(f"cy-{os.urandom(3).hex()}@example.com")
        await self._sign_in(client, harness, user)
        refused = await client.patch("/api/auth/me", json={"name": "Mallory"})
        assert refused.status_code == 403
        session = (await client.get("/api/auth/oidc/session")).json()
        assert session["user"]["email"] == user.email
        headers = {"X-CSRF-Token": session["csrf_token"]}
        wrong = await client.patch(
            "/api/auth/me", json={"name": "Mallory"}, headers={"X-CSRF-Token": "nope"}
        )
        assert wrong.status_code == 403
        renamed = await client.patch(
            "/api/auth/me",
            json={"name": "Cy", "email": "someone-else@example.com"},
            headers=headers,
        )
        assert renamed.status_code == 200
        # The provider states the email: it is never changed in Nexus.
        assert renamed.json()["email"] == user.email

    @pytest.mark.asyncio
    async def test_the_provider_vouches_again_within_ten_minutes(self, nexus, harness):
        client, iam, sessions = nexus
        user = harness.create_user(f"dee-{os.urandom(3).hex()}@example.com")
        await self._sign_in(client, harness, user)
        session = (await client.get("/api/auth/oidc/session")).json()
        async with sessions() as db:
            stored = (await db.execute(select(AuthSessionModel))).scalars().all()
            assert stored and all(s.refresh_token_enc for s in stored)
            # Encrypted at rest.
            assert all("." not in (s.refresh_token_enc or "")[:8] for s in stored)
            await db.execute(update(AuthSessionModel).values(refresh_at=stored[0].created_at))
            await db.commit()
        assert (await client.get("/api/auth/me")).status_code == 200
        async with sessions() as db:
            refreshed = (await db.execute(select(AuthSessionModel))).scalars().all()
            assert any(s.refresh_at > s.created_at for s in refreshed)
        assert session["refresh_at"]

    @pytest.mark.asyncio
    async def test_a_suspended_principal_is_signed_out_at_once(self, nexus, harness):
        client, iam, _ = nexus
        user = harness.create_user(f"eve-{os.urandom(3).hex()}@example.com")
        await self._sign_in(client, harness, user)
        principal = (await client.get("/api/auth/me")).json()["id"]
        with as_service_account("engine"):
            iam.suspend_principal(principal)
        assert (await client.get("/api/auth/me")).status_code == 401
        assert (await client.get("/api/whoami")).json()["user"] is None

    @pytest.mark.asyncio
    async def test_logout_ends_the_session(self, nexus, harness):
        client, _, _ = nexus
        user = harness.create_user(f"fay-{os.urandom(3).hex()}@example.com")
        await self._sign_in(client, harness, user)
        csrf = (await client.get("/api/auth/oidc/session")).json()["csrf_token"]
        assert (await client.post("/api/auth/oidc/logout")).status_code == 403
        cookie = client.cookies.get(runtime.session_cookie_name())
        out = await client.post("/api/auth/oidc/logout", headers={"X-CSRF-Token": csrf})
        assert out.status_code == 200
        # The ended session stays ended, even with its cookie replayed.
        client.cookies.set(runtime.session_cookie_name(), cookie or "", domain="testserver")
        assert (await client.get("/api/auth/me")).status_code == 401

    @pytest.mark.asyncio
    async def test_a_form_posted_from_another_page_does_not_sign_the_user_out(self, nexus, harness):
        """#904 A4: a top-level form POST (a navigation, no CSRF token) names no
        session, and the sign-out refuses it instead of ending the cookie's."""
        client, _, _ = nexus
        user = harness.create_user(f"frm-{os.urandom(3).hex()}@example.com")
        await self._sign_in(client, harness, user)
        form = {
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "same-site",
            "Content-Type": "application/x-www-form-urlencoded",
        }
        refused = await client.post("/api/auth/oidc/logout", headers=form)
        assert refused.status_code == 403
        assert "set-cookie" not in refused.headers
        assert (await client.get("/api/auth/me")).status_code == 200

    @pytest.mark.asyncio
    async def test_the_csrf_token_is_never_cached(self, nexus, harness):
        """#904 An1."""
        client, _, _ = nexus
        user = harness.create_user(f"nst-{os.urandom(3).hex()}@example.com")
        await self._sign_in(client, harness, user)
        session = await client.get("/api/auth/oidc/session")
        assert session.status_code == 200
        assert "no-store" in session.headers.get("cache-control", "")

    @pytest.mark.asyncio
    async def test_a_sign_in_in_flight_keeps_its_secrets_encrypted(self, nexus, harness):
        """#904 An2: the nonce and the PKCE verifier are not stored as such."""
        from naas_abi.apps.nexus.apps.api.app.models import OidcLoginRequestModel
        from naas_abi.apps.nexus.apps.api.app.services.oidc.service import code_challenge

        client, _, sessions = nexus
        user = harness.create_user(f"pkc-{os.urandom(3).hex()}@example.com")
        started = await client.get(
            "/api/auth/oidc/login", params={"provider": harness.provider_name}
        )
        query = parse_qs(urlsplit(started.headers["location"]).query)
        async with sessions() as db:
            stored = (await db.execute(select(OidcLoginRequestModel))).scalars().one()
        assert stored.nonce != query["nonce"][0]
        assert query["nonce"][0] not in stored.nonce
        assert code_challenge(stored.code_verifier) != query["code_challenge"][0]
        # And the sign-in completes with them.
        landed = await client.get(harness.sign_in(started.headers["location"], user))
        assert landed.headers["location"].startswith(f"{WEB}/auth/callback")

    # -- the cookie never authenticates a page or a frame ----------------------------

    NAVIGATIONS = (
        {
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "cross-site",
        },
        {"Sec-Fetch-Dest": "document", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Site": "same-site"},
        {"Sec-Fetch-Dest": "iframe", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Dest": "embed", "Sec-Fetch-Mode": "no-cors", "Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Dest": "object", "Sec-Fetch-Mode": "no-cors", "Sec-Fetch-Site": "same-origin"},
    )

    @pytest.mark.asyncio
    async def test_a_link_to_the_api_is_not_signed_in(self, nexus, harness):
        client, _, _ = nexus
        user = harness.create_user(f"nav-{os.urandom(3).hex()}@example.com")
        await self._sign_in(client, harness, user)
        for navigation in self.NAVIGATIONS:
            # The uploaded page a member sends an admin must not even be served.
            served = await client.get("/api/uploads/x.svg", headers=navigation)
            assert served.status_code == 401, navigation
            assert "svg" not in served.text
            assert (await client.get("/api/auth/me", headers=navigation)).status_code == 401
            # And it hands out no CSRF token, which is what turns a script into the user.
            session = await client.get("/api/auth/oidc/session", headers=navigation)
            assert session.status_code == 401, navigation
            assert "csrf_token" not in session.text
            assert (await client.get("/api/whoami", headers=navigation)).json()["user"] is None

    @pytest.mark.asyncio
    async def test_the_web_apps_own_requests_still_carry_the_session(self, nexus, harness):
        client, _, _ = nexus
        user = harness.create_user(f"web-{os.urandom(3).hex()}@example.com")
        await self._sign_in(client, harness, user)
        fetches = (
            {},  # no Fetch Metadata: older browsers, scripts
            {"Sec-Fetch-Dest": "empty", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Site": "same-site"},
            {"Sec-Fetch-Dest": "empty", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Site": "same-origin"},
            {"Sec-Fetch-Dest": "image", "Sec-Fetch-Mode": "no-cors", "Sec-Fetch-Site": "same-site"},
        )
        for headers in fetches:
            assert (await client.get("/api/auth/me", headers=headers)).status_code == 200, headers
            session = await client.get("/api/auth/oidc/session", headers=headers)
            assert session.status_code == 200, headers
            assert session.json()["csrf_token"]
        # A change the web app sends keeps working with its CSRF token.
        csrf = (await client.get("/api/auth/oidc/session")).json()["csrf_token"]
        renamed = await client.patch(
            "/api/auth/me",
            json={"name": "Web"},
            headers={"X-CSRF-Token": csrf, "Sec-Fetch-Dest": "empty", "Sec-Fetch-Mode": "cors"},
        )
        assert renamed.status_code == 200

    # -- what is refused --------------------------------------------------------

    @pytest.mark.asyncio
    async def test_a_callback_from_another_browser_is_refused(self, nexus, harness):
        client, _, _ = nexus
        user = harness.create_user(f"gus-{os.urandom(3).hex()}@example.com")
        started = await client.get(
            "/api/auth/oidc/login", params={"provider": harness.provider_name}
        )
        callback = harness.sign_in(started.headers["location"], user)
        client.cookies.clear()
        landed = await client.get(callback)
        assert landed.headers["location"] == f"{WEB}/auth/login?sso_error=browser_mismatch"
        assert (await client.get("/api/auth/me")).status_code == 401

    @pytest.mark.asyncio
    async def test_a_callback_is_used_once(self, nexus, harness):
        client, _, _ = nexus
        user = harness.create_user(f"hal-{os.urandom(3).hex()}@example.com")
        started = await client.get(
            "/api/auth/oidc/login", params={"provider": harness.provider_name}
        )
        callback = harness.sign_in(started.headers["location"], user)
        assert (await client.get(callback)).headers["location"].startswith(f"{WEB}/auth/callback")
        replayed = await client.get(callback)
        assert replayed.headers["location"] == f"{WEB}/auth/login?sso_error=expired_request"

    @pytest.mark.asyncio
    async def test_an_email_another_account_holds_is_never_linked(self, nexus, harness, recorded):
        client, iam, sessions = nexus
        email = f"ivy-{os.urandom(3).hex()}@example.com"
        async with sessions() as db:
            db.add(UserModel(id="legacy-ivy", email=email, name="Ivy"))
            await db.commit()
        ivy = harness.create_user(email)
        landed = await self._sign_in(client, harness, ivy)
        assert landed.headers["location"] == f"{WEB}/auth/login?sso_error=email_in_use"
        # The provider and IAM signed Ivy in (the identity service's record); Nexus
        # refused the account, and records that refusal (#1941).
        principal = iam.store.find_user(harness.issuer, ivy.subject).id
        (signed_in,) = [e for e in recorded.by_identity if isinstance(e, SignIn)]
        assert signed_in.outcome == "signed_in"
        (refused,) = recorded.nexus()
        assert (refused.outcome, refused.reason, refused.user_id, refused.provider) == (
            "failed",
            "email_in_use",
            principal,
            harness.provider_name,
        )

    @pytest.mark.asyncio
    async def test_an_email_domain_routes_to_its_provider(self, nexus, harness):
        client, _, sessions = nexus
        async with sessions() as db:
            db.add(UserModel(id="owner-1", email="owner@example.com", name="O"))
            db.add(OrganizationModel(id="org-1", name="Acme", slug="acme", owner_id="owner-1"))
            db.add(
                OrganizationDomainModel(
                    id="d-1",
                    organization_id="org-1",
                    domain="acme.test",
                    is_verified=True,
                    provider=harness.provider_name,
                )
            )
            db.add(
                OrganizationDomainModel(
                    id="d-2",
                    organization_id="org-1",
                    domain="unverified.test",
                    is_verified=False,
                    provider=harness.provider_name,
                )
            )
            await db.commit()
        routed = await client.post("/api/auth/oidc/route", json={"email": "a@acme.test"})
        assert routed.json() == {"provider": harness.provider_name}
        # Routing needs a verified domain.
        assert (
            await client.post("/api/auth/oidc/route", json={"email": "a@unverified.test"})
        ).json() == {"provider": None}
        started = await client.get("/api/auth/oidc/login", params={"email": "x@acme.test"})
        assert started.status_code == 302
        assert urlsplit(started.headers["location"]).netloc == urlsplit(harness.issuer).netloc
        assert parse_qs(urlsplit(started.headers["location"]).query)["login_hint"] == [
            "x@acme.test"
        ]

    @pytest.mark.asyncio
    async def test_mapped_groups_travel_with_the_user(self, nexus, harness):
        if not harness.groups_claim:
            pytest.skip("the provider sends no groups claim")
        client, iam, _ = nexus
        claim = f"editors-{os.urandom(3).hex()}"
        with as_service_account("engine"):
            group = iam.create_group("Editors")
            iam.map_idp_group(harness.provider_name, claim, group.id)
        user = harness.create_user(f"kim-{os.urandom(3).hex()}@example.com", groups=[claim])
        await self._sign_in(client, harness, user)
        assert (await client.get("/api/whoami")).json()["groups"] == [group.id]

    # -- an email no domain maps goes to the default provider ----------------------

    @pytest.fixture
    def with_default(self, nexus, harness):
        """The provider is also the engine's ``default_provider``."""
        identity = runtime.RUNTIME.identity._identity()
        previous, identity._default = identity._default, harness.provider_name
        yield
        identity._default = previous

    @pytest.mark.asyncio
    async def test_an_email_without_a_domain_mapping_goes_to_the_default_provider(
        self, nexus, harness, with_default
    ):
        client, _, _ = nexus
        providers = (await client.get("/api/auth/oidc/providers")).json()
        assert providers["default_provider"] == harness.provider_name
        # Nexus has no login of its own: whoever the domains do not map signs in
        # at the default provider.
        for email in ("admin@example.com", "someone@elsewhere.test"):
            routed = await client.post("/api/auth/oidc/route", json={"email": email})
            assert routed.json() == {"provider": harness.provider_name}
        started = await client.get("/api/auth/oidc/login", params={"email": "admin@example.com"})
        assert urlsplit(started.headers["location"]).netloc == urlsplit(harness.issuer).netloc
        bare = await client.get("/api/auth/oidc/login")
        assert urlsplit(bare.headers["location"]).netloc == urlsplit(harness.issuer).netloc

    @pytest.mark.asyncio
    async def test_a_verified_domain_wins_over_the_default_provider(
        self, nexus, harness, with_default
    ):
        client, _, sessions = nexus
        async with sessions() as db:
            db.add(UserModel(id="owner-2", email="owner2@example.com", name="O"))
            db.add(OrganizationModel(id="org-2", name="Acme", slug="acme2", owner_id="owner-2"))
            db.add(
                OrganizationDomainModel(
                    id="d-3",
                    organization_id="org-2",
                    domain="corp.example",
                    is_verified=True,
                    provider="elsewhere",
                )
            )
            await db.commit()
        routed = await client.post("/api/auth/oidc/route", json={"email": "a@corp.example"})
        assert routed.json() == {"provider": "elsewhere"}

    @pytest.mark.asyncio
    async def test_without_a_default_an_unmapped_email_has_no_provider(self, nexus, harness):
        client, _, _ = nexus
        routed = await client.post("/api/auth/oidc/route", json={"email": "admin@example.com"})
        assert routed.json() == {"provider": None}
        started = await client.get("/api/auth/oidc/login", params={"email": "admin@example.com"})
        assert started.headers["location"] == f"{WEB}/auth/login?sso_error=no_provider"

    # -- sign-ins that cannot start are sent back to the login page --------------

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("error", "code"),
        [
            (SignInError("unsupported_pkce", "no S256"), "sign_in_failed"),
            (
                PermissionDeniedError("identity:SignIn", "abi:identity:provider/x"),
                "sign_in_failed",
            ),
            (RuntimeError("boom"), "sign_in_failed"),
        ],
    )
    async def test_a_sign_in_that_cannot_start_returns_to_the_login_page(
        self, nexus, harness, monkeypatch, error, code
    ):
        client, _, _ = nexus

        async def refused(*args, **kwargs):
            raise error

        monkeypatch.setattr(EngineIdentityGateway, "authorization_url", refused)
        started = await client.get(
            "/api/auth/oidc/login", params={"provider": harness.provider_name}
        )
        assert started.status_code == 302
        assert started.headers["location"] == f"{WEB}/auth/login?sso_error={code}"

    @pytest.mark.asyncio
    async def test_an_unloaded_identity_service_returns_to_the_login_page(
        self, nexus, harness, monkeypatch
    ):
        client, _, _ = nexus
        monkeypatch.setattr(runtime.RUNTIME.identity, "_identity", lambda: None)
        for params in ({}, {"provider": harness.provider_name}, {"email": "a@acme.test"}):
            started = await client.get("/api/auth/oidc/login", params=params)
            assert started.status_code == 302, params
            assert started.headers["location"].startswith(f"{WEB}/auth/login?sso_error="), params

    # -- parallel requests on a session that is due ------------------------------

    @pytest.fixture
    def slow_refresh(self, monkeypatch):
        """The provider answers a refresh late: every parallel request has read
        the session as due before the first refresh completes."""
        refresh = EngineIdentityGateway.refresh

        async def slowly(gateway, *args, **kwargs):
            await asyncio.sleep(0.4)
            return await refresh(gateway, *args, **kwargs)

        monkeypatch.setattr(EngineIdentityGateway, "refresh", slowly)

    @pytest.mark.asyncio
    async def test_parallel_requests_refresh_a_due_session_once(self, nexus, harness, slow_refresh):
        client, _, sessions = nexus
        user = harness.create_user(f"pam-{os.urandom(3).hex()}@example.com")
        await self._sign_in(client, harness, user)
        async with sessions() as db:
            stored = (await db.execute(select(AuthSessionModel))).scalars().all()
            first_token = stored[0].refresh_token_enc
            await db.execute(update(AuthSessionModel).values(refresh_at=stored[0].created_at))
            await db.commit()

        answers = await asyncio.gather(*(client.get("/api/auth/me") for _ in range(5)))
        assert [a.status_code for a in answers] == [200] * 5, [a.text for a in answers]
        async with sessions() as db:
            session = (await db.execute(select(AuthSessionModel))).scalars().one()
            assert session.revoked_at is None
            # The provider vouched again, and (when it rotates) a new token is kept.
            assert session.refresh_at > session.created_at
            assert session.refresh_token_enc and session.refresh_token_enc != first_token
        assert (await client.get("/api/auth/me")).status_code == 200

    # -- a provider that cannot answer a refresh (#1789) --------------------------

    @pytest.fixture
    def refresh_down(self, monkeypatch):
        """The provider cannot answer refreshes (its storage failed under load: a
        5xx), slowly, until ``state["down"]`` is cleared."""
        refresh = EngineIdentityGateway.refresh
        state = {"down": True, "asked": 0}

        async def failing(gateway, *args, **kwargs):
            if state["down"]:
                state["asked"] += 1
                await asyncio.sleep(0.2)
                raise ProviderUnavailableError("POST /token: HTTP 500")
            return await refresh(gateway, *args, **kwargs)

        monkeypatch.setattr(EngineIdentityGateway, "refresh", failing)
        return state

    @pytest.mark.asyncio
    async def test_a_refresh_the_provider_cannot_answer_keeps_the_session(
        self, nexus, harness, refresh_down
    ):
        """A due session whose refresh fails for a moment is not ended: the request
        that tried is answered 503 with ``Retry-After`` (the web app signs out on a
        401 only), the parallel ones carry on with the session, and the next
        request once the provider answers refreshes it."""
        client, _, sessions = nexus
        user = harness.create_user(f"ted-{os.urandom(3).hex()}@example.com")
        await self._sign_in(client, harness, user)
        async with sessions() as db:
            stored = (await db.execute(select(AuthSessionModel))).scalars().one()
            due = stored.created_at
            await db.execute(update(AuthSessionModel).values(refresh_at=due))
            await db.commit()

        answers = await asyncio.gather(*(client.get("/api/auth/me") for _ in range(4)))
        codes = sorted(a.status_code for a in answers)
        assert 401 not in codes, [a.text for a in answers]
        assert codes.count(503) == 1 and refresh_down["asked"] == 1, codes
        failed = next(a for a in answers if a.status_code == 503)
        assert failed.headers.get("retry-after")
        session = await client.get("/api/auth/oidc/session")
        assert session.status_code == 503, session.text
        async with sessions() as db:
            kept = (await db.execute(select(AuthSessionModel))).scalars().one()
            # Not revoked, and still due: the next request tries again.
            assert kept.revoked_at is None and kept.refresh_at == due

        refresh_down["down"] = False
        assert (await client.get("/api/auth/me")).status_code == 200
        async with sessions() as db:
            renewed = (await db.execute(select(AuthSessionModel))).scalars().one()
            assert renewed.revoked_at is None and renewed.refresh_at > due
        assert (await client.get("/api/auth/oidc/session")).status_code == 200

    # -- the first sign-in of a user ---------------------------------------------

    @pytest.mark.asyncio
    async def test_a_user_inserted_by_a_concurrent_sign_in_is_reused(self, nexus, harness):
        _, _, sessions = nexus
        now = datetime_now()
        fields = {
            "user_id": "prin_one",
            "email": f"max-{os.urandom(3).hex()}@example.com",
            "name": "Max",
            "principal_id": "prin_one",
            "provider": harness.provider_name,
            "issuer": harness.issuer,
            "subject": "sub-one",
            "now": now,
        }
        async with sessions() as first, sessions() as second:
            created = await OidcSessionSecondaryAdapterPostgres(first).create_user(**fields)
            await first.commit()
            # The second flush loses the race: it reads the winner's row.
            adapter = OidcSessionSecondaryAdapterPostgres(second)
            again = await adapter.create_user(**fields)
            assert again.id == created.id and again.principal_id == "prin_one"
            # The session is usable after the rollback.
            assert await adapter.user_by_principal("prin_one") is not None
            # Another account holding the email is a conflict, not a 500.
            with pytest.raises(UserConflictError):
                await adapter.create_user(
                    **{
                        **fields,
                        "user_id": "prin_two",
                        "principal_id": "prin_two",
                        "subject": "sub-two",
                    }
                )


LEGACY_ISSUER = "urn:abi:nexus"


class NexusFirstSignInContract(NexusHarness):
    """A user of the old built-in login signs in for the first time through the
    built-in provider: matched by the verified email, linked to the principal
    that holds its roles, nothing else."""

    provisioning = "builtin"

    async def _legacy_user(self, sessions, iam, email, *, user_id="user-legacy-1"):
        async with sessions() as db:
            db.add(UserModel(id=user_id, email=email, name="Legacy"))
            await db.commit()
        with as_service_account("engine"):
            principal = iam.ensure_user(LEGACY_ISSUER, user_id, provider="nexus")
            iam.attach_policy(
                "builtin.member", principal.id, "abi:nexus:organization/acme/nexus:workspace/ws1"
            )
        return principal

    @pytest.mark.asyncio
    async def test_the_first_sign_in_links_the_account_and_keeps_its_roles(self, nexus, harness):
        client, iam, sessions = nexus
        email = f"lea-{os.urandom(3).hex()}@example.com"
        principal = await self._legacy_user(sessions, iam, email)
        user = harness.create_user(email)

        landed = await self._sign_in(client, harness, user)
        assert landed.headers["location"].startswith(f"{WEB}/auth/callback"), landed.headers

        me = (await client.get("/api/auth/me")).json()
        assert me["id"] == "user-legacy-1"  # its data stays where it was
        assert me["email"] == email
        record = iam.store.find_user(harness.issuer, user.subject)
        assert record is not None and record.id == principal.id
        async with sessions() as db:
            row = (await db.execute(select(UserModel).where(UserModel.id == me["id"]))).scalar_one()
            assert (row.principal_id, row.idp_issuer, row.idp_subject) == (
                principal.id,
                harness.issuer,
                user.subject,
            )
            assert len((await db.execute(select(UserModel))).scalars().all()) == 1
        # Every kernel call names the Nexus id, which IAM resolves to the same user.
        assert (await client.get("/api/whoami")).json()["user"] == "user-legacy-1"
        held = {
            (a.policy_id, a.scope) for a in iam.store.list_attachments(principal_id=principal.id)
        }
        assert ("builtin.member", "abi:nexus:organization/acme/nexus:workspace/ws1") in held
        assert [
            p.id for p in iam.store.list_principals("user", limit=100).items if p.status == "active"
        ] == [principal.id]

    @pytest.mark.asyncio
    async def test_the_second_sign_in_is_the_same_account(self, nexus, harness):
        client, iam, sessions = nexus
        email = f"mo-{os.urandom(3).hex()}@example.com"
        principal = await self._legacy_user(sessions, iam, email)
        user = harness.create_user(email)
        await self._sign_in(client, harness, user)
        client.cookies.clear()
        await self._sign_in(client, harness, user)
        assert (await client.get("/api/auth/me")).json()["id"] == "user-legacy-1"
        # The session is vouched for by the linked principal.
        session = (await client.get("/api/auth/oidc/session")).json()
        assert session["user"]["id"] == "user-legacy-1"
        async with sessions() as db:
            stored = (await db.execute(select(AuthSessionModel))).scalars().all()
            assert {s.principal_id for s in stored} == {principal.id}
        with as_service_account("engine"):
            iam.suspend_principal(principal.id)
        assert (await client.get("/api/auth/me")).status_code == 401

    @pytest.mark.asyncio
    async def test_the_email_must_match_exactly_the_verified_one(self, nexus, harness):
        client, iam, sessions = nexus
        await self._legacy_user(sessions, iam, "someone@example.com")
        user = harness.create_user(f"nia-{os.urandom(3).hex()}@example.com")
        await self._sign_in(client, harness, user)
        me = (await client.get("/api/auth/me")).json()
        assert me["id"] != "user-legacy-1"  # another person: another account

    @pytest.mark.asyncio
    async def test_a_suspended_account_is_not_opened_by_the_link(self, nexus, harness):
        client, iam, sessions = nexus
        email = f"oz-{os.urandom(3).hex()}@example.com"
        principal = await self._legacy_user(sessions, iam, email)
        with as_service_account("engine"):
            iam.suspend_principal(principal.id)
        landed = await self._sign_in(client, harness, harness.create_user(email))
        assert landed.headers["location"] == f"{WEB}/auth/login?sso_error=suspended"
        assert (await client.get("/api/auth/me")).status_code == 401
        async with sessions() as db:
            row = (await db.execute(select(UserModel))).scalar_one()
            assert row.principal_id is None  # not linked


class TestFirstSignInWithBuiltinIdP(NexusFirstSignInContract):
    @pytest.fixture(scope="class")
    def harness(self):
        pytest.importorskip("naas_abi_idp")
        from naas_abi_core.services.identity.tests.builtin_idp_server import (
            BuiltinIdPHarness,
        )

        with BuiltinIdPHarness(redirect_uri=CALLBACK) as idp:
            yield idp


class TestFirstSignInWithFakeIdPSettingBuiltin(NexusFirstSignInContract):
    """The provider's own email_verified decides: here a setting of ``builtin``
    on a provider whose users may be unverified."""

    @pytest.fixture(scope="class")
    def harness(self):
        with FakeIdP(redirect_uri=CALLBACK) as idp:
            yield idp

    @pytest.mark.asyncio
    async def test_a_linked_account_is_not_linked_again_to_another_identity(self, nexus, harness):
        client, iam, sessions = nexus
        email = f"pat-{os.urandom(3).hex()}@example.com"
        await self._legacy_user(sessions, iam, email)
        await self._sign_in(client, harness, harness.create_user(email))
        client.cookies.clear()
        # Another identity of the same provider claiming the same address (a
        # second account of the provider): the email is held by a linked account.
        other = harness.create_user(email)
        landed = await self._sign_in(client, harness, other)
        assert landed.headers["location"] == f"{WEB}/auth/login?sso_error=email_in_use"

    @pytest.mark.asyncio
    async def test_an_unverified_email_never_links(self, nexus, harness):
        client, iam, sessions = nexus
        email = f"quo-{os.urandom(3).hex()}@example.com"
        await self._legacy_user(sessions, iam, email)
        user = harness.create_user(email)
        harness._users[user.subject].email_verified = False
        await self._sign_in(client, harness, user)
        # The unverified address is not used: the sign-in is a new account.
        me = (await client.get("/api/auth/me")).json()
        assert me["id"] != "user-legacy-1"
        async with sessions() as db:
            legacy = (
                await db.execute(select(UserModel).where(UserModel.id == "user-legacy-1"))
            ).scalar_one()
            assert legacy.principal_id is None


class TestSettingsOtherThanBuiltinNeverLink(NexusHarness):
    """Only the built-in provider proves an address by mailing it a code."""

    @pytest.fixture(scope="class")
    def harness(self):
        with FakeIdP(redirect_uri=CALLBACK) as idp:
            yield idp

    @pytest.mark.asyncio
    @pytest.mark.parametrize("provisioning", ["none", "zitadel", "keycloak"])
    async def test_a_verified_email_of_another_provider_is_refused(
        self, nexus, harness, monkeypatch, provisioning
    ):
        client, iam, sessions = nexus
        identity = runtime.RUNTIME.identity._identity()
        configured = identity._providers[harness.provider_name]
        monkeypatch.setattr(
            identity,
            "_providers",
            {harness.provider_name: replace(configured, provisioning=provisioning)},
        )
        email = f"rex-{os.urandom(3).hex()}@example.com"
        async with sessions() as db:
            db.add(UserModel(id="user-legacy-2", email=email, name="Legacy"))
            await db.commit()
        landed = await self._sign_in(client, harness, harness.create_user(email))
        assert landed.headers["location"] == f"{WEB}/auth/login?sso_error=email_in_use"


class TestConfiguredPeopleSignIn(NexusHarness):
    """The configuration's people (``core/org_seed.py``, ``core/users_import.py``) and
    the old login's rows the configuration names: a row that names its provider is
    bound by a verified sign-in through that provider, Zitadel or Keycloak alike
    (before, only the built-in provider bound a row, so these answered
    ``email_in_use``)."""

    @pytest.fixture(scope="class")
    def harness(self):
        with FakeIdP(redirect_uri=CALLBACK) as idp:
            yield idp

    @pytest.fixture(params=["zitadel", "keycloak"])
    def provisioning(self, request, monkeypatch):
        monkeypatch.setattr(self, "provisioning", request.param)
        return request.param

    async def _configured(self, sessions, iam, email, *, provider, status):
        async with sessions() as db:
            db.add(
                UserModel(
                    id="user-seed-1",
                    email=email,
                    name="Seeded",
                    status=status,
                    idp_provider=provider,
                )
            )
            await db.commit()
        with as_service_account("engine"):
            principal = iam.ensure_user(LEGACY_ISSUER, "user-seed-1", provider="nexus")
            iam.attach_policy("builtin.member", principal.id, TestInvitedPeopleSignIn.WS)
        return principal

    @pytest.mark.asyncio
    @pytest.mark.parametrize("status", ["invited", "active"])
    async def test_a_verified_sign_in_through_the_named_provider_binds_the_row(
        self, provisioning, nexus, harness, status
    ):
        client, iam, sessions = nexus
        identity = runtime.RUNTIME.identity._identity()
        assert identity._providers[harness.provider_name].provisioning == provisioning
        email = f"sam-{os.urandom(3).hex()}@example.com"
        principal = await self._configured(
            sessions, iam, email, provider=harness.provider_name, status=status
        )
        user = harness.create_user(email)

        landed = await self._sign_in(client, harness, user)

        assert landed.headers["location"].startswith(f"{WEB}/auth/callback"), landed.headers
        assert (await client.get("/api/auth/me")).json()["id"] == "user-seed-1"
        async with sessions() as db:
            row = (
                await db.execute(select(UserModel).where(UserModel.id == "user-seed-1"))
            ).scalar_one()
        assert (row.status, row.principal_id, row.idp_subject) == (
            "active",
            principal.id,
            user.subject,
        )
        held = {
            (a.policy_id, a.scope) for a in iam.store.list_attachments(principal_id=principal.id)
        }
        assert ("builtin.member", TestInvitedPeopleSignIn.WS) in held

    @pytest.mark.asyncio
    async def test_an_unverified_email_never_binds(self, provisioning, nexus, harness):
        client, iam, sessions = nexus
        email = f"tom-{os.urandom(3).hex()}@example.com"
        await self._configured(
            sessions, iam, email, provider=harness.provider_name, status="active"
        )
        user = harness.create_user(email)
        harness._users[user.subject].email_verified = False

        await self._sign_in(client, harness, user)

        assert (await client.get("/api/auth/me")).json()["id"] != "user-seed-1"

    @pytest.mark.asyncio
    async def test_a_row_naming_another_provider_is_not_bound_here(
        self, provisioning, nexus, harness
    ):
        client, iam, sessions = nexus
        email = f"una-{os.urandom(3).hex()}@example.com"
        await self._configured(sessions, iam, email, provider="elsewhere", status="active")

        landed = await self._sign_in(client, harness, harness.create_user(email))

        assert landed.headers["location"] == f"{WEB}/auth/login?sso_error=email_in_use"


class TestInvitedPeopleSignIn(NexusHarness):
    """Someone invited is a row before they sign in (``services/people``): their first
    sign-in makes it active. One no provider made (``provisioning: none``, the
    default here) is bound by that sign-in, through the provider the row names."""

    WS = "abi:nexus:organization/acme/nexus:workspace/ws1"

    @pytest.fixture(scope="class")
    def harness(self):
        with FakeIdP(redirect_uri=CALLBACK) as idp:
            yield idp

    async def _unbound(self, sessions, iam, email, *, provider, user_id="user-inv-1"):
        """As the people service leaves it: the row, and IAM's user of its id holding
        the role the invitation gave."""
        async with sessions() as db:
            db.add(
                UserModel(
                    id=user_id, email=email, name="Ines", status="invited", idp_provider=provider
                )
            )
            await db.commit()
        with as_service_account("engine"):
            principal = iam.ensure_user(LEGACY_ISSUER, user_id, provider="nexus")
            iam.attach_policy("builtin.member", principal.id, self.WS)
        return principal

    async def _row(self, sessions, user_id):
        async with sessions() as db:
            return (await db.execute(select(UserModel).where(UserModel.id == user_id))).scalar_one()

    @pytest.mark.asyncio
    async def test_the_first_verified_sign_in_binds_and_activates_the_invited_row(
        self, nexus, harness
    ):
        client, iam, sessions = nexus
        email = f"ines-{os.urandom(3).hex()}@example.com"
        principal = await self._unbound(sessions, iam, email, provider=harness.provider_name)
        user = harness.create_user(email)

        landed = await self._sign_in(client, harness, user)
        assert landed.headers["location"].startswith(f"{WEB}/auth/callback"), landed.headers

        me = (await client.get("/api/auth/me")).json()
        assert me["id"] == "user-inv-1"
        row = await self._row(sessions, "user-inv-1")
        assert (row.status, row.principal_id, row.idp_subject) == (
            "active",
            principal.id,
            user.subject,
        )
        assert row.activated_at is not None
        # The roles the invitation attached are the person's.
        assert iam.store.find_user(harness.issuer, user.subject).id == principal.id
        held = {
            (a.policy_id, a.scope) for a in iam.store.list_attachments(principal_id=principal.id)
        }
        assert ("builtin.member", self.WS) in held
        async with sessions() as db:
            assert len((await db.execute(select(UserModel))).scalars().all()) == 1

    @pytest.mark.asyncio
    async def test_only_the_provider_the_row_names_binds_it(self, nexus, harness):
        client, iam, sessions = nexus
        email = f"jo-{os.urandom(3).hex()}@example.com"
        await self._unbound(sessions, iam, email, provider="another-provider")
        landed = await self._sign_in(client, harness, harness.create_user(email))
        assert landed.headers["location"] == f"{WEB}/auth/login?sso_error=email_in_use"
        row = await self._row(sessions, "user-inv-1")
        assert (row.status, row.principal_id) == ("invited", None)

    @pytest.mark.asyncio
    async def test_an_unverified_email_never_binds(self, nexus, harness):
        client, iam, sessions = nexus
        email = f"kim-{os.urandom(3).hex()}@example.com"
        await self._unbound(sessions, iam, email, provider=harness.provider_name)
        user = harness.create_user(email)
        harness._users[user.subject].email_verified = False
        await self._sign_in(client, harness, user)
        assert (await client.get("/api/auth/me")).json()["id"] != "user-inv-1"
        row = await self._row(sessions, "user-inv-1")
        assert (row.status, row.principal_id) == ("invited", None)

    @pytest.mark.asyncio
    async def test_an_invited_row_whose_identity_is_known_is_activated(self, nexus, harness):
        """The invitation made the account and IAM's user: the sign-in finds the row
        by its principal and makes it active, nothing else."""
        client, iam, sessions = nexus
        email = f"lu-{os.urandom(3).hex()}@example.com"
        user = harness.create_user(email)
        with as_service_account("api"):
            principal = iam.ensure_user(
                harness.issuer, user.subject, provider=harness.provider_name, email=email
            )
        async with sessions() as db:
            db.add(
                UserModel(
                    id=principal.id,
                    email=email,
                    name="Lu",
                    principal_id=principal.id,
                    idp_provider=harness.provider_name,
                    idp_issuer=harness.issuer,
                    idp_subject=user.subject,
                    status="invited",
                )
            )
            await db.commit()

        await self._sign_in(client, harness, user)

        assert (await client.get("/api/auth/me")).json()["id"] == principal.id
        row = await self._row(sessions, principal.id)
        assert row.status == "active" and row.activated_at is not None
        client.cookies.clear()
        await self._sign_in(client, harness, user)  # once: the second changes nothing
        assert (await self._row(sessions, principal.id)).activated_at == row.activated_at


class TestEmailsBoundToTheDomainsProvider(NexusHarness):
    """#904 A1: under an organization's verified domain, an email is trusted from the
    provider that domain routes to (``harness``) and from no other (``other``)."""

    DOMAIN = "orga.com"

    @pytest.fixture(scope="class")
    def harness(self):
        with FakeIdP(redirect_uri=CALLBACK) as idp:
            yield idp

    @pytest.fixture(scope="class")
    def other(self):
        with FakeIdP(redirect_uri=CALLBACK) as idp:
            idp.provider_name = "other"
            yield idp

    @pytest.fixture
    def extra_providers(self, other):
        return [provider_of(other)]

    @pytest_asyncio.fixture
    async def routed(self, nexus, harness):
        _, _, sessions = nexus
        async with sessions() as db:
            db.add(UserModel(id="owner-a", email="owner@example.com", name="O"))
            db.add(OrganizationModel(id="org-a", name="Org A", slug="org-a", owner_id="owner-a"))
            db.add(
                OrganizationDomainModel(
                    id="dom-a",
                    organization_id="org-a",
                    domain=self.DOMAIN,
                    is_verified=True,
                    provider=harness.provider_name,
                )
            )
            await db.commit()
        return nexus

    @staticmethod
    async def _email_of(sessions, user_id):
        async with sessions() as db:
            return (
                await db.execute(select(UserModel.email).where(UserModel.id == user_id))
            ).scalar_one()

    @pytest.mark.asyncio
    async def test_another_provider_cannot_assert_an_email_of_the_domain(
        self, routed, harness, other
    ):
        client, _, sessions = routed
        email = f"ceo-{os.urandom(3).hex()}@{self.DOMAIN}"
        landed = await self._sign_in(client, other, other.create_user(email))
        assert landed.headers["location"].startswith(f"{WEB}/auth/callback"), landed.headers
        me = (await client.get("/api/auth/me")).json()
        # Verified at ``other``, but ``other`` is not the domain's provider: the
        # placeholder, so no invitation or lookup by this email finds the account.
        assert me["email"] == f"{me['id']}@unverified.internal"
        assert await self._email_of(sessions, me["id"]) == me["email"]

        # The real owner of the address, through the domain's provider, is not
        # refused, and gets it.
        client.cookies.clear()
        landed = await self._sign_in(client, harness, harness.create_user(email))
        assert landed.headers["location"].startswith(f"{WEB}/auth/callback"), landed.headers
        assert (await client.get("/api/auth/me")).json()["email"] == email

    @pytest.mark.asyncio
    async def test_a_later_sign_in_of_another_provider_does_not_take_the_email(self, routed, other):
        client, _, sessions = routed
        user = other.create_user(f"cfo-{os.urandom(3).hex()}@example.com")
        await self._sign_in(client, other, user)
        me = (await client.get("/api/auth/me")).json()
        assert me["email"] == user.email
        # The person edits their address at ``other`` to one of the domain.
        other._users[user.subject].email = f"cfo-{os.urandom(3).hex()}@{self.DOMAIN}"
        client.cookies.clear()
        await self._sign_in(client, other, user)
        assert await self._email_of(sessions, me["id"]) == user.email

    @pytest.mark.asyncio
    async def test_an_invited_row_of_the_domain_is_not_bound_by_another_provider(
        self, routed, other
    ):
        client, _, sessions = routed
        email = f"cto-{os.urandom(3).hex()}@{self.DOMAIN}"
        async with sessions() as db:
            db.add(
                UserModel(
                    id="user-inv-a", email=email, name="I", status="invited", idp_provider="other"
                )
            )
            await db.commit()
        await self._sign_in(client, other, other.create_user(email))
        assert (await client.get("/api/auth/me")).json()["id"] != "user-inv-a"
        async with sessions() as db:
            row = (
                await db.execute(select(UserModel).where(UserModel.id == "user-inv-a"))
            ).scalar_one()
        assert (row.status, row.principal_id) == ("invited", None)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("verified", "asserted"),
        [
            ("exämple.com", "xn--exmple-cua.com"),  # stored in Unicode, sent in ASCII
            ("xn--bcher-kva.com", "bücher.com"),  # and the reverse
        ],
    )
    async def test_another_spelling_of_the_domain_is_the_domain(
        self, routed, harness, other, verified, asserted
    ):
        """#906 review: ``exämple.com`` and ``xn--exmple-cua.com`` are one domain, so
        another provider cannot pass one off as the other."""
        client, _, sessions = routed
        async with sessions() as db:
            db.add(
                OrganizationDomainModel(
                    id=f"dom-{verified}",
                    organization_id="org-a",
                    domain=verified,
                    is_verified=True,
                    provider=harness.provider_name,
                )
            )
            await db.commit()
        email = f"alice-{os.urandom(3).hex()}@{asserted}"
        await self._sign_in(client, other, other.create_user(email))
        me = (await client.get("/api/auth/me")).json()
        assert me["email"] == f"{me['id']}@unverified.internal"

    @pytest.mark.asyncio
    async def test_an_email_of_no_verified_domain_is_trusted_from_any_provider(self, routed, other):
        client, _, _ = routed
        email = f"dev-{os.urandom(3).hex()}@example.com"
        await self._sign_in(client, other, other.create_user(email))
        assert (await client.get("/api/auth/me")).json()["email"] == email


class TestLinkingTheRows:
    """The Nexus rows of the old login: found by email, linked once."""

    @pytest_asyncio.fixture
    async def db(self, tmp_path):
        from naas_abi.apps.nexus.apps.api.app.core.database import Base
        from sqlalchemy.ext.asyncio import AsyncSession

        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'rows.db'}")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with AsyncSession(engine, expire_on_commit=False) as session:
            session.add(UserModel(id="u-ada", email="Ada@Example.com", name="Ada"))
            session.add(UserModel(id="u-bob", email="bob@example.com", name="Bob"))
            # Invited through a provider that made no account: bound by its sign-in
            # there, never moved to the built-in provider as a legacy user.
            session.add(
                UserModel(
                    id="u-dan",
                    email="dan@example.com",
                    name="Dan",
                    status="invited",
                    idp_provider="corp",
                )
            )
            session.add(
                UserModel(
                    id="usr_1",
                    email="carl@example.com",
                    name="Carl",
                    principal_id="usr_1",
                    idp_issuer="https://idp.example",
                    idp_subject="s-carl",
                )
            )
            await session.commit()
            yield session
        await engine.dispose()

    @pytest.mark.asyncio
    async def test_only_the_rows_no_provider_signs_in_are_legacy(self, db) -> None:
        adapter = OidcSessionSecondaryAdapterPostgres(db)

        assert [u.id for u in await adapter.list_legacy_users()] == ["u-ada", "u-bob"]
        assert (await adapter.legacy_user_by_email("ADA@example.com")).id == "u-ada"  # type: ignore[union-attr]
        dan = await adapter.legacy_user_by_email("dan@example.com")
        assert dan is not None and (dan.status, dan.idp_provider) == ("invited", "corp")
        assert await adapter.legacy_user_by_email("carl@example.com") is None
        assert await adapter.legacy_user_by_email("nobody@example.com") is None

    @pytest.mark.asyncio
    async def test_a_row_is_linked_once_to_one_identity(self, db) -> None:
        adapter = OidcSessionSecondaryAdapterPostgres(db)
        fields = {
            "principal_id": "usr_ada",
            "provider": "builtin",
            "issuer": "https://idp.example",
            "subject": "s-ada",
            "now": datetime_now(),
        }

        linked = await adapter.link_user("u-ada", **fields)
        again = await adapter.link_user("u-ada", **fields)  # a second sign-in of the same person

        assert (linked.id, linked.principal_id, linked.email) == (
            "u-ada",
            "usr_ada",
            "Ada@Example.com",
        )
        assert again == linked
        assert await adapter.legacy_user_by_email("ada@example.com") is None
        # Another identity cannot take a linked row, nor can one identity take two rows.
        with pytest.raises(UserConflictError):
            await adapter.link_user(
                "u-ada", **{**fields, "subject": "s-other", "principal_id": "usr_x"}
            )
        with pytest.raises(UserConflictError):
            await adapter.link_user("u-bob", **fields)
        with pytest.raises(UserConflictError):
            await adapter.link_user(
                "u-missing", **{**fields, "subject": "s-m", "principal_id": "usr_m"}
            )


class TestNexusSignInWithFakeIdP(NexusSignInContract):
    @pytest.fixture(scope="class")
    def harness(self):
        with FakeIdP(redirect_uri=CALLBACK) as idp:
            yield idp

    @pytest.mark.asyncio
    async def test_an_unverified_email_is_never_stored_as_such(self, nexus, harness):
        client, _, _ = nexus
        email = f"lou-{os.urandom(3).hex()}@example.com"
        user = harness.create_user(email)
        harness._users[user.subject].email_verified = False
        await self._sign_in(client, harness, user)
        me = (await client.get("/api/auth/me")).json()
        # Nothing looked up by email (an invitation) can find this account.
        assert me["email"] == f"{me['id']}@unverified.internal"

    @pytest.mark.asyncio
    async def test_parallel_requests_spend_a_rotated_refresh_token_once(
        self, nexus, harness, slow_refresh
    ):
        client, _, sessions = nexus
        user = harness.create_user(f"quin-{os.urandom(3).hex()}@example.com")
        await self._sign_in(client, harness, user)
        async with sessions() as db:
            await db.execute(
                update(AuthSessionModel).values(refresh_at=datetime_now() - timedelta(seconds=1))
            )
            await db.commit()
        before = [r for r in harness.token_requests if r.get("grant_type") == "refresh_token"]
        answers = await asyncio.gather(*(client.get("/api/auth/me") for _ in range(6)))
        assert all(a.status_code == 200 for a in answers)
        grants = [r for r in harness.token_requests if r.get("grant_type") == "refresh_token"]
        assert len(grants) - len(before) == 1

    @pytest.mark.asyncio
    async def test_a_refresh_without_an_id_token_keeps_the_session(self, nexus, harness):
        client, iam, sessions = nexus
        claim = f"ops-{os.urandom(3).hex()}"
        with as_service_account("engine"):
            group = iam.create_group("Ops")
            iam.map_idp_group(harness.provider_name, claim, group.id)
        user = harness.create_user(f"rae-{os.urandom(3).hex()}@example.com", groups=[claim])
        await self._sign_in(client, harness, user)
        async with sessions() as db:
            before = (await db.execute(select(AuthSessionModel))).scalars().one()
            kept = (before.group_ids, before.id_token_enc)
            await db.execute(update(AuthSessionModel).values(refresh_at=before.created_at))
            await db.commit()
        harness.refresh_returns_id_token = False
        try:
            assert (await client.get("/api/auth/me")).status_code == 200
        finally:
            harness.refresh_returns_id_token = True
        async with sessions() as db:
            after = (await db.execute(select(AuthSessionModel))).scalars().one()
            assert after.revoked_at is None and after.refresh_at > after.created_at
            # Neither the groups nor the ID token (the logout hint) were dropped.
            assert (after.group_ids, after.id_token_enc) == kept
        assert (await client.get("/api/whoami")).json()["groups"] == [group.id]

    @pytest.mark.asyncio
    async def test_sign_out_ends_a_session_its_provider_cannot_vouch_for_now(
        self, nexus, harness, monkeypatch, recorded
    ):
        """#906 review: a due refresh whose provider is down verifies no session, yet
        the web app's sign-out (its CSRF token) still ends it and clears the cookie;
        otherwise the next person at the computer is signed in once the provider is back.
        The sign-out is recorded as any other (#1941), from the session it ended."""
        from naas_abi_core.services.identity.IdentityPorts import ProviderUnavailableError

        client, iam, sessions = nexus
        user = harness.create_user(f"pat-{os.urandom(3).hex()}@example.com")
        await self._sign_in(client, harness, user)
        principal = iam.store.find_user(harness.issuer, user.subject).id
        csrf = (await client.get("/api/auth/oidc/session")).json()["csrf_token"]
        async with sessions() as db:
            await db.execute(
                update(AuthSessionModel).values(refresh_at=datetime_now() - timedelta(seconds=1))
            )
            await db.commit()

        async def down(*_args, **_kwargs):
            raise ProviderUnavailableError("down")

        monkeypatch.setattr(EngineIdentityGateway, "refresh", down)
        # Not vouched for now: 503, retryable, the session kept (SessionRefreshUnavailable).
        assert (await client.get("/api/auth/me")).status_code == 503
        # A form another page posts still cannot end it, nor can a wrong token.
        form = {"Sec-Fetch-Dest": "document", "Sec-Fetch-Mode": "navigate"}
        assert (await client.post("/api/auth/oidc/logout", headers=form)).status_code == 403
        wrong = await client.post("/api/auth/oidc/logout", headers={"X-CSRF-Token": "nope"})
        assert wrong.status_code == 403
        async with sessions() as db:
            assert (await db.execute(select(AuthSessionModel))).scalars().one().revoked_at is None

        secret = client.cookies.get(runtime.session_cookie_name())
        out = await client.post("/api/auth/oidc/logout", headers={"X-CSRF-Token": csrf})
        assert out.status_code == 200
        assert any(
            c.startswith(f"{runtime.session_cookie_name()}=") and "max-age=0" in c.lower()
            for c in out.headers.get_list("set-cookie")
        )
        async with sessions() as db:
            assert (await db.execute(select(AuthSessionModel))).scalars().one().revoked_at
        (signed_out,) = [e for e in recorded.nexus() if isinstance(e, SignOut)]
        assert (signed_out.provider, signed_out.user_id, signed_out.method) == (
            harness.provider_name,
            principal,
            "session",
        )
        # The provider is back: the old cookie names nobody.
        monkeypatch.undo()
        client.cookies.set(runtime.session_cookie_name(), secret or "", domain="testserver")
        assert (await client.get("/api/auth/me")).status_code == 401

    @pytest.mark.asyncio
    async def test_a_refresh_the_provider_refuses_ends_the_session(self, nexus, harness):
        client, _, sessions = nexus
        user = harness.create_user(f"sol-{os.urandom(3).hex()}@example.com")
        await self._sign_in(client, harness, user)
        harness._refresh.clear()  # the provider forgot every refresh token
        async with sessions() as db:
            await db.execute(
                update(AuthSessionModel).values(refresh_at=datetime_now() - timedelta(seconds=1))
            )
            await db.commit()
        assert (await client.get("/api/auth/me")).status_code == 401
        async with sessions() as db:
            assert (await db.execute(select(AuthSessionModel))).scalars().one().revoked_at

    @pytest.mark.asyncio
    async def test_an_email_the_schemas_cannot_carry_is_never_stored(self, nexus, harness):
        client, _, _ = nexus
        # ".test" is a reserved name: stored, it would fail every request of the user.
        user = harness.create_user(f"mia-{os.urandom(3).hex()}@corp.test")
        await self._sign_in(client, harness, user)
        me = await client.get("/api/auth/me")
        assert me.status_code == 200, me.text
        assert me.json()["email"] == f"{me.json()['id']}@unverified.internal"
        assert (await client.get("/api/auth/oidc/session")).status_code == 200


class TestNexusSignInWithZitadel(NexusSignInContract):
    @pytest.fixture(scope="class")
    def harness(self):
        from naas_abi_core.services.identity.tests.zitadel_server import (
            BinariesUnavailable,
            ZitadelHarness,
            ZitadelServer,
        )

        try:
            server = ZitadelServer().start()
        except BinariesUnavailable as exc:
            if os.environ.get("ABI_REQUIRE_ZITADEL") == "1":
                raise
            pytest.skip(f"Zitadel is not available: {exc}")
        try:
            yield ZitadelHarness(server, redirect_uri=CALLBACK)
        finally:
            server.stop()


class TestNexusSignInWithBuiltinIdP(NexusSignInContract):
    """The built-in IdP (``naas-abi-idp``): email-code sign-in end to end."""

    @pytest.fixture(scope="class")
    def harness(self):
        pytest.importorskip("naas_abi_idp")
        from naas_abi_core.services.identity.tests.builtin_idp_server import (
            BuiltinIdPHarness,
        )

        with BuiltinIdPHarness(redirect_uri=CALLBACK) as idp:
            yield idp

    @pytest.mark.asyncio
    async def test_the_address_typed_in_the_login_form_is_not_asked_again(self, nexus, harness):
        client, _, _ = nexus
        user = harness.create_user(f"once-{os.urandom(3).hex()}@example.com")
        before = len(harness.mailer.sent)
        # The harness follows the provider's redirect to its code page: no email page.
        landed = await self._sign_in(client, harness, user, email=user.email)
        assert landed.status_code == 302
        assert landed.headers["location"] == f"{WEB}/auth/callback?next=%2Fworkspace%2Fw1"
        assert [m.to for m in harness.mailer.sent[before:]] == [user.email]
        me = (await client.get("/api/auth/me")).json()
        assert me["email"] == user.email

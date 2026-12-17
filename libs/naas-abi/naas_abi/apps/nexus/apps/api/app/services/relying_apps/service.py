"""A relying app's token of a person (#2046): the exchange at ``POST /api/iam/token``.

A third-party web app (a client portal) signs a person in at an identity provider
the engine trusts, with its own client there (authorization code + PKCE), and
holds the provider's tokens on its server. To call Nexus as that person it
exchanges the provider's **ID token** (RFC 8693, ``subject_token_type
=urn:ietf:params:oauth:token-type:id_token``), authenticating with its own
service key (``abi_sk_``), for a token of the person:

1. the app is registered (``registry.py``) and the key is the key of its service
   account (IAM checks the hash, expiry, revocation and the account's status);
2. the ID token is verified by the engine's identity service against the app's
   provider and **for the app's client** (``aud``/``azp``): a token another app,
   or Nexus itself, was given is refused. An ID token, not an access token: it is
   the one token OIDC makes verifiable by any relying party (a signed JWT whose
   audience names the client), where an access token may be opaque or meant for
   another API;
3. the person is the Nexus account of the token's ``(issuer, sub)``, as the
   sign-in recorded it: unknown, invited but never signed in, deleted, or
   suspended in IAM gets nothing, and nobody is created here;
4. the person, narrowed to the app's scope, is allowed at least one of the app's
   admissions;
5. IAM issues, for ``api`` vouching for the person, a token of audience
   ``abi:delegated:relying-app``, ``resource`` the app's id, ``abi_scope`` the
   app's scope, living until the ID token expires and ten minutes at most. The
   app renews it with a fresh ID token (a refresh at its provider).

Every refusal is ``InvalidClient`` (the app) or ``InvalidGrant`` (the person),
whatever its cause; the log names the cause, never a token or a key. The
token endpoint counts the app's failures against the caller's address; once
the app is authenticated, refused grants are counted per person (``GrantAttempts``,
else per app): one person's refusals never lock a portal's other people out.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.relying_apps import registry
from naas_abi.apps.nexus.apps.api.app.services.relying_apps.port import (
    GrantAttempts,
    InvalidClient,
    InvalidGrant,
    NexusUser,
    RelyingAppEngine,
    RelyingAppUsers,
)
from naas_abi.apps.nexus.apps.api.app.services.relying_apps.registry import (
    RelyingAppConfig,
)
from naas_abi_core import logger
from naas_abi_core.engine.nats_auth import (
    MAX_TOKEN_SECONDS,
    SERVICE_KEY_PREFIX,
    IssuedToken,
)
from naas_abi_core.services.iam.IAMPorts import TOKEN_TYPE_ID_TOKEN
from naas_abi_core.services.identity.IdentityPorts import VerifiedToken


@dataclass(frozen=True)
class Exchanged:
    token: IssuedToken
    app: RelyingAppConfig
    user_id: str


class RelyingAppService:
    def __init__(
        self,
        engine: RelyingAppEngine,
        users: RelyingAppUsers,
        *,
        apps: Callable[[], Sequence[RelyingAppConfig]] | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._engine = engine
        self._users = users
        self._apps = apps
        self._clock = clock

    def _registered(self) -> Sequence[RelyingAppConfig] | None:
        return self._apps() if self._apps is not None else None

    async def exchange(
        self,
        *,
        client_id: str | None,
        client_secret: str,
        subject_token: str,
        subject_token_type: str,
        grants: GrantAttempts | None = None,
    ) -> Exchanged:
        """The person's token for the app; ``InvalidClient``, ``InvalidGrant`` or
        ``RelyingAppsUnavailable`` otherwise. ``ValueError`` for a request that is
        not one (another subject token type)."""
        if subject_token_type != TOKEN_TYPE_ID_TOKEN:
            raise ValueError("a relying app exchanges an ID token")
        app = await self._client(client_id, client_secret)
        await self._check_provider(app)
        # The app is authenticated: what fails from here on is the person's grant,
        # counted per person (else per app), never against the app's address.
        app_key = f"relying-app:{app.id}"
        if grants is not None:
            await grants.ensure(app_key, person=False)
        try:
            verified = await asyncio.to_thread(
                self._engine.verify_id_token, subject_token, client_id=app.idp_client_id
            )
        except InvalidGrant:
            if grants is not None:
                await grants.record(app_key)
            raise
        person_key = f"{app_key}:{_person_digest(verified.issuer, verified.subject)}"
        if grants is not None:
            await grants.ensure(person_key, person=True)
        try:
            user, scope, ttl = await self._grant(app, verified)
        except InvalidGrant:
            if grants is not None:
                await grants.record(person_key)
            raise
        issued = await asyncio.to_thread(
            lambda: self._engine.issue(user.id, app_id=app.id, scope=scope, ttl_seconds=ttl)
        )
        logger.info(f"Relying app {app.id} was given a token of {user.id} ({ttl} s)")
        return Exchanged(token=issued, app=app, user_id=user.id)

    async def _grant(
        self, app: RelyingAppConfig, verified: VerifiedToken
    ) -> tuple[NexusUser, list[dict[str, Any]], int]:
        """The person of a verified ID token, the app's scope and the token's
        lifetime; ``InvalidGrant`` for a token that is not the app's or a person who
        gets nothing."""
        if verified.provider != app.provider:
            raise InvalidGrant(f"the token is from {verified.provider}, not {app.provider}")
        # Checked here too, whatever the engine did: an engine that predates the
        # client override (VerifyTokenRequest.client_id) ignores it and verifies
        # for Nexus's own client, whose ID tokens (an id_token_hint at sign-out)
        # must never become the app's.
        if not issued_to(verified, app.idp_client_id):
            raise InvalidGrant(f"the ID token was not issued to app {app.id}'s client")
        user = await self._users.user_by_identity(verified.issuer, verified.subject)
        if user is None or not user.principal_id:
            raise InvalidGrant("no account has this identity")
        if user.deleted or user.status != "active":
            raise InvalidGrant(f"the account {user.id} is not active ({user.status})")
        if not await asyncio.to_thread(self._engine.user_is_active, user.principal_id):
            raise InvalidGrant(f"the IAM user of {user.id} is suspended or deleted")
        scope = app.scope_claim()
        if not await asyncio.to_thread(self._engine.allows_any, user.id, app.admission(), scope):
            raise InvalidGrant(f"{user.id} may use nothing app {app.id} reaches")
        ttl = min(MAX_TOKEN_SECONDS, int(verified.expires_at - self._clock()))
        if ttl < 1:
            raise InvalidGrant("the ID token has expired")
        return user, scope, ttl

    async def _check_provider(self, app: RelyingAppConfig) -> None:
        """The app's provider is configured and its client there is not Nexus's
        own (the provider's ``client_id``): otherwise Nexus's sign-in tokens would
        be the app's. Checked at start too (``registry.validate_relying_apps``)."""
        own = await asyncio.to_thread(self._engine.provider_client_id, app.provider)
        if own is None:
            raise InvalidClient(f"app {app.id}: no identity provider {app.provider!r}")
        if hmac.compare_digest(own.encode(), app.idp_client_id.encode()):
            raise InvalidClient(f"app {app.id}: its client is Nexus's own at {app.provider}")

    async def _client(self, client_id: str | None, secret: str) -> RelyingAppConfig:
        """The registered app the key authenticates (and that ``client_id`` names,
        when given)."""
        apps = self._registered()
        named = registry.app_named(client_id, apps) if client_id else None
        if client_id and named is None:
            raise InvalidClient(f"no relying app {client_id!r} is registered")
        if not secret.startswith(SERVICE_KEY_PREFIX):
            raise InvalidClient("a relying app authenticates with a service key")
        account = await asyncio.to_thread(self._engine.authenticate_client, secret)
        app = named or registry.app_of_account(account.name, apps)
        if app is None or not hmac.compare_digest(
            app.service_account.encode(), account.name.encode()
        ):
            raise InvalidClient(f"the key of {account.name} is no relying app's")
        return app


def _person_digest(issuer: str, subject: str) -> str:
    """A person's rate-limit key: their identity, hashed (the table holds no sub)."""
    return hashlib.sha256(f"{issuer}\n{subject}".encode()).hexdigest()[:32]


def issued_to(verified: VerifiedToken, client_id: str) -> bool:
    """Whether the verified token was issued to ``client_id`` (OIDC Core 3.1.3.7):
    its audience holds it and its ``azp``, present or required by several
    audiences, is it."""
    if client_id not in verified.audience:
        return False
    azp = (verified.claims or {}).get("azp")
    if azp is None:
        return len(verified.audience) == 1
    return isinstance(azp, str) and hmac.compare_digest(azp.encode(), client_id.encode())

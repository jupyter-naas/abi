"""Who a request is, from the credential it presents.

Every credential has a *kind*, its audience, and the Nexus API honours a kind
only where it belongs:

| Kind      | Credential                                                        | Accepted by                                  |
|-----------|-------------------------------------------------------------------|----------------------------------------------|
| session   | the cookie of an identity-provider sign-in, or a session token    | every route and the WebSocket                |
|           | the engine issued for one (``abi:session``, ES256)                |                                              |
| api-key   | a personal API key (``abi_pk_``) or the ``abi:delegated:api-key`` | ``/api/*`` but the session-only routes       |
|           | token it is exchanged for                                         |                                              |
| coding    | a coding environment's key or its ``abi:delegated:coding`` token  | the OpenAI gateway, ``/api/v1/*``            |
| agent-    | an agent session's MCP key or its ``abi:delegated:agent-session`` | ABI's MCP route of agent sessions,           |
| session   | token                                                             | ``/api/agent-sessions/mcp``, and nothing else|
| relying-  | a person's token for a registered third-party app                 | the OpenAI gateway, ``/api/v1/*``, and the   |
| app       | (``abi:delegated:relying-app``, #2046), bought at ``/api/iam/token``   | file reads: ``GET /api/files/`` (list) and     |
|           | with the person's ID token and the app's service key              | ``GET /api/files/raw/*`` (download)            |

Everything else is refused here: an app-html link, a preview link, a remote app
grant (they open their own routes, ``apps/links.py``), an agent delegation (it
is for the kernel and the module hosts). None of them is a session: the browser
or an app's JavaScript can read them, a coding agent runs in a container.
An agent session's key works on its MCP route only, and that route takes no
other kind: the route checks that the key is its session's current one.
Nexus signs no token itself: it has no login, and ``secret_key`` signs
nothing.

A session-only route is one that must never be reached with a key: the account
(``/api/auth/*``), the IAM administration and the API-key management
(``/api/iam/*``).

A relying app's token is the person's, narrowed to the app's scope (its
``abi_scope``, so what the person may do there and nothing the app does not reach)
and bound to the app (its ``resource``, the app's id, which must still name a
registered, enabled app). It is honoured on the routes above only, never by
default: a route that does not name the kind refuses it, the WebSocket too.
"""

from __future__ import annotations

import asyncio
import weakref
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

import jwt
from naas_abi_core import logger
from naas_abi_core.engine.call_context import as_service_account, current_call_context
from naas_abi_core.engine.nats_auth import (
    AGENT_SESSION_AUDIENCE,
    API_KEY_AUDIENCE,
    CODING_AUDIENCE,
    PERSONAL_KEY_PREFIX,
    RELYING_APP_AUDIENCE,
    SESSION_AUDIENCE,
    InvalidServiceTokenError,
    JWKSVerifier,
    TokenClaims,
)
from naas_abi_core.services.iam.IAMPorts import (
    TOKEN_TYPE_API_KEY,
    KeyRefusedError,
    PermissionDeniedError,
    TokenExchange,
)

CredentialKind = Literal["session", "api-key", "coding", "agent-session", "relying-app"]
SESSION: CredentialKind = "session"
API_KEY: CredentialKind = "api-key"
CODING: CredentialKind = "coding"
AGENT_SESSION: CredentialKind = "agent-session"
RELYING_APP: CredentialKind = "relying-app"

_KIND_OF_AUDIENCE: dict[str, CredentialKind] = {
    SESSION_AUDIENCE: SESSION,
    API_KEY_AUDIENCE: API_KEY,
    CODING_AUDIENCE: CODING,
    AGENT_SESSION_AUDIENCE: AGENT_SESSION,
    RELYING_APP_AUDIENCE: RELYING_APP,
}


def key_audience(kind: CredentialKind) -> str | None:
    """The audience a request's ``CallContext`` carries for a credential that
    is not a session (an API key, a coding agent's key, an agent session's
    key): the call is not its person's own, in person. None for a session."""
    if kind == SESSION:
        return None
    return next((a for a, k in _KIND_OF_AUDIENCE.items() if k == kind), None)


# The routes that take no key at all: the account, the credentials' own
# administration, the codes that enrol a machine (a code makes a key), and a
# person's own logins (a subscription token is the person's, added in person).
SESSION_ONLY_PREFIXES = (
    "/api/auth/",
    "/api/iam/",
    "/api/machines/codes",
    "/api/agent-logins",
)
GATEWAY_PREFIX = "/api/v1/"
API_PREFIX = "/api/"
# ABI's MCP route for the agents of agent sessions: their session keys only.
AGENT_SESSION_MCP_PATH = "/api/agent-sessions/mcp"
# The file reads a relying app's token takes: the list of a folder, a download.
FILES_LIST_PATHS = ("/api/files", "/api/files/")
FILES_DOWNLOAD_PREFIX = "/api/files/raw/"
_READS = ("GET", "HEAD")


def _file_read(path: str, method: str | None) -> bool:
    if (method or "").upper() not in _READS:
        return False
    return path in FILES_LIST_PATHS or (
        path.startswith(FILES_DOWNLOAD_PREFIX) and len(path) > len(FILES_DOWNLOAD_PREFIX)
    )


def accepted_kinds(path: str, method: str | None = None) -> frozenset[CredentialKind]:
    """The kinds of credential the route at ``path`` accepts, for a request of
    ``method`` (None: a WebSocket, or a caller that does not say; then no file
    read, so no relying app)."""
    if path in (AGENT_SESSION_MCP_PATH, AGENT_SESSION_MCP_PATH + "/"):
        return frozenset({AGENT_SESSION})
    if path.startswith(GATEWAY_PREFIX):
        return frozenset({SESSION, API_KEY, CODING, RELYING_APP})
    if path.startswith(SESSION_ONLY_PREFIXES):
        return frozenset({SESSION})
    if _file_read(path, method):
        return frozenset({SESSION, API_KEY, RELYING_APP})
    if path.startswith(API_PREFIX):
        return frozenset({SESSION, API_KEY})
    return frozenset({SESSION})


@dataclass(frozen=True)
class Credential:
    """A verified credential: whose it is and how far it reaches."""

    kind: CredentialKind
    user_id: str
    groups: frozenset[str] = frozenset()
    # The token's ``abi_scope``: a list of Allow statements that narrows what
    # the user may do through it (None: not narrowed).
    scope: tuple[dict[str, Any], ...] | None = None
    # What it is bound to: a coding environment's sidecar, an agent session,
    # a relying app's id.
    resource: str | None = None
    token_id: str | None = None
    # When the token it came from expires (epoch seconds); None for a cookie.
    expires_at: int | None = None
    # The engine's ``Credential`` of a cookie session, for the CSRF rule.
    session: Any = field(default=None, compare=False, repr=False)


# -- the engine's IAM ---------------------------------------------------------------------------


def _default_iam() -> Any | None:
    from naas_abi.apps.nexus.apps.api.app.services.oidc.adapters.secondary.engine import (
        default_iam,
    )

    return default_iam()


IAM: Callable[[], Any | None] = _default_iam


def configure_iam(provider: Callable[[], Any | None]) -> Callable[[], Any | None]:
    """Replace where the engine's IAM comes from (tests); returns the previous."""
    global IAM
    previous, IAM = IAM, provider
    return previous


_verifiers: weakref.WeakKeyDictionary[Any, JWKSVerifier] = weakref.WeakKeyDictionary()


def _verifier(iam: Any) -> JWKSVerifier:
    """One verifier per IAM (it caches the JWKS), for the audiences this API
    reads and no other: an agent, app or preview token is not one of them."""
    verifier = _verifiers.get(iam)
    if verifier is None:
        verifier = JWKSVerifier(
            iam.jwks,
            audiences=tuple(_KIND_OF_AUDIENCE),
            revoked=getattr(iam, "token_revoked", None),
        )
        _verifiers[iam] = verifier
    return verifier


def refuse_a_limited_credential(what: str) -> None:
    """A request that came with a credential narrowed to something (a key with a
    scope) may not ``what``: a credential made here has a reach of its own (a
    link, a coding agent's key), and would be wider than the one that asked."""
    if current_call_context().scope is not None:
        raise PermissionDeniedError(message=f"A credential with a limit cannot {what}")


def _active(iam: Any, user_id: str) -> bool:
    """False for a user IAM knows and has suspended or deleted. A user it has no
    record of (a Nexus user of the built-in login) is not suspended."""
    resolve = getattr(iam, "resolve_user", None)
    if resolve is None:
        return True
    record = resolve(user_id)
    return record is None or record.active


# -- bearer tokens ------------------------------------------------------------------------------


async def bearer_credential(
    token: str,
) -> Credential | None:
    """The credential a bearer token is, or None: unknown, expired, revoked,
    suspended, or a kind this API does not read at all. Fails closed."""
    token = token.strip()
    if not token:
        return None
    try:
        if token.startswith(PERSONAL_KEY_PREFIX):
            return await asyncio.to_thread(_key_credential, token)
        if _is_engine_token(token):
            return await asyncio.to_thread(_engine_credential, token)
        return None
    except Exception as exc:  # noqa: BLE001 - fail closed
        logger.warning(f"A credential could not be checked; it names no user: {exc}")
        return None


def _is_engine_token(token: str) -> bool:
    try:
        return jwt.get_unverified_header(token).get("alg") == "ES256"
    except jwt.InvalidTokenError:
        return False


def _credential_of(claims: TokenClaims) -> Credential | None:
    kind = _KIND_OF_AUDIENCE.get(claims.audience)
    if kind is None or claims.actor is not None or claims.kind != "user":
        return None  # a delegation (acting for someone) is not a user's own
    if kind == RELYING_APP and not _relying_app_bound(claims):
        return None
    return Credential(
        kind=kind,
        user_id=claims.subject,
        groups=frozenset(claims.groups),
        scope=tuple(dict(s) for s in claims.scope) if claims.scope is not None else None,
        resource=claims.resource,
        token_id=claims.token_id,
        expires_at=claims.expires_at,
    )


def _relying_app_bound(claims: TokenClaims) -> bool:
    """A relying app's token is narrowed (a scope) and bound to an app that is
    still registered and enabled, with the scope it has now: removing or
    disabling the app, or changing its scope, ends its tokens at once."""
    from naas_abi.apps.nexus.apps.api.app.services.relying_apps.registry import app_named
    from naas_abi_core.services.iam.tokens import normalize_scope

    if not claims.scope or not claims.resource:
        return False
    app = app_named(claims.resource)
    if app is None:
        return False
    try:
        return normalize_scope(list(claims.scope)) == normalize_scope(app.scope_claim())
    except ValueError:
        return False


def _engine_credential(token: str) -> Credential | None:
    iam = IAM()
    if iam is None:
        return None
    try:
        claims = _verifier(iam).verify(token)
    except InvalidServiceTokenError:
        return None
    credential = _credential_of(claims)
    if credential is None or not _active(iam, credential.user_id):
        return None
    return credential


def _key_credential(value: str) -> Credential | None:
    """A personal API key presented as the bearer: exchanged for the token of
    its own audience on every request (IAM checks its hash, expiry, revocation
    and owner), so revoking it takes effect on the next request."""
    iam = IAM()
    if iam is None:
        return None
    try:
        # No audience named: the key's own (an API key's, or a coding agent's),
        # so the key is authenticated once whichever it is.
        with as_service_account("api"):
            issued = iam.exchange_token(
                TokenExchange(
                    subject_token=value,
                    subject_token_type=TOKEN_TYPE_API_KEY,
                    audience="",
                )
            )
    except KeyRefusedError:
        return None
    try:
        claims = _verifier(iam).verify(issued.token)
    except InvalidServiceTokenError:
        return None
    return _credential_of(claims)


# -- ending a user's credentials -----------------------------------------------------------------


async def revoke_user_credentials(user_id: str, *, include_keys: bool = False) -> bool:
    """Cut off every token the engine issued to or for ``user_id`` so far: their
    session tokens, the delegations made for them, their links and their coding
    agents' keys (``IAMService.revoke_tokens``). Their personal API keys stay
    unless ``include_keys``. False when it could not be done (no engine IAM, or
    IAM failed): what was issued then still expires within ten minutes, and the
    caller carries on with what it was doing (a password change must not fail
    for it)."""
    from naas_abi_core.engine.call_context import (
        CallContext,
        service_account,
        use_call_context,
        user,
    )

    iam = IAM()
    if iam is None:
        return False

    def revoke() -> None:
        with use_call_context(
            CallContext(principal=service_account("api"), on_behalf_of=user(user_id))
        ):
            iam.revoke_tokens(user_id, include_keys=include_keys)

    try:
        await asyncio.to_thread(revoke)
    except Exception as exc:  # noqa: BLE001 - logged; the sign-in credentials went already
        logger.error(f"The engine's tokens of user {user_id} were not revoked: {exc}")
        return False
    return True

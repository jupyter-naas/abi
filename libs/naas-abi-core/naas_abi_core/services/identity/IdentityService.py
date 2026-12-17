"""The identity domain service: configured providers, verified users.

Every operation is authorized with the ``identity`` catalog on the provider it
concerns (``abi:identity:provider/<name>``), for the caller of the current
``CallContext``. Once a caller is allowed ``identity:Authenticate``, the user is
created or refreshed in IAM as the engine: the caller is authorized for the
sign-in, not for IAM administration.

A user is ``(issuer, sub)``, never an email: the same person signing in
through two providers is two principals, and nothing links them.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Protocol
from urllib.parse import quote_plus, urlencode, urlsplit, urlunsplit

import jwt

from naas_abi_core import logger
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.IAMPorts import FilterResult, PrincipalRecord
from naas_abi_core.services.iam.listing import ResourceLister, named_lister
from naas_abi_core.services.iam.names import resource_name
from naas_abi_core.services.identity.iam_catalog import SERVICE
from naas_abi_core.services.identity.IdentityPorts import (
    AuthenticatedUser,
    IdentityError,
    IdentityProvider,
    IIdentityService,
    OIDCHttpPort,
    PrincipalSuspendedError,
    ProviderInfo,
    ProviderMetadata,
    ProviderUnavailableError,
    ProvisionedUser,
    ProvisioningNone,
    ProvisioningPort,
    SignIn,
    SignInError,
    TokenRejectedError,
    TokenSet,
    UnknownProviderError,
    VerifiedToken,
)
from naas_abi_core.services.identity.ontologies.modules.IdentityEventOntology import (
    SignIn as SignInEvent,
)
from naas_abi_core.services.identity.provider_keys import ProviderKeys
from naas_abi_core.services.identity.token_verifier import (
    CLOCK_SKEW_SECONDS,
    TokenVerifier,
)

# A relying party re-verifies its user at the provider at least this often
# (no access token lives longer than ten minutes).
MAX_SESSION_TOKEN_SECONDS = 600
# Who writes the user a sign-in resolves: the engine, for the caller whose
# sign-in it authorized.
USER_WRITER = "engine"
# RFC 7636 §4.2: BASE64URL(SHA256(verifier)), 43 characters.
_CODE_CHALLENGE = re.compile(r"^[A-Za-z0-9_-]{43}$")
_CODE_VERIFIER = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")
# What ``identity:SignIn`` records: a person's interactive sign-in (a relying
# party's authorization code exchanged, the built-in login's email code
# included) and how it ended, and the refresh of a session refused because its
# user is suspended or deleted. Never a token verification, a token exchange or
# a refresh that succeeds: the records follow sign-ins, not requests.
METHOD_CODE = "code"
METHOD_REFRESH = "refresh"
OUTCOME_SIGNED_IN = "signed_in"
OUTCOME_FAILED = "failed"


class EventEmitter(Protocol):
    """What identity needs of the event service: ``EventService.emit``."""

    def emit(self, event: Any) -> Any: ...


def _process_events() -> EventEmitter | None:
    from naas_abi_core.engine.context import get_default_event_service

    return get_default_event_service()


if TYPE_CHECKING:
    from naas_abi_core.services.identity.adapters.secondary.OIDCHttpBuiltinIdP import (
        IdPApp,
    )


class IdentityIAM(Protocol):
    """What identity needs of IAM: the owner, in this process."""

    def require(
        self,
        action: str,
        resource: str,
        *,
        not_found: Callable[[], BaseException] | None = None,
    ) -> None: ...

    def ensure_user(
        self,
        issuer: str,
        subject: str,
        *,
        provider: str | None = None,
        email: str | None = None,
        email_verified: bool = False,
        display_name: str | None = None,
    ) -> PrincipalRecord: ...

    def resolve_idp_groups(
        self, provider: str, claim_values: Iterable[str]
    ) -> list[str]: ...

    def claim_pending_grants(self, principal_id: str) -> list[Any]: ...

    def get_principal(self, principal_id: str) -> PrincipalRecord: ...

    def filter(self, action: str, resources: Iterable[str]) -> FilterResult: ...

    def identity_at(self, principal_id: str, issuer: str) -> str | None: ...


def _email(value: str) -> str:
    email = (value or "").strip().lower()
    if "@" not in email[1:-1] or len(email) > 320 or any(c.isspace() for c in email):
        raise ValueError(f"{value!r} is not an email address")
    return email


def _text(value: str | None) -> str | None:
    value = (value or "").strip()
    if len(value) > 200:
        raise ValueError("A name is at most 200 characters")
    return value or None


def _subject(value: str) -> str:
    """A provider's id for a user: never blank, never a path of its admin API."""
    subject = (value or "").strip()
    if (
        not subject
        or len(subject) > 255
        or any(c in subject for c in "/?#\\")
        or any(c.isspace() or not c.isprintable() for c in subject)
    ):
        raise ValueError(f"{value!r} is not a user id at the provider")
    return subject


def provider_resource(name: str) -> str:
    return resource_name(SERVICE, "provider", name)


class IdentityService(IIdentityService):
    def __init__(
        self,
        providers: Sequence[IdentityProvider],
        iam: IdentityIAM,
        http: OIDCHttpPort,
        *,
        default_provider: str | None = None,
        clock_skew_seconds: int = CLOCK_SKEW_SECONDS,
        jwks_cache_seconds: float = 300.0,
        discovery_cache_seconds: float = 3600.0,
        refetch_seconds: float = 30.0,
        clock: Callable[[], float] = time.time,
        provisioning: Mapping[str, ProvisioningPort] | None = None,
        events: EventEmitter | None = None,
    ) -> None:
        names = [p.name for p in providers]
        if len(set(names)) != len(names):
            raise ValueError("Provider names must be unique")
        issuers = [p.issuer for p in providers]
        if len(set(issuers)) != len(issuers):
            raise ValueError("Two providers cannot share an issuer")
        if default_provider is not None and default_provider not in names:
            raise ValueError(
                f"The default provider {default_provider!r} is not configured"
            )
        self._providers = {p.name: p for p in providers}
        # One adapter per provider's ``provisioning`` setting; a provider with
        # none configured is managed in the provider itself.
        self._provisioning: dict[str, ProvisioningPort] = {
            p.name: (provisioning or {}).get(p.name) or ProvisioningNone(p.name)
            for p in providers
        }
        self._iam = iam
        self._http = http
        self._default = default_provider
        self._clock = clock
        self._keys = {
            p.name: ProviderKeys(
                p,
                http,
                jwks_cache_seconds=jwks_cache_seconds,
                discovery_cache_seconds=discovery_cache_seconds,
                refetch_seconds=refetch_seconds,
                clock=clock,
            )
            for p in providers
        }
        self._verifier = TokenVerifier(
            list(self._keys.values()),
            clock_skew_seconds=clock_skew_seconds,
            clock=clock,
        )
        # Where sign-ins are recorded (``identity:SignIn``): the engine's event
        # service; None sends them to the process's, if any.
        self.events: EventEmitter | None = events

    # =========================================================================
    # Providers
    # =========================================================================

    @property
    def default_provider(self) -> str | None:
        return self._default

    def iam_listers(self) -> dict[tuple[str, str], ResourceLister]:
        """What IAM lists of this service for the policy builder: its providers.
        Read unchecked: IAM filters it as the caller (``list_resources``)."""
        return {
            (SERVICE, "provider"): named_lister(
                lambda query: [p.public() for p in self._providers.values()],
                lambda provider: provider_resource(provider.name),
                lambda provider: provider.name,
                lambda provider: provider.display_name,
            )
        }

    def list_providers(self) -> list[ProviderInfo]:
        allowed = set(
            self._iam.filter(
                "identity:ListProviders",
                [provider_resource(name) for name in self._providers],
            ).allowed
        )
        return [
            p.public()
            for name, p in self._providers.items()
            if provider_resource(name) in allowed
        ]

    def get_provider(self, name: str) -> ProviderInfo:
        return self._provider("identity:GetProvider", name).public()

    def metadata(self, name: str) -> ProviderMetadata:
        """The provider's discovery document (needs ``identity:GetProvider``)."""
        self._provider("identity:GetProvider", name)
        return self._keys[name].metadata()

    def attach_builtin_idp(
        self, app: IdPApp | None, admin: IdPApp | None = None
    ) -> bool:
        """Where requests to the built-in IdP go (over NATS, see
        ``OIDCHttpBuiltinIdP``): its ``idp`` app, and its ``admin`` app for
        provisioning. False when no provider is the built-in one."""
        from naas_abi_core.services.identity.adapters.secondary.OIDCHttpBuiltinIdP import (
            OIDCHttpBuiltinIdP,
        )
        from naas_abi_core.services.identity.adapters.secondary.ProvisioningBuiltinIdP import (
            ProvisioningBuiltinIdP,
        )

        if not isinstance(self._http, OIDCHttpBuiltinIdP):
            return False
        self._http.attach(app)
        for adapter in self._provisioning.values():
            if isinstance(adapter, ProvisioningBuiltinIdP):
                adapter.attach(admin)
        return True

    def warm_up(self) -> dict[str, str]:
        """Read every provider's discovery document and JWKS, for the boot log:
        provider name to an error, for each that could not be read."""
        failures: dict[str, str] = {}
        for name, keys in self._keys.items():
            try:
                keys.prefetch()
            except Exception as exc:  # noqa: BLE001 - reported, never fatal
                failures[name] = str(exc)
        return failures

    # =========================================================================
    # Tokens
    # =========================================================================

    def verify_token(
        self, token: str, *, nonce: str | None = None, client_id: str | None = None
    ) -> VerifiedToken:
        self._authorize_token("identity:VerifyToken", token)
        return self._verifier.verify(token, nonce=nonce, client_id=client_id)

    def authenticate(
        self, token: str, *, nonce: str | None = None
    ) -> AuthenticatedUser:
        self._authorize_token("identity:Authenticate", token)
        return self._authenticate(self._verifier.verify(token, nonce=nonce))

    def _authenticate(self, verified: VerifiedToken) -> AuthenticatedUser:
        """The verified token's IAM user: created on first sign-in, refused
        when suspended or deleted, with its groups claim mapped."""
        with as_service_account(USER_WRITER):
            record = self._iam.ensure_user(
                verified.issuer,
                verified.subject,
                provider=verified.provider,
                email=verified.email,
                email_verified=verified.email_verified,
                display_name=verified.display_name,
            )
            if record.status != "active":
                raise PrincipalSuspendedError(record.id, record.status)
            groups = (
                self._iam.resolve_idp_groups(verified.provider, verified.groups)
                if verified.groups
                else []
            )
            # What an invitation granted this email on this provider, once its
            # owner has signed in with it verified (IAM checks that itself).
            try:
                self._iam.claim_pending_grants(record.id)
            except Exception as exc:  # noqa: BLE001 - a valid sign-in stands; the grants wait
                logger.warning(f"Pending grants of {record.id} were not claimed: {exc}")
        return AuthenticatedUser(
            principal_id=record.id, token=verified, group_ids=tuple(groups)
        )

    def _record_sign_in(
        self,
        provider: str,
        *,
        method: str,
        outcome: str,
        subject: str | None = None,
        user_id: str | None = None,
        reason: str | None = None,
    ) -> None:
        """Record a sign-in (``identity:SignIn``): the provider, the person's id
        there and in IAM when known, how, with what outcome and, for a failure,
        its error code; never a token, an email or an error's message. Best
        effort: the sign-in stands whatever the event log does."""
        events = self.events if self.events is not None else _process_events()
        if events is None:
            return
        try:
            events.emit(
                SignInEvent(
                    provider=provider,
                    subject=subject,
                    user_id=user_id,
                    method=method,
                    outcome=outcome,
                    reason=reason,
                )
            )
        except Exception as exc:  # noqa: BLE001 - the sign-in is the source of truth
            logger.warning(f"IdentityService: failed to publish event: {exc}")

    def _record_refused(
        self,
        provider: str,
        method: str,
        error: IdentityError,
        verified: VerifiedToken | None,
    ) -> None:
        """A sign-in that failed (``failed``, with its code), or whose user was
        refused (the user's status: ``suspended``, ``deleted``)."""
        if isinstance(error, PrincipalSuspendedError):
            self._record_sign_in(
                provider,
                method=method,
                outcome=error.status,
                subject=verified.subject if verified is not None else None,
                user_id=error.principal_id,
            )
            return
        self._record_sign_in(
            provider,
            method=method,
            outcome=OUTCOME_FAILED,
            subject=verified.subject if verified is not None else None,
            reason=_failure_reason(error),
        )

    # =========================================================================
    # Provisioning (an invitation's first step)
    # =========================================================================

    def provision_user(
        self, provider: str, email: str, *, name: str | None = None
    ) -> ProvisionedUser:
        """Make sure the person exists at the provider.

        The caller needs ``identity:ProvisionUser`` on the provider, which is an
        administrator's: Nexus checks the inviting person's rights itself and
        calls as ``api``. ``NotImplementedError`` for a provider whose users are
        managed in the provider (``provisioning: none``).
        """
        self._provider("identity:ProvisionUser", provider)
        return self._provisioning[provider].ensure_user(_email(email), name=_text(name))

    def find_provisioned_user(
        self, provider: str, email: str
    ) -> ProvisionedUser | None:
        self._provider("identity:FindProvisionedUser", provider)
        return self._provisioning[provider].find_user(_email(email))

    def update_provisioned_user(
        self,
        provider: str,
        subject: str,
        *,
        name: str | None = None,
        disabled: bool | None = None,
    ) -> ProvisionedUser | None:
        """Rename the provider's user ``subject``, or disable or enable their
        sign-in there (a platform administrator's: ``identity:UpdateProvisionedUser``,
        Nexus calls as ``api`` on their behalf). A blank name changes nothing."""
        self._provider("identity:UpdateProvisionedUser", provider)
        return self._provisioning[provider].update_user(
            _subject(subject), name=_text(name), disabled=disabled
        )

    def delete_provisioned_user(self, provider: str, subject: str) -> bool:
        """Delete the provider's user ``subject`` (``identity:DeleteProvisionedUser``)."""
        self._provider("identity:DeleteProvisionedUser", provider)
        return self._provisioning[provider].delete_user(_subject(subject))

    def _authorize_token(self, action: str, token: str) -> IdentityProvider:
        """The provider whose issuer the token names, once the caller may
        ``action`` on it. An unconfigured issuer is refused as such."""
        issuer = _unverified_issuer(token)
        keys = self._verifier.provider_keys(issuer) if issuer else None
        if keys is None:
            raise TokenRejectedError(
                "unknown_issuer", f"No provider is configured for issuer {issuer!r}"
            )
        return self._provider(action, keys.provider.name)

    # =========================================================================
    # A relying party's sign-in (authorization code + PKCE)
    # =========================================================================

    def authorization_url(
        self,
        provider: str,
        *,
        redirect_uri: str,
        state: str,
        nonce: str,
        code_challenge: str,
        login_hint: str | None = None,
        prompt: str | None = None,
    ) -> str:
        configured = self._provider("identity:SignIn", provider)
        if not _CODE_CHALLENGE.match(code_challenge):
            raise ValueError("code_challenge must be an S256 challenge (RFC 7636)")
        if not state or not nonce:
            raise ValueError("A sign-in names a state and a nonce")
        metadata = self._keys[provider].metadata()
        if (
            metadata.code_challenge_methods
            and "S256" not in metadata.code_challenge_methods
        ):
            raise SignInError(
                "unsupported_pkce", f"Provider {provider} does not offer PKCE with S256"
            )
        params = {
            "response_type": "code",
            "client_id": configured.client_id,
            "redirect_uri": redirect_uri,
            "scope": " ".join(configured.scopes),
            "state": state,
            "nonce": nonce,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        if login_hint:
            params["login_hint"] = login_hint
        if prompt:
            params["prompt"] = prompt
        return _with_query(metadata.authorization_endpoint, params)

    def exchange_code(
        self,
        provider: str,
        *,
        code: str,
        code_verifier: str,
        redirect_uri: str,
        nonce: str,
    ) -> SignIn:
        configured = self._signing_in(provider)
        if not _CODE_VERIFIER.match(code_verifier):
            raise ValueError("code_verifier is not an RFC 7636 verifier")
        verified: VerifiedToken | None = None
        try:
            tokens = self._token_request(
                configured,
                {
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": redirect_uri,
                    "code_verifier": code_verifier,
                },
            )
            verified = self._verify_issued(configured, tokens, nonce=nonce)
            user = self._authenticate(verified)
        except IdentityError as exc:
            # The relying party was allowed the sign-in (above): what the person
            # did failed, or they are refused.
            self._record_refused(provider, METHOD_CODE, exc, verified)
            raise
        self._record_sign_in(
            provider,
            method=METHOD_CODE,
            outcome=OUTCOME_SIGNED_IN,
            subject=verified.subject,
            user_id=user.principal_id,
        )
        return self._sign_in(user, tokens)

    def refresh(
        self, provider: str, *, refresh_token: str, principal_id: str
    ) -> SignIn:
        """A session refreshed: not a sign-in, so not recorded, unless its user
        is refused as suspended or deleted (``identity:SignIn``, ``refresh``)."""
        configured = self._signing_in(provider)
        try:
            return self._refresh(configured, refresh_token, principal_id)
        except PrincipalSuspendedError as exc:
            self._record_refused(provider, METHOD_REFRESH, exc, None)
            raise

    def _refresh(
        self, configured: IdentityProvider, refresh_token: str, principal_id: str
    ) -> SignIn:
        tokens = self._token_request(
            configured,
            {"grant_type": "refresh_token", "refresh_token": refresh_token},
        )
        if tokens.refresh_token is None:
            # The provider keeps the refresh token it had issued.
            tokens = replace(tokens, refresh_token=refresh_token)
        if not tokens.id_token:
            # OIDC Core §12.2: a refresh response may omit the ID token. Then the
            # caller's ``principal_id`` is not taken on its word (#904 E5): the
            # provider's userinfo names the subject of the new access token, and
            # it must be the principal's at this provider.
            user = self._still_signed_in(configured, principal_id)
            if self._userinfo_subject(configured, tokens) != user.subject:
                raise SignInError(
                    "subject_changed", "The refresh token is another user's"
                )
            return self._sign_in(user, tokens)
        # A refreshed ID token names the same user.
        verified = self._verify_issued(configured, tokens, nonce=None)
        user = self._authenticate(verified)
        if user.principal_id != principal_id:
            raise SignInError(
                "subject_changed", "The refreshed token names another user"
            )
        return self._sign_in(user, tokens)

    def _userinfo_subject(self, provider: IdentityProvider, tokens: TokenSet) -> str:
        """The subject the provider's userinfo names for ``tokens``' access token:
        what binds a refresh that sends no ID token to its user. A provider with
        no userinfo endpoint, or that answers none, binds nothing: refused. Any
        failure here is final (``SignInError``), never ``ProviderUnavailableError``."""
        endpoint = self._keys[provider.name].metadata().userinfo_endpoint
        if not endpoint or not tokens.access_token:
            raise SignInError(
                "subject_unknown",
                f"Provider {provider.name} sent no ID token and has no userinfo",
            )
        try:
            status, body = self._http.get_userinfo(
                endpoint, access_token=tokens.access_token
            )
        except ProviderUnavailableError as exc:
            # The token endpoint has accepted the refresh token, and may have
            # rotated it: the old one is spent, so this is no "try again later"
            # (a retry would replay it). Final: the user signs in again.
            raise SignInError(
                "subject_unknown",
                f"Provider {provider.name}'s userinfo failed after the refresh: {exc}",
            ) from exc
        subject = body.get("sub") if status == 200 else None
        if not isinstance(subject, str) or not subject:
            raise SignInError(
                "subject_unknown",
                f"Provider {provider.name}'s userinfo named no subject (HTTP {status})",
            )
        return subject

    def _still_signed_in(
        self, provider: IdentityProvider, principal_id: str
    ) -> AuthenticatedUser:
        """The session's user, with no ID token to read: it must be an active IAM
        user of this provider's issuer. Its groups are not re-read (none came)."""
        with as_service_account(USER_WRITER):
            record = self._iam.get_principal(principal_id)
            # Its own identity, or one linked to it (a user of the built-in
            # login that moved to this provider).
            subject = (
                self._iam.identity_at(principal_id, provider.issuer)
                if record.kind == "user"
                else None
            )
        if record.kind != "user" or subject is None:
            raise SignInError(
                "subject_changed", "The session's user does not belong to this provider"
            )
        if record.status != "active":
            raise PrincipalSuspendedError(record.id, record.status)
        now = int(self._clock())
        token = VerifiedToken(
            provider=provider.name,
            issuer=provider.issuer,
            subject=subject,
            audience=(provider.client_id,),
            issued_at=now,
            expires_at=now + MAX_SESSION_TOKEN_SECONDS,
            email=record.email,
            email_verified=record.email_verified,
            display_name=record.display_name,
        )
        return AuthenticatedUser(principal_id=record.id, token=token)

    def revoke(self, provider: str, *, refresh_token: str) -> bool:
        configured = self._provider("identity:SignIn", provider)
        endpoint = self._keys[provider].metadata().revocation_endpoint
        if not endpoint:
            return False
        status, _ = self._http.post_form(
            endpoint,
            {
                "token": refresh_token,
                "token_type_hint": "refresh_token",
                **self._client_fields(configured),
            },
            basic_auth=self._basic_auth(configured),
        )
        return status == 200

    def end_session_url(
        self,
        provider: str,
        *,
        id_token_hint: str | None = None,
        post_logout_redirect_uri: str | None = None,
        state: str | None = None,
    ) -> str | None:
        configured = self._provider("identity:SignIn", provider)
        endpoint = self._keys[provider].metadata().end_session_endpoint
        if not endpoint:
            return None
        params = {"client_id": configured.client_id}
        if id_token_hint:
            params["id_token_hint"] = id_token_hint
        if post_logout_redirect_uri:
            params["post_logout_redirect_uri"] = post_logout_redirect_uri
        if state:
            params["state"] = state
        return _with_query(endpoint, params)

    # -- helpers ----------------------------------------------------------------

    def _token_request(
        self, provider: IdentityProvider, fields: Mapping[str, str]
    ) -> TokenSet:
        endpoint = self._keys[provider.name].metadata().token_endpoint
        status, body = self._http.post_form(
            endpoint,
            {**fields, **self._client_fields(provider)},
            basic_auth=self._basic_auth(provider),
        )
        if status != 200:
            error = body.get("error") if isinstance(body.get("error"), str) else None
            description = body.get("error_description")
            raise SignInError(
                error or f"http_{status}",
                description if isinstance(description, str) else None,
            )
        return _token_set(body)

    def _verify_issued(
        self, provider: IdentityProvider, tokens: TokenSet, *, nonce: str | None
    ) -> VerifiedToken:
        if not tokens.id_token:
            raise SignInError(
                "no_id_token", f"Provider {provider.name} sent no ID token"
            )
        return self._verifier.verify(
            tokens.id_token, nonce=nonce, provider=provider.name
        )

    def _sign_in(self, user: AuthenticatedUser, tokens: TokenSet) -> SignIn:
        now = int(self._clock())
        refresh_at = min(user.token.expires_at, now + MAX_SESSION_TOKEN_SECONDS)
        return SignIn(user=user, tokens=tokens, refresh_at=refresh_at)

    @staticmethod
    def _client_fields(provider: IdentityProvider) -> dict[str, str]:
        # A confidential client authenticates with HTTP Basic; a public one
        # names itself in the form (RFC 6749 §2.3.1, §3.2.1).
        return {} if provider.client_secret else {"client_id": provider.client_id}

    @staticmethod
    def _basic_auth(provider: IdentityProvider) -> tuple[str, str] | None:
        if not provider.client_secret:
            return None
        # RFC 6749 §2.3.1: both are form-urlencoded before the Basic encoding.
        return (quote_plus(provider.client_id), quote_plus(provider.client_secret))

    def _signing_in(self, name: str) -> IdentityProvider:
        """The provider of a code exchange or a refresh, which resolve (and may
        create) the IAM user: the caller needs ``SignIn`` and ``Authenticate``."""
        configured = self._provider("identity:SignIn", name)
        self._provider("identity:Authenticate", name)
        return configured

    def _provider(self, action: str, name: str) -> IdentityProvider:
        def not_found() -> UnknownProviderError:
            return UnknownProviderError(f"Provider {name!r} not found")

        if not isinstance(name, str) or not _PROVIDER_NAME.match(name):
            raise not_found()
        self._iam.require(action, provider_resource(name), not_found=not_found)
        provider = self._providers.get(name)
        if provider is None:
            raise not_found()
        return provider


def _failure_reason(error: IdentityError) -> str:
    """A failed sign-in's code, never its message (which can echo values): the
    provider's OAuth error, the token check that refused, else the kind."""
    if isinstance(error, SignInError):
        return error.error
    if isinstance(error, TokenRejectedError):
        return error.reason
    return type(error).__name__


# The configured name pattern (EngineConfiguration_Identity).
_PROVIDER_NAME = re.compile(r"^[a-z0-9-]{1,32}$")


def _unverified_issuer(token: str) -> str | None:
    try:
        issuer = jwt.decode(token, options={"verify_signature": False}).get("iss")
    except Exception:  # noqa: BLE001 - verify() reports the malformed token
        raise TokenRejectedError("malformed", "Not a signed JWT") from None
    return issuer if isinstance(issuer, str) else None


def _token_set(body: Mapping[str, object]) -> TokenSet:
    def text(key: str) -> str | None:
        value = body.get(key)
        return value if isinstance(value, str) and value else None

    expires_in = body.get("expires_in")
    if isinstance(expires_in, str) and expires_in.isdigit():
        expires_in = int(expires_in)
    return TokenSet(
        id_token=text("id_token"),
        access_token=text("access_token"),
        refresh_token=text("refresh_token"),
        expires_in=expires_in if isinstance(expires_in, int) else None,
        token_type=text("token_type"),
        scope=text("scope"),
    )


def _with_query(url: str, params: Mapping[str, str]) -> str:
    parts = urlsplit(url)
    query = urlencode(params)
    return urlunsplit(
        parts._replace(query=f"{parts.query}&{query}" if parts.query else query)
    )

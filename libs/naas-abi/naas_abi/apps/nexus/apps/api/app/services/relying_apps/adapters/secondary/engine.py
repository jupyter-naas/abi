"""The engine's IAM and identity service, as the relying apps' exchange calls them.

Blocking calls (the service runs them in worker threads), each as ``api``. A
serving engine's IAM checks a service key in process (``authenticate_key``); a
client-role engine's has no such call over NATS, so the key is exchanged where
every module exchanges its own (``abi.iam.v1.token``), which names its service
account: either way IAM, never Nexus, reads the key.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.relying_apps.port import (
    ClientAccount,
    InvalidClient,
    InvalidGrant,
    RelyingAppEngine,
    RelyingAppsUnavailable,
)
from naas_abi_core import logger
from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    service_account,
    use_call_context,
    user,
)
from naas_abi_core.engine.nats_auth import (
    RELYING_APP_AUDIENCE,
    InvalidServiceTokenError,
    IssuedToken,
)
from naas_abi_core.services.iam.IAMPorts import (
    TOKEN_TYPE_SESSION,
    KeyRefusedError,
    PermissionDeniedError,
    TokenExchange,
)
from naas_abi_core.services.identity.IdentityPorts import (
    IdentityError,
    IIdentityService,
    ProviderUnavailableError,
    UnknownProviderError,
    VerifiedToken,
)

NEXUS_IDENTITY = "api"


class EngineRelyingApps(RelyingAppEngine):
    def __init__(
        self,
        iam: Callable[[], Any | None],
        identity: Callable[[], IIdentityService | None],
        nats_url: Callable[[], str | None] | None = None,
    ) -> None:
        self._iam = iam
        self._identity = identity
        self._nats_url = nats_url or (lambda: None)

    def _iam_service(self) -> Any:
        iam = self._iam()
        if iam is None:
            raise RelyingAppsUnavailable("no engine IAM")
        return iam

    # -- the app ---------------------------------------------------------------------

    def authenticate_client(self, key: str) -> ClientAccount:
        iam = self._iam_service()
        try:
            authenticate = getattr(iam, "authenticate_key", None)
            if callable(authenticate):
                principal, _ = authenticate(key)
                return ClientAccount(id=principal.id, name=principal.name or "")
            return self._over_nats(key)
        except (KeyRefusedError, ValueError):
            raise InvalidClient("the service key is refused") from None

    def _over_nats(self, key: str) -> ClientAccount:
        url = self._nats_url()
        if not url:
            raise RelyingAppsUnavailable("no engine to check the service key")
        from naas_abi_core.engine import nats_credentials

        try:
            issued = nats_credentials.exchange_key(url, key)
        except InvalidServiceTokenError as exc:  # what KeyExchangeError makes
            if exc.__cause__ is not None:  # the engine did not answer
                raise RelyingAppsUnavailable("the engine cannot check the key") from None
            raise InvalidClient("the service key is refused") from None
        # Only a service key is exchanged there (abi_sk_, checked by IAM).
        if not issued.name or not issued.principal_id:
            raise InvalidClient("the key is no service account's")
        return ClientAccount(id=issued.principal_id, name=issued.name)

    # -- the person ------------------------------------------------------------------

    def provider_client_id(self, provider: str) -> str | None:
        identity = self._identity()
        if identity is None:
            raise RelyingAppsUnavailable("no identity service")
        try:
            with as_service_account(NEXUS_IDENTITY):
                return identity.get_provider(provider).client_id
        except UnknownProviderError:
            return None

    def verify_id_token(self, token: str, *, client_id: str) -> VerifiedToken:
        identity = self._identity()
        if identity is None:
            raise RelyingAppsUnavailable("no identity service")
        try:
            with as_service_account(NEXUS_IDENTITY):
                return identity.verify_token(token, client_id=client_id)
        except ProviderUnavailableError as exc:
            raise RelyingAppsUnavailable("the identity provider cannot be reached") from exc
        except IdentityError as exc:
            raise InvalidGrant(f"the ID token is refused ({type(exc).__name__})") from None

    def user_is_active(self, principal_id: str) -> bool:
        iam = self._iam_service()
        with as_service_account(NEXUS_IDENTITY):
            record = iam.resolve_user(principal_id)
        return record is not None and record.kind == "user" and record.status == "active"

    def allows_any(
        self,
        user_id: str,
        pairs: Sequence[tuple[str, str]],
        scope: Sequence[dict[str, Any]],
    ) -> bool:
        iam = self._iam_service()
        # As every request of the token will be decided: api for the person,
        # narrowed to the app's scope.
        context = CallContext(
            principal=service_account(NEXUS_IDENTITY),
            on_behalf_of=user(user_id),
            scope=tuple(dict(s) for s in scope),
        )
        with use_call_context(context):
            return any(iam.authorize(action, resource).allowed for action, resource in pairs)

    def issue(
        self,
        user_id: str,
        *,
        app_id: str,
        scope: Sequence[dict[str, Any]],
        ttl_seconds: int,
    ) -> IssuedToken:
        iam = self._iam_service()
        try:
            with as_service_account(NEXUS_IDENTITY):
                return iam.exchange_token(
                    TokenExchange(
                        subject_token=user_id,
                        subject_token_type=TOKEN_TYPE_SESSION,
                        audience=RELYING_APP_AUDIENCE,
                        resource=app_id,
                        scope=[dict(s) for s in scope],
                        ttl_seconds=ttl_seconds,
                    )
                )
        except KeyRefusedError:
            raise InvalidGrant(f"IAM refuses {user_id} (suspended or deleted)") from None
        except PermissionDeniedError as exc:
            logger.warning(f"IAM refused api a relying app's token: {exc}")
            raise InvalidGrant("IAM refused the token") from None

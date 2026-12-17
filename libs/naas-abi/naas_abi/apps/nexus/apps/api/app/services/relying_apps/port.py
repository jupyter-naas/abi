"""Ports of the relying apps' token exchange (#2046)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from naas_abi_core.engine.nats_auth import IssuedToken
from naas_abi_core.services.identity.IdentityPorts import VerifiedToken


class RelyingAppError(Exception):
    """Base of the exchange's refusals. Their messages are for the log, never
    for the caller: the token endpoint answers with the OAuth code alone."""


class InvalidClient(RelyingAppError):
    """The app is not registered, or its key is not the key of its account."""


class InvalidGrant(RelyingAppError):
    """The person's token, or the person, gets nothing: the token is not the
    app's or not valid, the person is unknown, invited, suspended, deleted, or
    allowed nothing the app reaches."""


class RelyingAppsUnavailable(RelyingAppError):
    """The engine's IAM or identity service is not there to decide."""


class TooManyGrants(RelyingAppError):
    """An authenticated app has had too many refused grants of one person (or,
    when the person is unknown, of anyone) in the window: answered 429."""

    def __init__(self, message: str, retry_after: int) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class GrantAttempts(ABC):
    """The refused grants of an authenticated app, counted per person (the
    verified ``(issuer, sub)``), else per app with a higher limit. Never per
    address: every exchange of a portal comes from its server, and one person's
    refusals must not lock the others out."""

    @abstractmethod
    async def ensure(self, key: str, *, person: bool) -> None:
        """``TooManyGrants`` when ``key`` is over its limit (a person's, or an app's
        when ``person`` is False)."""

    @abstractmethod
    async def record(self, key: str) -> None:
        """Count one refused grant against ``key``."""


@dataclass(frozen=True)
class ClientAccount:
    """The service account a valid key belongs to."""

    id: str
    name: str


@dataclass(frozen=True)
class NexusUser:
    """The Nexus account of an identity: ``id`` is what sessions and tokens name."""

    id: str
    principal_id: str
    status: str
    deleted: bool = False


class RelyingAppEngine(ABC):
    """What the exchange asks of the engine (IAM and identity), as ``api``."""

    @abstractmethod
    def authenticate_client(self, key: str) -> ClientAccount:
        """The active service account of a valid ``abi_sk_`` key; ``InvalidClient``
        for any other (unknown, revoked, expired, a user's, a suspended account)."""

    @abstractmethod
    def provider_client_id(self, provider: str) -> str | None:
        """The client id the engine signs Nexus in with at ``provider``; None for
        a provider the engine does not have."""

    @abstractmethod
    def verify_id_token(self, token: str, *, client_id: str) -> VerifiedToken:
        """The ID token, verified against its provider for the app's client
        (issuer, signature, ``aud``/``azp``, lifetime); ``InvalidGrant`` otherwise.
        No IAM side effect: nobody is created."""

    @abstractmethod
    def user_is_active(self, principal_id: str) -> bool:
        """The IAM user exists and is neither suspended nor deleted."""

    @abstractmethod
    def allows_any(
        self,
        user_id: str,
        pairs: Sequence[tuple[str, str]],
        scope: Sequence[dict[str, Any]],
    ) -> bool:
        """Whether the user (as their requests name them: the Nexus id), narrowed
        to ``scope``, may at least one ``(action, resource)`` of ``pairs``."""

    @abstractmethod
    def issue(
        self,
        user_id: str,
        *,
        app_id: str,
        scope: Sequence[dict[str, Any]],
        ttl_seconds: int,
    ) -> IssuedToken:
        """The person's token for the app (``abi:delegated:relying-app``), as
        ``api`` vouching for them."""


class RelyingAppUsers(ABC):
    """Nexus's accounts, by the identity a provider vouches for."""

    @abstractmethod
    async def user_by_identity(self, issuer: str, subject: str) -> NexusUser | None:
        """The account of ``(issuer, sub)``, as the sign-in recorded it; never created."""

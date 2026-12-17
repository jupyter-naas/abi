"""The relying apps Nexus serves: third-party web apps that sign a person in at
an identity provider the engine trusts and call the OpenAI gateway as them (#2046).

An app is registered in the configuration (``relying_apps`` in the Nexus settings,
next to ``idp_client_origins``), never at run time:

* ``id``: the app, as the tokens name it (``resource``) and as it names itself at
  the token endpoint (``client_id``);
* ``provider`` and ``client_id``: the identity provider it signs people in at
  (``identity.providers[].name``) and its own client there (the app's id by
  default). The provider registers that client itself: the built-in IdP from its
  configuration (``clients``) or its admin API (``POST /clients``), authorization
  code with PKCE;
* ``redirect_uris``: where the provider sends the browser back. Their origins may
  sign in at the built-in IdP's route (``/idp``), and its ``/authorize`` takes no
  other redirect URI for the app's client;
* ``service_account``: the IAM service account whose key (``abi_sk_``) the app
  authenticates with at the token endpoint;
* ``scope``: Allow statements, the most the app ever reaches. A token of a person
  for the app holds the person's rights within it;
* ``admits``: what a person must be allowed (within the scope) to get a token at
  all, as ``(action, resource)`` pairs, any one of them; by default every pair of
  the scope that names no pattern.

Validated when the settings load: a configuration that would let an app reach
more than it says, or admit everyone, does not load.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

APP_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
_CLIENT_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_PROVIDER = re.compile(r"^[a-z0-9-]{1,32}$")
_LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
# A statement lists at most this many patterns (IAM's limit for a scope).
_PATTERNS = 64


class ScopeStatement(BaseModel):
    """One Allow statement of the app's scope (the token's ``abi_scope``)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    effect: Literal["Allow"] = "Allow"
    actions: tuple[str, ...] = Field(min_length=1, max_length=_PATTERNS)
    resources: tuple[str, ...] = Field(min_length=1, max_length=_PATTERNS)

    @field_validator("actions", "resources")
    @classmethod
    def _patterns(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        for pattern in value:
            if not pattern or pattern != pattern.strip():
                raise ValueError("a pattern is a non-empty string without spaces around it")
        return value

    def as_claim(self) -> dict[str, Any]:
        return {
            "effect": "Allow",
            "actions": list(self.actions),
            "resources": list(self.resources),
        }


class Admission(BaseModel):
    """An action on a resource a person must be allowed to use the app."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    action: str = Field(min_length=1)
    resource: str = Field(min_length=1)


def _is_pattern(value: str) -> bool:
    return "*" in value or "?" in value or "${" in value


class RelyingAppConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    name: str = ""
    provider: str
    client_id: str | None = None
    redirect_uris: tuple[str, ...] = Field(min_length=1, max_length=16)
    service_account: str = Field(min_length=1, max_length=128)
    scope: tuple[ScopeStatement, ...] = Field(min_length=1, max_length=32)
    admits: tuple[Admission, ...] = ()
    enabled: bool = True

    @field_validator("id")
    @classmethod
    def _id(cls, value: str) -> str:
        if not APP_ID.match(value):
            raise ValueError("an app id is lowercase letters, digits and dashes (64 at most)")
        return value

    @field_validator("provider")
    @classmethod
    def _provider(cls, value: str) -> str:
        if not _PROVIDER.match(value):
            raise ValueError("provider is the name of one of identity.providers")
        return value

    @field_validator("client_id")
    @classmethod
    def _client(cls, value: str | None) -> str | None:
        if value is not None and not _CLIENT_ID.match(value):
            raise ValueError("client_id is the app's client id at its provider")
        return value

    @field_validator("redirect_uris")
    @classmethod
    def _redirect_uris(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        for uri in value:
            parts = urlsplit(uri)
            local = parts.hostname in _LOCAL_HOSTS
            if parts.scheme != "https" and not (parts.scheme == "http" and local):
                raise ValueError(f"{uri!r}: a redirect URI is https (http on localhost only)")
            if not parts.netloc or parts.fragment or parts.username or parts.password:
                raise ValueError(f"{uri!r}: an absolute URL, with no fragment or user")
        return value

    @model_validator(mode="after")
    def _scope_and_admission(self) -> RelyingAppConfig:
        from naas_abi_core.services.iam.tokens import normalize_scope

        # The scope as IAM will read it, refused now rather than at every exchange.
        normalize_scope([s.as_claim() for s in self.scope])
        if not self.admission():
            raise ValueError(
                f"relying app {self.id}: admits nobody. Name what a person must be "
                "allowed (admits), or a scope statement without patterns"
            )
        for pair in self.admits:
            if not any(_reaches(s, pair.action, pair.resource) for s in self.scope):
                raise ValueError(
                    f"relying app {self.id}: {pair.action} on {pair.resource} is outside its scope"
                )
        return self

    # -- what the rest reads ---------------------------------------------------

    @property
    def idp_client_id(self) -> str:
        """The app's client at its provider: the ``aud`` of the tokens issued to it."""
        return self.client_id or self.id

    @property
    def origins(self) -> tuple[str, ...]:
        found: dict[str, None] = {}
        for uri in self.redirect_uris:
            parts = urlsplit(uri)
            found[f"{parts.scheme}://{parts.netloc}"] = None
        return tuple(found)

    def scope_claim(self) -> list[dict[str, Any]]:
        return [s.as_claim() for s in self.scope]

    def admission(self) -> tuple[tuple[str, str], ...]:
        """The ``(action, resource)`` pairs one of which a person must be allowed."""
        if self.admits:
            return tuple((a.action, a.resource) for a in self.admits)
        return tuple(
            (action, resource)
            for statement in self.scope
            for action in statement.actions
            for resource in statement.resources
            if not _is_pattern(action) and not _is_pattern(resource)
        )


def _reaches(statement: ScopeStatement, action: str, resource: str) -> bool:
    from fnmatch import fnmatchcase

    return any(fnmatchcase(action, a) for a in statement.actions) and any(
        fnmatchcase(resource, r) for r in statement.resources
    )


def validate_relying_apps(
    apps: Iterable[Any], *, providers: Iterable[Any] | None = None
) -> list[RelyingAppConfig]:
    """The configured apps, each validated, with no two sharing an id, a client
    at one provider, or a service account (the key names one app).

    With the engine's ``providers`` (``ProviderInfo``: name, client_id), known
    once the engine is up (Nexus's start), also: each app names one of them, and
    its client there is not the provider's own (Nexus's), whose ID tokens would
    otherwise be the app's."""
    parsed = [
        a if isinstance(a, RelyingAppConfig) else RelyingAppConfig.model_validate(a) for a in apps
    ]
    for what, key in (
        ("id", lambda a: a.id),
        ("client", lambda a: (a.provider, a.idp_client_id)),
        ("service account", lambda a: a.service_account),
    ):
        seen: set[Any] = set()
        for app in parsed:
            value = key(app)
            if value in seen:
                raise ValueError(f"relying_apps: two apps share a {what} ({value})")
            seen.add(value)
    if providers is not None:
        own = {p.name: p.client_id for p in providers}
        for app in parsed:
            if app.provider not in own:
                raise ValueError(
                    f"relying app {app.id}: no identity provider {app.provider!r} "
                    f"(identity.providers: {', '.join(sorted(own)) or 'none'})"
                )
            if app.idp_client_id == own[app.provider]:
                raise ValueError(
                    f"relying app {app.id}: its client at {app.provider} is Nexus's own "
                    "(the provider's client_id); register a client of its own there"
                )
    return parsed


def registered(apps: Sequence[RelyingAppConfig] | None = None) -> tuple[RelyingAppConfig, ...]:
    """The enabled apps of the settings (or of ``apps``)."""
    if apps is None:
        from naas_abi.apps.nexus.apps.api.app.core.config import settings

        apps = getattr(settings, "relying_apps", ()) or ()
    return tuple(a for a in apps if a.enabled)


def app_named(
    app_id: str | None, apps: Sequence[RelyingAppConfig] | None = None
) -> RelyingAppConfig | None:
    """The enabled app whose id is ``app_id``."""
    if not app_id:
        return None
    return next((a for a in registered(apps) if a.id == app_id), None)


def app_of_account(
    account: str, apps: Sequence[RelyingAppConfig] | None = None
) -> RelyingAppConfig | None:
    """The enabled app a service account authenticates."""
    return next((a for a in registered(apps) if a.service_account == account), None)


def app_of_client(
    client_id: str | None, apps: Sequence[RelyingAppConfig] | None = None
) -> RelyingAppConfig | None:
    """The enabled app whose client at its provider is ``client_id``."""
    if not client_id:
        return None
    return next((a for a in registered(apps) if a.idp_client_id == client_id), None)


def redirect_origins(apps: Sequence[RelyingAppConfig] | None = None) -> list[str]:
    """The origins of every enabled app's redirect URIs (``/idp`` lets them sign in)."""
    return list(dict.fromkeys(o for a in registered(apps) for o in a.origins))

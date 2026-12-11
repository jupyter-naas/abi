"""The provider's configuration.

``IdPConfiguration`` is the module's ``Configuration``: ``python -m naas_abi_idp``
builds it from the environment (``from_environment``), ``naas_abi_sdk.module_runner``
from a JSON file. Nothing here is a secret except a client's ``secret``, which
the provider hashes when it seeds the client and never stores in clear.
"""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from naas_abi_sdk.module import ModuleConfiguration

log = logging.getLogger(__name__)

# The access and ID tokens of a provider live ten minutes at most.
MAX_TOKEN_SECONDS = 600
CLIENT_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
GRANT_TYPES = ("authorization_code", "refresh_token", "client_credentials")
DEFAULT_SCOPES = ("openid", "email", "profile", "groups", "offline_access")
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


def check_redirect_uri(uri: str) -> None:
    """A redirect (or post-logout) URI the provider may send a browser to: an
    absolute https URL with no fragment, http on localhost only. ``ValueError``
    otherwise. Admin-made and configured clients are checked alike."""
    parts = urlsplit(uri if isinstance(uri, str) else "")
    if parts.scheme not in ("https", "http") or not parts.hostname or parts.fragment:
        raise ValueError(f"Invalid redirect URI {uri!r}")
    if parts.scheme == "http" and parts.hostname not in LOCAL_HOSTS:
        raise ValueError(f"A redirect URI is https (http on localhost only): {uri!r}")


def _image_url(value: str, name: str) -> None:
    """An https URL or a path on this origin: never http (the mail has no CSP
    to block it) and never a scheme-relative ``//host``."""
    parts = urlsplit(value)
    if parts.scheme == "https" and parts.netloc:
        return
    if not parts.scheme and not parts.netloc and not value.startswith("//"):
        return
    raise ValueError(f"branding.{name} is an https URL or a path")


@dataclass
class Branding:
    """How the login page and the mail look. Every field is optional text; the
    page escapes it, and only ``https`` (or same-origin) images load."""

    # The defaults are those of the Nexus login page (its tenant settings), so
    # the two look alike when neither is branded.
    app_name: str = "ABI"
    primary_color: str = "#22c55e"
    # The button on hover; None darkens the primary color.
    accent_color: str | None = None
    background_color: str = "#ffffff"
    card_color: str = "#ffffff"
    input_color: str = "#f4f4f4"
    text_color: str = "#1a1a1a"
    border_radius: int = 0
    logo_url: str | None = None
    # The tab icon (``<link rel="icon">``): an https URL or a path on this origin.
    favicon_url: str | None = None
    footer_text: str = ""
    tab_title: str | None = None

    def __post_init__(self) -> None:
        for name in (
            "primary_color",
            "accent_color",
            "background_color",
            "card_color",
            "input_color",
            "text_color",
        ):
            value = getattr(self, name)
            if value is None and name == "accent_color":
                continue
            if not re.fullmatch(r"#[0-9a-fA-F]{3,8}", value):
                raise ValueError(f"branding.{name} is a hex color such as #22c55e")
        if not 0 <= int(self.border_radius) <= 48:
            raise ValueError("branding.border_radius is 0 to 48")
        if self.logo_url is not None and urlsplit(self.logo_url).scheme == "http":
            # Accepted by older releases: dropped, not fatal, so the provider
            # still starts. The mail has no CSP to block an http image.
            log.warning(
                "branding.logo_url %s is http: the logo is left out (https or a path)",
                self.logo_url,
            )
            self.logo_url = None
        if self.logo_url is not None:
            _image_url(self.logo_url, "logo_url")
        if self.favicon_url is not None:
            _image_url(self.favicon_url, "favicon_url")

    @classmethod
    def of(
        cls, value: Mapping[str, Any] | None, base: Branding | None = None
    ) -> Branding:
        fields = dict((base or cls()).__dict__)
        fields.update(value or {})
        return cls(**fields)


@dataclass
class ClientConfiguration:
    """A relying party the provider seeds at start (ABI itself, for one)."""

    client_id: str
    # Plain secret; None makes a public client (PKCE only). Hashed when seeded.
    secret: str | None = field(default=None, repr=False)
    redirect_uris: list[str] = field(default_factory=list)
    grant_types: list[str] = field(
        default_factory=lambda: ["authorization_code", "refresh_token"]
    )
    scopes: list[str] = field(default_factory=lambda: list(DEFAULT_SCOPES))
    name: str = ""
    # Where ``/logout`` may send the browser back to, matched exactly.
    post_logout_redirect_uris: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not CLIENT_ID.match(self.client_id):
            raise ValueError(f"Invalid client id {self.client_id!r}")
        unknown = sorted(set(self.grant_types) - set(GRANT_TYPES))
        if unknown:
            raise ValueError(f"Unknown grant types {unknown}")
        if "authorization_code" in self.grant_types and not self.redirect_uris:
            raise ValueError(f"Client {self.client_id}: redirect_uris are required")
        for uri in [*self.redirect_uris, *self.post_logout_redirect_uris]:
            check_redirect_uri(uri)
        if "client_credentials" in self.grant_types and not self.secret:
            raise ValueError(
                f"Client {self.client_id}: client_credentials needs a secret"
            )


@dataclass
class IdPConfiguration(ModuleConfiguration):
    # The public issuer URL, path included: https://<host>/idp. Stable: it is
    # in every token and in the configuration of every relying party.
    issuer: str = ""
    clients: list[ClientConfiguration] = field(default_factory=list)
    branding: Branding = field(default_factory=Branding)
    # Overrides by email domain, shown once the address is known (an organization's
    # people see their organization's page).
    domain_branding: dict[str, Branding] = field(default_factory=dict)
    # The sender of the sign-in mail. Empty: the engine's email adapter sends
    # from its own configured sender (Outlook's ``user``, the ``from_email`` of
    # SMTP / SES / SendGrid), the one mailbox a deployment already set up.
    # ABI_IDP_FROM_EMAIL overrides it.
    from_email: str = ""
    from_name: str | None = None
    # A local stack's catch-all mailbox (Mailpit, say): the code page links to it.
    # http(s) only, http included since a local mailbox has no TLS. Unset in
    # production: the page then says nothing about it.
    mailbox_url: str | None = None

    # Sign-in codes.
    code_length: int = 8
    code_ttl_seconds: int = 900
    # Wrong guesses a code takes before it is void. A code belongs to the
    # sign-in that asked for it: guesses from elsewhere never reach it.
    max_attempts: int = 5
    # Live codes per sign-in; a new one replaces the oldest.
    max_active_codes: int = 2
    # Wrong guesses one client makes for one address over
    # ``failure_window_seconds``; past it that client is refused for that
    # address until its oldest failure leaves the window. Others are not.
    max_failures: int = 10
    # Wrong guesses for one address from every client together over the same
    # window; past it each code takes one guess. Nobody is refused.
    max_failures_per_address: int = 100
    failure_window_seconds: int = 86400
    # Failures per address and per client IP, and the window they count in.
    rate_limit_window_seconds: int = 300
    # Code mails per window: one client's for an address, and those of every
    # browser not known to the address together (a known browser, one that
    # signed in as the address before, is never refused by them).
    rate_limit_email_sends: int = 5
    rate_limit_email_sends_per_address: int = 10
    # The same over ``failure_window_seconds``: what a mailbox can be sent a day.
    rate_limit_email_sends_per_address_per_day: int = 50
    # Code mails one client asks for one address over ``failure_window_seconds``.
    rate_limit_email_sends_per_window: int = 20
    rate_limit_ip_attempts: int = 20
    # Code requests per client IP: loose, since a proxy's address is every
    # user's when it is not trusted to forward the real one.
    rate_limit_ip_sends: int = 100
    # Sign-ins started per client (``/authorize`` saving a request) per window:
    # as loose as ``rate_limit_ip_sends``, for the same shared-proxy reason.
    rate_limit_authorize: int = 100
    # Failed client authentications (``/token``, ``/revoke``) per client per window.
    # Tight on purpose: only failures count, and the clients are servers with a
    # secret, which a shared proxy's users do not fail in numbers.
    rate_limit_client_auth_failures: int = 20
    # How long a browser stays known to the addresses it signed in as.
    device_days: int = 90
    # The mail of a code leaves in the background, so the answer's timing does
    # not tell registered addresses apart. Off for a caller that wants the error.
    background_mail: bool = True
    # Self-registration with just an email (Nexus's magic_link_allow_signup).
    signup_enabled: bool = False
    password_login_enabled: bool = False

    # Tokens and sessions.
    access_token_seconds: int = MAX_TOKEN_SECONDS
    id_token_seconds: int = MAX_TOKEN_SECONDS
    refresh_token_days: int = 30
    # A refresh token family ends this long after its sign-in, rotations or not.
    refresh_token_max_days: int = 90
    session_hours: int = 8
    # Provider sessions per user; a new one ends the oldest past it.
    max_sessions_per_user: int = 10
    authorization_code_seconds: int = 60
    authorization_request_seconds: int = 900
    key_rotation_days: int = 30
    # The HMAC key of sign-in codes rotates too; the old one stays a code's life.
    code_key_rotation_days: int = 30
    groups_claim: str = "groups"
    # The request header Nexus sets to the client's address, which it
    # determined itself (the trusted route overwrites any a browser sends).
    client_ip_header: str = "x-abi-client-ip"

    def __post_init__(self) -> None:
        self.clients = [
            c if isinstance(c, ClientConfiguration) else ClientConfiguration(**c)
            for c in self.clients
        ]
        if isinstance(self.branding, Mapping):
            self.branding = Branding.of(self.branding)
        self.domain_branding = {
            domain.lower(): b
            if isinstance(b, Branding)
            else Branding.of(b, self.branding)
            for domain, b in self.domain_branding.items()
        }
        if self.issuer:
            parts = urlsplit(self.issuer)
            local = parts.hostname in LOCAL_HOSTS
            if parts.scheme != "https" and not (parts.scheme == "http" and local):
                raise ValueError("issuer is an https URL (http on localhost only)")
            if parts.query or parts.fragment or self.issuer.endswith("/"):
                raise ValueError("issuer is a bare URL without a trailing slash")
        if self.mailbox_url is not None:
            self.mailbox_url = self.mailbox_url.strip() or None
        if self.mailbox_url is not None:
            parts = urlsplit(self.mailbox_url)
            if parts.scheme not in ("http", "https") or not parts.hostname:
                raise ValueError("mailbox_url is an http(s) URL")
        for name in ("access_token_seconds", "id_token_seconds"):
            if not 60 <= getattr(self, name) <= MAX_TOKEN_SECONDS:
                raise ValueError(f"{name} is 60 to {MAX_TOKEN_SECONDS}")
        if not 4 <= self.code_length <= 10:
            raise ValueError("code_length is 4 to 10")
        if self.max_attempts < 1 or self.max_active_codes < 1:
            raise ValueError("max_attempts and max_active_codes are at least 1")
        if (
            self.max_failures < 1
            or self.max_failures_per_address < 1
            or self.rate_limit_email_sends_per_window < 1
            or self.rate_limit_email_sends_per_address < 1
        ):
            raise ValueError(
                "max_failures, max_failures_per_address, "
                "rate_limit_email_sends_per_window and "
                "rate_limit_email_sends_per_address are at least 1"
            )
        for name in (
            "rate_limit_email_sends_per_address_per_day",
            "rate_limit_authorize",
            "rate_limit_client_auth_failures",
            "device_days",
            "refresh_token_max_days",
            "max_sessions_per_user",
            "code_key_rotation_days",
        ):
            if getattr(self, name) < 1:
                raise ValueError(f"{name} is at least 1")
        if self.failure_window_seconds < self.rate_limit_window_seconds:
            raise ValueError(
                "failure_window_seconds is at least rate_limit_window_seconds"
            )

    def branding_for(self, email: str | None) -> Branding:
        domain = email.rsplit("@", 1)[-1].lower() if email and "@" in email else ""
        return self.domain_branding.get(domain, self.branding)

    @classmethod
    def from_environment(cls, env: Mapping[str, str] | None = None) -> IdPConfiguration:
        """Read ``ABI_IDP_*`` (and ``ABI_IDP_CONFIG``, a JSON file of any field).

        ``ABI_IDP_ISSUER`` is required; ``ABI_IDP_CLIENT_ID`` with
        ``ABI_IDP_CLIENT_SECRET``, ``ABI_IDP_REDIRECT_URIS`` and
        ``ABI_IDP_POST_LOGOUT_REDIRECT_URIS`` (comma-separated) seed the client
        ABI signs in with.
        """
        env = os.environ if env is None else env
        data: dict[str, Any] = {}
        path = env.get("ABI_IDP_CONFIG", "").strip()
        if path:
            with open(path, encoding="utf-8") as file:
                data = json.load(file)
        if env.get("ABI_IDP_ISSUER"):
            data["issuer"] = env["ABI_IDP_ISSUER"].strip()
        client_id = env.get("ABI_IDP_CLIENT_ID", "").strip()
        if client_id:
            data.setdefault("clients", []).append(
                {
                    "client_id": client_id,
                    "secret": env.get("ABI_IDP_CLIENT_SECRET") or None,
                    "redirect_uris": _list(env.get("ABI_IDP_REDIRECT_URIS", "")),
                    "post_logout_redirect_uris": _list(
                        env.get("ABI_IDP_POST_LOGOUT_REDIRECT_URIS", "")
                    ),
                    "name": env.get("ABI_IDP_CLIENT_NAME", "ABI"),
                }
            )
        for key, cast in (
            ("ABI_IDP_FROM_EMAIL", ("from_email", str)),
            ("ABI_IDP_FROM_NAME", ("from_name", str)),
            ("ABI_IDP_MAILBOX_URL", ("mailbox_url", str)),
            ("ABI_IDP_SIGNUP", ("signup_enabled", _flag)),
            ("ABI_IDP_PASSWORD_LOGIN", ("password_login_enabled", _flag)),
        ):
            if env.get(key):
                name, convert = cast
                data[name] = convert(env[key])
        if env.get("ABI_IDP_APP_NAME"):
            data.setdefault("branding", {})["app_name"] = env["ABI_IDP_APP_NAME"]
        if not data.get("issuer"):
            raise ValueError("ABI_IDP_ISSUER (the public issuer URL) is required")
        return cls(**data)


def _list(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def _flag(value: str) -> bool:
    return value.strip().lower() in ("1", "true", "yes", "on")

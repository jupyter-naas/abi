"""Per-project credentials written to a project's ``.env``.

ABI ships no default passwords or API keys. The local API key, the secret of the
client Nexus signs in to the built-in identity provider with, and the broker's
passwords are generated once per project and stored in ``.env``; a value that is
one of the defaults older versions wrote is replaced in place.

The seeded admin has no password: Nexus has no login of its own, and the admin
signs in at the built-in identity provider with the code it mails to
``ADMIN_EMAIL``.
"""

from __future__ import annotations

import re
import secrets
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from .private_dir import private_file

# A placeholder address, for `abi dev` and examples only: a project's own
# administrator is the address `abi new project --admin-email` asks for, which
# its configs seed (``users:`` of the Nexus configuration).
ADMIN_EMAIL = "admin@example.com"
# Where the configs of the ABI repository itself read their administrator.
ADMIN_ADDRESS_ENV = "NEXUS_USER_ADMIN_EMAIL"
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s.]+")
# Domains that receive no mail (RFC 2606, RFC 6761, mDNS).
_PLACEHOLDER_DOMAINS = frozenset(
    {"example.com", "example.net", "example.org", "localhost"}
)
_PLACEHOLDER_SUFFIXES = (".example", ".invalid", ".test", ".localhost", ".local")
API_KEY = "ABI_API_KEY"
# The secret of the client ABI (Nexus, as a relying party) signs in to the
# built-in IdP with: read by the engine (identity.providers) and by the IdP
# module, which hashes it. Generated once per project.
IDP_CLIENT_SECRET = "ABI_IDP_CLIENT_SECRET"
# The service key the built-in IdP (module/<project>/idp) logs in to the broker
# with. Generated once per project like the client secret: the engine registers
# it at boot and approves the IdP's own manifest, so the `idp` service starts
# with no `abi iam` step (#1643).
IDP_SERVICE_KEY = "IDP_SERVICE_KEY"
# The broker's static users and the .env keys of their passwords: the engine's
# processes (engine), the engine's auth callout responder (auth), and its
# connection warden in the system account (sys), which ends the module
# connections an IAM change affects. Every other connection (modules, scripts)
# logs in with a service key and is admitted by the callout. Docker reads them
# in .deploy/docker/nats/nats.conf, `abi dev` writes them into its own nats.conf.
NATS_USERS = {
    "engine": "NATS_ENGINE_PASSWORD",
    "auth": "NATS_AUTH_PASSWORD",
    "sys": "NATS_SYSTEM_PASSWORD",
}
NATS_PASSWORDS = tuple(NATS_USERS.values())
# The seed of the account key the callout signs admitted users with, and its
# public half, which nats.conf names (auth_callout.issuer, $NATS_AUTH_CALLOUT_ISSUER).
NATS_CALLOUT_SEED = "NATS_AUTH_CALLOUT_SEED"
NATS_CALLOUT_ISSUER = "NATS_AUTH_CALLOUT_ISSUER"
_MIN_NATS_PASSWORD = 16

# Values older CLI versions wrote as the API key.
_SHIPPED_DEFAULTS = frozenset(
    v.casefold() for v in ("Admin1234!", "admin", "admin1234", "admin1234!", "abi")
)


def _is_shipped_default(value: str | None) -> bool:
    return (value or "").strip().casefold() in _SHIPPED_DEFAULTS


def _is_replaced_api_key(value: str | None) -> bool:
    """A default, or a value the API refuses to start with: retired, a
    placeholder, short or made of a few characters."""
    from naas_abi_core.apps.api.abi_api_key_auth import is_weak_abi_api_key

    return _is_shipped_default(value) or is_weak_abi_api_key(value)


def _read(env_path: Path) -> list[str]:
    return (
        env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    )


def _value(lines: list[str], key: str) -> str | None:
    for line in lines:
        if line.strip().startswith(f"{key}="):
            return line.split("=", 1)[1].strip()
    return None


def _set(lines: list[str], key: str, value: str) -> list[str]:
    """Replace ``key`` in place, or append it."""
    replaced = False
    out: list[str] = []
    for line in lines:
        if line.strip().startswith(f"{key}="):
            if not replaced:
                out.append(f"{key}={value}")
                replaced = True
            continue
        out.append(line)
    if not replaced:
        out.append(f"{key}={value}")
    return out


def _write(env_path: Path, lines: list[str]) -> None:
    private_file(env_path)
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def ensure_api_key(env_path: Path) -> str:
    """Return ``ABI_API_KEY`` from ``.env``, generating it when missing, a
    default, or a value the API refuses (a placeholder, a short or a retired
    value). Several lines of it become one, with the first value kept."""
    lines = _read(env_path)
    key = _value(lines, API_KEY)
    if not key or _is_replaced_api_key(key):
        key = secrets.token_urlsafe(32)
    elif sum(line.strip().startswith(f"{API_KEY}=") for line in lines) == 1:
        return key
    # One line: Compose reads the last of several, this the first.
    _write(env_path, _set(lines, API_KEY, key))
    return key


def ensure_idp_client_secret(env_path: Path) -> str:
    """Return ``ABI_IDP_CLIENT_SECRET`` from ``.env``, generating it when missing."""
    lines = _read(env_path)
    secret = _value(lines, IDP_CLIENT_SECRET)
    if secret and len(secret) >= 24:
        return secret
    secret = secrets.token_urlsafe(32)
    _write(env_path, _set(lines, IDP_CLIENT_SECRET, secret))
    return secret


def ensure_idp_service_key(env_path: Path) -> str:
    """Return ``IDP_SERVICE_KEY`` from ``.env``, generating it when missing or
    not a service key (``abi_sk_...``). A key made by hand is kept."""
    from naas_abi_core.services.iam import keys

    lines = _read(env_path)
    value = _value(lines, IDP_SERVICE_KEY)
    if value:
        try:
            if keys.parse(value).kind == "service":
                return value
        except (ValueError, KeyError):
            pass
    value = keys.generate_key("service").value
    _write(env_path, _set(lines, IDP_SERVICE_KEY, value))
    return value


def ensure_nats_callout_seed(env_path: Path) -> str:
    """Return ``NATS_AUTH_CALLOUT_SEED`` from ``.env``, generating it when missing
    or not an account seed. Its public key is ``nats_callout_issuer(seed)``."""
    from naas_abi_core.engine.nats_nkeys import PREFIX_ACCOUNT, KeyPair, NKeyError

    lines = _read(env_path)
    original = list(lines)
    seed = _value(lines, NATS_CALLOUT_SEED) or ""
    try:
        pair = KeyPair.from_seed(seed)
        if pair.prefix != PREFIX_ACCOUNT:
            raise NKeyError("not an account seed")
    except NKeyError:
        pair = KeyPair.create(PREFIX_ACCOUNT)
        lines = _set(lines, NATS_CALLOUT_SEED, pair.seed)
    if _value(lines, NATS_CALLOUT_ISSUER) != pair.public_key:
        lines = _set(lines, NATS_CALLOUT_ISSUER, pair.public_key)
    if lines != original:
        _write(env_path, lines)
    return pair.seed


def nats_callout_issuer(seed: str) -> str:
    """The account public key nats.conf trusts as the callout's issuer."""
    from naas_abi_core.engine.nats_nkeys import KeyPair

    return KeyPair.from_seed(seed).public_key


def generate_nats_password() -> str:
    """A broker password that nats.conf and a ``nats://`` URL take as is.

    nats-server reads ``$VAR`` in nats.conf as a config value, so a value that
    starts with a digit or ``-`` does not parse; clients pass it in
    ``nats://user:password@host``, so it holds only URL-safe characters.
    """
    return f"nats-{secrets.token_urlsafe(32)}"


def ensure_nats_passwords(env_path: Path) -> dict[str, str]:
    """Return the broker passwords from ``.env``, generating any missing or short.

    nats-server takes an empty ``$VAR`` as an empty password, which lets anyone
    in as that user.
    """
    lines = _read(env_path)
    original = list(lines)
    passwords: dict[str, str] = {}
    for key in NATS_PASSWORDS:
        password = _value(lines, key) or ""
        if len(password) < _MIN_NATS_PASSWORD:
            password = generate_nats_password()
            lines = _set(lines, key, password)
        passwords[key] = password
    if lines != original:
        _write(env_path, lines)
    return passwords


# The credentials of the stack's data services, which refuse to start without
# them: Fuseki's admin and the engine's own Fuseki user (`abi`), Redis's
# password and Qdrant's API key. Hex, so a value goes into a URL
# (``redis://:<password>@redis``) and Fuseki's shiro.ini as is.
DATA_SERVICE_SECRETS = (
    "FUSEKI_ADMIN_PASSWORD",
    "FUSEKI_ENGINE_PASSWORD",
    "REDIS_PASSWORD",
    "QDRANT_API_KEY",
)
_MIN_DATA_SERVICE_SECRET = 16


def generate_data_service_secret() -> str:
    return secrets.token_hex(24)


def ensure_data_service_secrets(env_path: Path) -> dict[str, str]:
    """Return the data services' credentials from ``.env``, generating any that
    is missing or shorter than 16 characters."""
    lines = _read(env_path)
    original = list(lines)
    values: dict[str, str] = {}
    for key in DATA_SERVICE_SECRETS:
        value = _value(lines, key) or ""
        if len(value) < _MIN_DATA_SERVICE_SECRET or _is_shipped_default(value):
            value = generate_data_service_secret()
            lines = _set(lines, key, value)
        values[key] = value
    if lines != original:
        _write(env_path, lines)
    return values


RABBITMQ_USER = "RABBITMQ_USER"
RABBITMQ_PASSWORD = "RABBITMQ_PASSWORD"


def ensure_rabbitmq_credentials(env_path: Path) -> tuple[str, str]:
    """Return ``(user, password)`` of the legacy RabbitMQ bus from ``.env``,
    generating what is missing or a shipped default."""
    lines = _read(env_path)
    original = list(lines)
    user = _value(lines, RABBITMQ_USER) or "abi"
    lines = _set(lines, RABBITMQ_USER, user)
    password = _value(lines, RABBITMQ_PASSWORD)
    if not password or _is_shipped_default(password):
        password = secrets.token_urlsafe(24)
        lines = _set(lines, RABBITMQ_PASSWORD, password)
    if lines != original:
        _write(env_path, lines)
    return user, password


def nats_login(url: str, user: str, password: str) -> str:
    """``url`` logged in as ``user``: nats-py reads ``user:password@`` from it."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    port = f":{parts.port}" if parts.port else ""
    return urlunsplit(parts._replace(netloc=f"{user}:{password}@{host}{port}"))


def is_email_address(value: str) -> bool:
    return bool(_EMAIL.fullmatch(value.strip()))


def is_placeholder_address(email: str) -> bool:
    """Whether ``email``'s domain can receive no mail, so nobody would get the
    sign-in codes the identity provider sends it."""
    domain = email.rsplit("@", 1)[-1].strip().lower().rstrip(".")
    # The reserved domains and every name under them (mail.example.com).
    return domain.endswith(_PLACEHOLDER_SUFFIXES) or any(
        domain == reserved or domain.endswith("." + reserved)
        for reserved in _PLACEHOLDER_DOMAINS
    )


def configured_superadmins(config_text: str) -> list[str]:
    """The ``is_superadmin`` addresses of a config's Nexus ``users:``."""
    import yaml

    text = re.sub(r"\{\{\s*secret\.(\w+)\s*\}\}", r"secret:\1", config_text)
    text = re.sub(r"\{[%#].*?[%#]\}", "", text)
    try:
        document = yaml.safe_load(text) or {}
    except yaml.YAMLError:
        return []
    found: list[str] = []
    for module in document.get("modules") or []:
        nexus = ((module or {}).get("config") or {}).get("nexus_config") or {}
        for user in nexus.get("users") or []:
            if (user or {}).get("is_superadmin") and user.get("email"):
                found.append(str(user["email"]))
    return found


def ensure_admin_email(env_path: Path) -> str:
    """Return ``NEXUS_USER_ADMIN_EMAIL`` from ``.env``, asking for it (and
    keeping it there) when it is missing. Without a terminal to ask on, fails
    with what to set."""
    import click

    lines = _read(env_path)
    email = (_value(lines, ADMIN_ADDRESS_ENV) or "").strip()
    if is_email_address(email):
        return email
    if not sys.stdin.isatty():
        raise click.ClickException(
            f"{ADMIN_ADDRESS_ENV} is not set in {env_path}: set it to the address of "
            "the platform administrator, who signs in with the codes mailed to it."
        )
    while True:
        email = click.prompt("Platform administrator's email address").strip()
        if is_email_address(email):
            break
        click.echo("That is not an email address.")
    _write(env_path, _set(lines, ADMIN_ADDRESS_ENV, email))
    return email

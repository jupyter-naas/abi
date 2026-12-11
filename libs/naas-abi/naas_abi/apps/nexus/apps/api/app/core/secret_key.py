"""The key that encrypts workspace secrets (and the provider tokens of sessions).

Nexus signs no token: ``secret_key`` used to sign them and to encrypt the
secrets, and now it does neither. Encryption has a key of its own,
``secrets_encryption_key``; when none is configured one is generated and persisted
through the engine secret store (``.env`` with the dotenv adapter) so it survives
restarts. What was encrypted under the old key moves to the new one at start
(``legacy_secret_keys`` names the keys to try).

Only one process may generate it: the engine process when the API runs apart
(``ABI_PROCESS_MODE=api``, #1796), else the one process. An API apart, and so
each of its workers (#1797), only reads it (``read_secrets_key``): two workers
starting together would otherwise store different keys, and what the loser
encrypts could no longer be read.
"""

from __future__ import annotations

import logging
import secrets
from typing import Any, Protocol

SECRETS_KEY_NAME = "NEXUS_SECRETS_KEY"
# The name the old signing key was persisted under when it was generated.
LEGACY_SECRET_KEY_NAME = "SECRET_KEY"

# Values shipped as defaults or examples. Anyone can derive a key from them.
INSECURE_SECRET_KEYS = frozenset(
    {
        "",
        "change-me-in-production",
        "change-me-in-production-use-a-long-random-string",
        "secret",
        "password",
        "changeme",
    }
)

logger = logging.getLogger(__name__)


class SecretStore(Protocol):
    def get(self, key: str, default: Any = None) -> Any: ...

    def set(self, key: str, value: str) -> None: ...


# A key a person chose is hashed into the encryption key as it is (no slow KDF): it
# must not be guessable offline from a ciphertext (#904, Bn7). Generated keys are
# 86 characters.
MIN_SECRETS_KEY_LENGTH = 32
MIN_SECRETS_KEY_DISTINCT_CHARACTERS = 12


def weak_secrets_key_reason(key: str) -> str | None:
    """Why ``key`` is too weak to encrypt secrets with, or None."""
    if len(key) < MIN_SECRETS_KEY_LENGTH:
        return f"it is shorter than {MIN_SECRETS_KEY_LENGTH} characters"
    if len(set(key)) < MIN_SECRETS_KEY_DISTINCT_CHARACTERS:
        return f"it has fewer than {MIN_SECRETS_KEY_DISTINCT_CHARACTERS} distinct characters"
    return None


def _refuse_weak(key: str, where: str) -> str:
    """``key``, unless it is weak: then the start stops, saying how to move to a
    strong key (never replacing it: what it encrypted would be lost)."""
    reason = weak_secrets_key_reason(key)
    if reason is None:
        return key
    raise RuntimeError(
        f"The secrets key ({where}) is too weak: {reason}. Generate one "
        '(python -c "import secrets; print(secrets.token_urlsafe(64))"), set it as '
        f"{SECRETS_KEY_NAME} (or secrets_encryption_key), and set the current one as "
        "SECRET_KEY (secret_key) for the next start: Nexus re-encrypts what it holds "
        "under the new key, then SECRET_KEY can be removed."
    )


def is_insecure_secret_key(key: str | None) -> bool:
    """True for known default keys only.

    Length is deliberately not checked: replacing an operator's own key would
    orphan every secret already encrypted under it.
    """
    return (key or "").strip() in INSECURE_SECRET_KEYS


class SecretsKeyMissing(RuntimeError):
    """No secrets key is configured or stored, and this process may not make one."""


def _known_secrets_key(configured: str, store: SecretStore) -> str | None:
    if not is_insecure_secret_key(configured):
        return _refuse_weak(configured, "secrets_encryption_key")

    stored = store.get(SECRETS_KEY_NAME)
    if stored and not is_insecure_secret_key(str(stored)):
        return _refuse_weak(str(stored), f"{SECRETS_KEY_NAME} in the secret store")
    return None


def read_secrets_key(configured: str, store: SecretStore) -> str:
    """The secrets key, configured or stored; never generated.

    For the API apart from the engine (``ABI_PROCESS_MODE=api``), whatever its
    number of workers: the key must exist before they start.
    """
    known = _known_secrets_key(configured, store)
    if known is not None:
        return known
    raise SecretsKeyMissing(
        f"No {SECRETS_KEY_NAME} is configured or stored, and the API apart from the "
        "engine (ABI_PROCESS_MODE=api) never makes one: its workers, starting "
        "together, would each store a different key. Set it before the API starts: "
        f"{SECRETS_KEY_NAME} in the secret store (.env), or the Nexus "
        "secrets_encryption_key (SECRETS_ENCRYPTION_KEY), with "
        '`python -c "import secrets; print(secrets.token_urlsafe(64))"`; or start the '
        "engine process (python -m naas_abi_core.apps.engine) first: it stores one on "
        "a first start."
    )


def resolve_secrets_key(configured: str, store: SecretStore) -> str:
    """The secrets key: configured, else stored, else generated and persisted."""
    known = _known_secrets_key(configured, store)
    if known is not None:
        return known

    generated = secrets.token_urlsafe(64)
    store.set(SECRETS_KEY_NAME, generated)
    if store.get(SECRETS_KEY_NAME) != generated:
        raise RuntimeError(
            f"No {SECRETS_KEY_NAME} is configured and the generated one could not be "
            f"persisted through the secret store. Set {SECRETS_KEY_NAME} in the "
            'environment (python -c "import secrets; print(secrets.token_urlsafe(64))").'
        )
    logger.info(
        "No %s was configured; generated one and stored it in the secret store.",
        SECRETS_KEY_NAME,
    )
    return generated


def legacy_secret_keys(configured: str, store: SecretStore) -> list[str]:
    """The keys data may still be encrypted under from before the secrets key: the
    old ``secret_key`` as configured, as an earlier start persisted it, and the
    published defaults (a deployment that never set one). Never empty strings."""
    found: list[str] = []
    stored = store.get(LEGACY_SECRET_KEY_NAME)
    for key in (configured, str(stored) if stored else "", *sorted(INSECURE_SECRET_KEYS)):
        key = key.strip()
        if key and key not in found:
            found.append(key)
    return found

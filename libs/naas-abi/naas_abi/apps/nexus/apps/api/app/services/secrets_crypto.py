"""Encryption of workspace secrets and of the provider tokens of sessions.

Two formats, both under the secrets key (``core/secret_key.py``):

- **Bound** (``v2:``), for workspace secrets: AES-256-GCM with a key derived from
  the secrets key (HKDF-SHA256), the row it belongs to as associated data
  (``secret_binding``: its workspace and its id). A value copied into another row,
  or another workspace's, opens for nobody (#904, Bn7).
- **Unbound** (Fernet, key = SHA-256 of the secrets key): the provider tokens of
  sessions, and workspace secrets written before. A secret still unbound is bound
  at its next re-encryption: every start re-encrypts them
  (``secrets/migration.py``), and so does any change to it.
"""

from __future__ import annotations

import base64
import hashlib
import os
from collections.abc import Iterable

from cryptography.exceptions import InvalidTag
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from naas_abi.apps.nexus.apps.api.app.core.config import current_secrets_key

BOUND_PREFIX = "v2:"
_NONCE_BYTES = 12
_HKDF_INFO = b"nexus workspace secrets v2"


def secret_binding(workspace_id: str, secret_id: str) -> str:
    """What a workspace secret's ciphertext is bound to: its workspace and its row."""
    return f"nexus:secret:{workspace_id}:{secret_id}"


def _fernet_for(secret_key: str) -> Fernet:
    key_hash = hashlib.sha256(secret_key.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(key_hash))


def _aead_for(secret_key: str) -> AESGCM:
    derived = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=_HKDF_INFO).derive(
        secret_key.encode("utf-8")
    )
    return AESGCM(derived)


def get_fernet() -> Fernet:
    return _fernet_for(current_secrets_key())


def _seal(secret_key: str, value: str, bound_to: str) -> str:
    nonce = os.urandom(_NONCE_BYTES)
    sealed = _aead_for(secret_key).encrypt(nonce, value.encode("utf-8"), bound_to.encode("utf-8"))
    return BOUND_PREFIX + base64.urlsafe_b64encode(nonce + sealed).decode("ascii")


def _open(secret_key: str, encrypted_value: str, bound_to: str | None) -> str | None:
    """The plaintext under ``secret_key``, or None. A bound value opens only for
    its binding; an unbound one (Fernet) for any, as before it was bound."""
    if encrypted_value.startswith(BOUND_PREFIX):
        if bound_to is None:
            return None
        try:
            raw = base64.urlsafe_b64decode(encrypted_value[len(BOUND_PREFIX) :].encode("ascii"))
            nonce, sealed = raw[:_NONCE_BYTES], raw[_NONCE_BYTES:]
            plain = _aead_for(secret_key).decrypt(nonce, sealed, bound_to.encode("utf-8"))
        except (InvalidTag, ValueError):
            return None
        return plain.decode("utf-8")
    try:
        return _fernet_for(secret_key).decrypt(encrypted_value.encode("utf-8")).decode("utf-8")
    except (InvalidToken, ValueError):
        return None


def encrypt_secret_value(value: str, *, bound_to: str | None = None) -> str:
    """``value`` under the secrets key: bound to ``bound_to`` when given."""
    if bound_to is not None:
        return _seal(current_secrets_key(), value, bound_to)
    return get_fernet().encrypt(value.encode("utf-8")).decode("utf-8")


def decrypt_secret_value(encrypted_value: str, *, bound_to: str | None = None) -> str:
    plain = _open(current_secrets_key(), encrypted_value, bound_to)
    if plain is None:
        raise InvalidToken
    return plain


def try_decrypt_secret_value(encrypted_value: str, *, bound_to: str | None = None) -> str | None:
    try:
        return _open(current_secrets_key(), encrypted_value, bound_to)
    except Exception:
        return None


def reencrypt_secret_value(
    encrypted_value: str, old_secret_keys: Iterable[str], *, bound_to: str | None = None
) -> str | None:
    """Return ``encrypted_value`` re-encrypted under the current key, bound to
    ``bound_to`` when given (a value not bound yet is bound).

    ``None`` when there is nothing to do (readable with the current key, and bound
    when it should be), or when none of ``old_secret_keys`` can open it.
    """
    current = current_secrets_key()
    plain = _open(current, encrypted_value, bound_to)
    if plain is not None:
        if bound_to is None or encrypted_value.startswith(BOUND_PREFIX):
            return None
        return _seal(current, plain, bound_to)
    for old_key in old_secret_keys:
        plain = _open(old_key, encrypted_value, bound_to)
        if plain is not None:
            return encrypt_secret_value(plain, bound_to=bound_to)
    return None

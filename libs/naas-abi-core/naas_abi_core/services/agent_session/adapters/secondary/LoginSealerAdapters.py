"""The sealing of login tokens: AES-256-GCM.

- A new random 12-byte nonce for each seal.
- The associated data binds the sealed token to its login id, owner and kind:
  a sealed value copied to another login, owner or kind does not open.
- The key: 32 bytes. ``SealingKeySecretService`` keeps it in the core secret
  service, by name (``SEALING_KEY_SECRET``), and makes it at its first use when
  it is missing. Its prefix is sealed to the engine (``secret/iam_catalog.py``):
  no policy opens it to anyone else. ``SealingKeyInMemory`` is for tests.
- ``key_id``: the first 8 hex digits of the SHA-256 of the key. A token sealed
  under another key is unreadable: its owner pastes it again.

Back up the key and the document store together: a store restored without its
key holds only unreadable logins.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from naas_abi_core.services.agent_session.LoginPorts import (
    LoginSealer,
    LoginToken,
    LoginUnreadable,
    Sealed,
)

KEY_BYTES = 32
NONCE_BYTES = 12
# The secret of the sealing key. Its prefix is sealed to the engine.
SEALING_KEY_PREFIX = "agent_session_logins/"
SEALING_KEY_SECRET = f"{SEALING_KEY_PREFIX}sealing-key"
# How long a process keeps the key it read before it reads it again.
KEY_CACHE_SECONDS = 300.0
_AAD_LABEL = "abi.agent_session.login"
_AAD_VERSION = 1


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def key_id_of(key: bytes) -> str:
    return hashlib.sha256(key).hexdigest()[:8]


def associated_data(login_id: str, owner: str, kind: str) -> bytes:
    return json.dumps(
        [_AAD_LABEL, _AAD_VERSION, login_id, owner, kind], separators=(",", ":")
    ).encode()


def encode_key(key: bytes) -> str:
    return _b64(key)


def decode_key(text: str) -> bytes:
    """A stored key, or ``ValueError`` when it is not 32 bytes of base64."""
    try:
        key = _unb64(text.strip())
    except (binascii.Error, ValueError) as exc:
        raise ValueError("The login sealing key is not base64") from exc
    if len(key) != KEY_BYTES:
        raise ValueError("The login sealing key is not 32 bytes")
    return key


class SealingKeySource(ABC):
    @abstractmethod
    def current(self, *, create: bool) -> bytes | None:
        """The key; with ``create``, made and stored when it is missing."""


class SealingKeyInMemory(SealingKeySource):
    """A key in this process (tests). ``key=None``: made at its first use."""

    def __init__(self, key: bytes | None = None) -> None:
        if key is not None and len(key) != KEY_BYTES:
            raise ValueError("A sealing key is 32 bytes")
        self._key = key
        self._lock = threading.Lock()

    def current(self, *, create: bool) -> bytes | None:
        with self._lock:
            if self._key is None and create:
                self._key = os.urandom(KEY_BYTES)
            return self._key


class SealingKeySecretService(SealingKeySource):
    """The key in the core secret service, read and made as the engine
    (``internal_call``): its prefix is sealed to the engine. ``secrets``: the
    secret service, or the engine's once wired (``wire_services``)."""

    def __init__(
        self,
        secrets: Any = None,
        *,
        name: str = SEALING_KEY_SECRET,
        cache_seconds: float = KEY_CACHE_SECONDS,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if not name.startswith(SEALING_KEY_PREFIX):
            raise ValueError(f"The sealing key lives under {SEALING_KEY_PREFIX}")
        self._secrets = secrets
        self._name = name
        self._cache_seconds = cache_seconds
        self._monotonic = monotonic
        self._cached: tuple[bytes, float] | None = None
        self._lock = threading.Lock()

    def wire_services(self, services: Any) -> None:
        if self._secrets is None and services.secret_available():
            self._secrets = services.secret

    def _read(self) -> bytes | None:
        from naas_abi_core.services.iam.enforcement import internal_call

        if self._secrets is None:
            raise RuntimeError("The login sealing key has no secret service")
        with internal_call():
            value = self._secrets.get(self._name)
        if not isinstance(value, str) or not value:
            return None
        return decode_key(value)

    def current(self, *, create: bool) -> bytes | None:
        from naas_abi_core.services.iam.enforcement import internal_call

        with self._lock:
            cached = self._cached
            if cached is not None and self._monotonic() < cached[1]:
                return cached[0]
            key = self._read()
            if key is None and create:
                with internal_call():
                    self._secrets.set(self._name, encode_key(os.urandom(KEY_BYTES)))
                # Read it back: another process may have stored its own first.
                key = self._read()
                if key is None:
                    raise RuntimeError("The login sealing key could not be stored")
            if key is not None:
                self._cached = (key, self._monotonic() + self._cache_seconds)
            return key


class LoginSealerAesGcmAdapter(LoginSealer):
    def __init__(self, keys: SealingKeySource | None = None) -> None:
        self.keys = keys if keys is not None else SealingKeySecretService()

    def wire_services(self, services: Any) -> None:
        wire = getattr(self.keys, "wire_services", None)
        if callable(wire):
            wire(services)

    def seal(
        self, token: LoginToken, *, login_id: str, owner: str, kind: str
    ) -> tuple[Sealed, str]:
        key = self.keys.current(create=True)
        assert key is not None
        nonce = os.urandom(NONCE_BYTES)
        ciphertext = AESGCM(key).encrypt(
            nonce, token.reveal().encode(), associated_data(login_id, owner, kind)
        )
        return Sealed(nonce=_b64(nonce), ciphertext=_b64(ciphertext)), key_id_of(key)

    def open(
        self, sealed: Sealed, *, key_id: str, login_id: str, owner: str, kind: str
    ) -> LoginToken:
        key = self.keys.current(create=False)
        if key is None or key_id_of(key) != key_id:
            raise LoginUnreadable("Sealed with another key")
        try:
            plain = AESGCM(key).decrypt(
                _unb64(sealed.nonce),
                _unb64(sealed.ciphertext),
                associated_data(login_id, owner, kind),
            )
        except (InvalidTag, ValueError, binascii.Error):
            raise LoginUnreadable("The sealed token does not open") from None
        return LoginToken(plain.decode())

    def key_id(self) -> str | None:
        key = self.keys.current(create=False)
        return None if key is None else key_id_of(key)

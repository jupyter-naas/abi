"""The sealing of login tokens: AES-256-GCM.

- A new random 12-byte nonce for each seal.
- The associated data binds the sealed token to its login id, owner and kind:
  a sealed value copied to another login, owner or kind does not open.
- The key: 32 bytes. ``SealingKeySecretService`` keeps it in the core secret
  service, by name (``SEALING_KEY_SECRET``), and makes it at its first use when
  it is missing. Its prefix is sealed to the engine (``secret/iam_catalog.py``):
  no policy opens it to anyone else. ``SealingKeyInMemory`` is for tests.
- A key is never written over. The secret service has no create-only write,
  so the first write is behind a claim in the Document Service (a create-only
  document, ``login_key_claims/sealing-key``). Only the process that holds the
  claim writes the key, then records the key's ``key_id`` in the claim (never
  the key). Another process waits for that key. A claim with a ``key_id`` is
  never taken over: a process that does not see that key (a secret adapter
  that reads its store only at start, such as dotenv) answers "not ready" and
  never writes. A claim with no ``key_id`` after ``KEY_CLAIM_LEASE_SECONDS``
  (its maker stopped before its write) is taken over with a compare-and-set.
  The limit: a maker that stops for longer than the lease between its last
  check of the claim and its write can still write over the key of the
  process that took the claim over. A key removed on purpose needs its claim
  removed too, before a new key is made.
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

from naas_abi_core import logger
from naas_abi_core.services.agent_session.LoginPorts import (
    LoginKeyNotReadyError,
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
# The claim of the first write of the key (Document Service, the sessions'
# namespace): no key in it, only who made the claim and when.
KEY_CLAIMS = "login_key_claims"
KEY_CLAIM_ID = "sealing-key"
# After this time, a claim with no key is taken over: its maker stopped.
KEY_CLAIM_LEASE_SECONDS = 120.0
# How long a process waits for the key of the claim's holder.
KEY_WAIT_SECONDS = 10.0
KEY_WAIT_STEP_SECONDS = 0.1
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
    secret service, or the engine's once wired (``wire_services``).
    ``claims``: the Document Service bound to the sessions' namespace, or the
    engine's once wired: the claim of the first write of the key."""

    def __init__(
        self,
        secrets: Any = None,
        claims: Any = None,
        *,
        name: str = SEALING_KEY_SECRET,
        cache_seconds: float = KEY_CACHE_SECONDS,
        lease_seconds: float = KEY_CLAIM_LEASE_SECONDS,
        wait_seconds: float = KEY_WAIT_SECONDS,
        monotonic: Callable[[], float] = time.monotonic,
        wall: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not name.startswith(SEALING_KEY_PREFIX):
            raise ValueError(f"The sealing key lives under {SEALING_KEY_PREFIX}")
        self._secrets = secrets
        self._claims = claims
        self._name = name
        self._cache_seconds = cache_seconds
        self._lease_seconds = lease_seconds
        self._wait_seconds = wait_seconds
        self._monotonic = monotonic
        self._wall = wall
        self._sleep = sleep
        self._cached: tuple[bytes, float] | None = None
        self._lock = threading.Lock()
        self._claims_ensured = False

    def wire_services(self, services: Any) -> None:
        if self._secrets is None and services.secret_available():
            self._secrets = services.secret
        if self._claims is None and services.document_available():
            from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreDocumentAdapter import (
                NAMESPACE,
            )
            from naas_abi_core.services.iam.enforcement import own_storage

            self._claims = own_storage(services.document.for_namespace(NAMESPACE))
            self._claims_ensured = False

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
        with self._lock:
            cached = self._cached
            if cached is not None and self._monotonic() < cached[1]:
                return cached[0]
            key = self._read()
            if key is None and create:
                key = self._make()
            if key is not None:
                self._cached = (key, self._monotonic() + self._cache_seconds)
            return key

    # -- the first write, behind a claim ------------------------------------------------

    def _claim_store(self) -> Any:
        from naas_abi_core.services.document.DocumentPort import (
            CollectionSpec,
        )

        claims = self._claims
        if claims is None:
            raise RuntimeError(
                "The login sealing key is missing and there is no Document "
                "Service to claim its first write"
            )
        if not self._claims_ensured:
            claims.ensure_collection(CollectionSpec(name=KEY_CLAIMS, fields=()))
            self._claims_ensured = True
        return claims

    def _make(self) -> bytes:
        """The key, made by this process when it gets the claim; else the key
        of the claim's holder. Never a write over a stored key."""
        from naas_abi_core.services.document.DocumentPort import VersionConflict
        from naas_abi_core.services.iam.enforcement import internal_call

        claims = self._claim_store()
        me = os.urandom(8).hex()
        with internal_call():
            try:
                claims.put(
                    KEY_CLAIMS,
                    KEY_CLAIM_ID,
                    {"by": me, "at": self._wall()},
                    if_version=0,
                )
            except VersionConflict:
                claim = self._claim(claims)
                if self._key_made(claim):
                    return self._made_elsewhere(claim)
                if not self._stale(claim):
                    # Its holder is making the key: wait for it.
                    key = self._wait_for_key()
                    if key is not None:
                        return key
                key = self._take_over(claims, me)
                if key is not None:
                    return key
            # This process holds the claim. A key stored by an earlier holder
            # is kept (and recorded).
            key = self._read()
            if key is None:
                holder = self._claim(claims)
                if holder.data.get("by") != me:
                    raise LoginKeyNotReadyError()
                self._secrets.set(self._name, encode_key(os.urandom(KEY_BYTES)))
                key = self._read()
                if key is None:
                    raise RuntimeError("The login sealing key could not be stored")
            self._record(claims, me, key)
        return key

    def _record(self, claims: Any, me: str, key: bytes) -> None:
        """The claim says the key is made (its ``key_id``, never the key), with
        a compare-and-set on the claim this process holds."""
        from naas_abi_core.services.document.DocumentPort import VersionConflict

        claim = self._claim(claims)
        if claim.data.get("by") != me:
            raise LoginKeyNotReadyError()
        try:
            claims.put(
                KEY_CLAIMS,
                KEY_CLAIM_ID,
                {**claim.data, "key_id": key_id_of(key)},
                if_version=claim.version,
            )
        except VersionConflict:
            raise LoginKeyNotReadyError() from None

    @staticmethod
    def _key_made(claim: Any) -> bool:
        return isinstance(claim.data.get("key_id"), str)

    def _made_elsewhere(self, claim: Any) -> bytes:
        """The key the claim says is made: read it again; a process that does
        not see it never writes."""
        key = self._read()
        if key is not None:
            return key
        logger.warning(
            "agent_session: the login sealing key "
            f"{claim.data.get('key_id')} exists but this process does not see "
            "it; its secret adapter may read the store only at start"
        )
        raise LoginKeyNotReadyError()

    def _wait_for_key(self) -> bytes | None:
        """The key of the claim's holder, once it is stored; None after
        ``wait_seconds``."""
        deadline = self._monotonic() + self._wait_seconds
        while True:
            key = self._read()
            if key is not None or self._monotonic() >= deadline:
                return key
            self._sleep(KEY_WAIT_STEP_SECONDS)

    @staticmethod
    def _claim(claims: Any) -> Any:
        from naas_abi_core.services.document.DocumentPort import DocumentNotFound

        try:
            return claims.get(KEY_CLAIMS, KEY_CLAIM_ID)
        except DocumentNotFound:
            raise LoginKeyNotReadyError() from None

    def _stale(self, claim: Any) -> bool:
        """Whether the claim is older than the lease. For a claim with no
        ``key_id``: its maker stopped before its write."""
        at = claim.data.get("at")
        age = self._wall() - at if isinstance(at, (int, float)) else float("inf")
        return age >= self._lease_seconds

    def _take_over(self, claims: Any, me: str) -> bytes | None:
        """Take a claim whose holder made no key within the lease (compare-
        and-set): None, this process holds it now. The key when the claim
        says it is made and this process sees it. Else ``LoginKeyNotReadyError``:
        the holder is still on it, another process took it over first, or the
        key is made but this process does not see it."""
        from naas_abi_core.services.document.DocumentPort import VersionConflict

        claim = self._claim(claims)
        if self._key_made(claim):
            return self._made_elsewhere(claim)  # made meanwhile
        if not self._stale(claim):
            raise LoginKeyNotReadyError()
        try:
            claims.put(
                KEY_CLAIMS,
                KEY_CLAIM_ID,
                {"by": me, "at": self._wall()},
                if_version=claim.version,
            )
        except VersionConflict:
            raise LoginKeyNotReadyError() from None
        return None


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

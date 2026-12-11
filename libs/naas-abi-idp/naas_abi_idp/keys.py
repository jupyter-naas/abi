"""The provider's ES256 signing keys, and the key that protects sign-in codes.

The private half of every signing key is a secret under ``idp/signing-keys/``
and the keys of the sign-in codes are under ``idp/code-keys/``: the secret
service seals the whole ``idp/`` prefix to this module's service account, so
not even ``api`` or ``engine`` reads them. The public half and the key's life
(``created_at``, ``retired_at``) are documents, which the JWKS is built from.

A key signs for ``rotation_days`` (30), then the next one takes over and the
old one stays published for a day, longer than any token it signed lives; after
that day its private half and its document are deleted (``purge``).

A code key protects new codes for ``code_rotation_days`` (30); each code names
the key it was kept under, so the previous key still opens the codes it kept
until they expire (``code_ttl_seconds``), then it is deleted too. A code with no
key id was kept by an older release under ``idp/code-key``, read until then.
"""

from __future__ import annotations

import base64
import itertools
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from authlib.jose import JsonWebKey

from naas_abi_idp.models import CODE_KEYS, KEYS
from naas_abi_idp.ports import DocumentStore, SecretStore

SIGNING_KEY_PREFIX = "idp/signing-keys/"
# The single code key of older releases; read for their codes, then deleted.
CODE_KEY = "idp/code-key"
CODE_KEY_PREFIX = "idp/code-keys/"
LEGACY_CODE_KID = "legacy"
# How long a retired key stays in the JWKS: far past the ten minutes a token lives.
RETIRED_KEPT_SECONDS = 24 * 3600
# How often a process rereads the key documents: another replica may have rotated.
REFRESH_SECONDS = 30.0
# RFC 7518: a P-256 coordinate is 32 bytes. A shorter encoding is not a key.
P256_COORD_BYTES = 32


def public_jwk(generated: Any, kid: str) -> dict[str, Any]:
    """The public half of ``generated``, with P-256 coordinates at full width.

    authlib drops a leading zero from a coordinate. A verifier that requires
    the full width then rejects the only signing key, and every token with it.
    """
    public = {
        **generated.as_dict(is_private=False),
        "kid": kid,
        "alg": "ES256",
        "use": "sig",
    }
    if public.get("kty") == "EC" and public.get("crv") == "P-256":
        public["x"] = _full_width(str(public["x"]), P256_COORD_BYTES)
        public["y"] = _full_width(str(public["y"]), P256_COORD_BYTES)
    return public


def _full_width(value: str, size: int) -> str:
    raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    if len(raw) > size:
        return value
    return base64.urlsafe_b64encode(raw.rjust(size, b"\x00")).decode().rstrip("=")


@dataclass(frozen=True)
class SigningKey:
    kid: str
    key: Any = None  # an authlib key holding the private half; None for a public one
    public: dict[str, Any] | None = None
    created_at: float = 0.0
    retired_at: float | None = None


class KeyRing:
    def __init__(
        self,
        store: DocumentStore,
        secrets_: SecretStore,
        *,
        rotation_days: int = 30,
        code_rotation_days: int = 30,
        code_ttl_seconds: int = 900,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._store, self._secrets = store, secrets_
        self._rotation = rotation_days * 86400
        self._code_rotation = code_rotation_days * 86400
        self._code_ttl = code_ttl_seconds
        self._clock = clock
        self._lock = threading.RLock()
        self._keys: dict[str, SigningKey] = {}
        self._read_at = float("-inf")
        self._code_keys: dict[str, bytes] = {}
        # The code key in use: (id, created_at), reread every REFRESH_SECONDS.
        self._code_active: tuple[str, float] | None = None
        self._code_read_at = float("-inf")

    # -- signing ----------------------------------------------------------------

    def active(self) -> SigningKey:
        """The key that signs now: the newest one still in its rotation period."""
        with self._lock:
            self._refresh()
            now = self._clock()
            live = [
                k
                for k in self._keys.values()
                if k.retired_at is None and k.key is not None
            ]
            newest = max(live, key=lambda k: k.created_at, default=None)
            if newest is None or now - newest.created_at >= self._rotation:
                return self._rotate_locked()
            return newest

    def rotate(self) -> SigningKey:
        """Make a new key the signing one now (the old one is retired)."""
        with self._lock:
            self._refresh(force=True)
            return self._rotate_locked()

    def jwks(self) -> dict[str, Any]:
        """The public keys: the active one and the retired ones still kept."""
        with self._lock:
            self.active()
            now = self._clock()
            keys = [
                k
                for k in self._keys.values()
                if k.public is not None
                and (k.retired_at is None or now - k.retired_at < RETIRED_KEPT_SECONDS)
            ]
            keys.sort(key=lambda k: k.created_at, reverse=True)
            return {"keys": [k.public for k in keys]}

    def code_key(self) -> tuple[str, bytes]:
        """The HMAC key new sign-in codes are kept under, ``(id, key)``: the
        newest one while it is younger than its rotation period, else a new one."""
        with self._lock:
            now = self._clock()
            if self._code_active is None or now - self._code_read_at >= REFRESH_SECONDS:
                self._code_active = self._newest_code_key()
                self._code_read_at = now
            active = self._code_active
            key = self.code_key_by_id(active[0]) if active is not None else None
            if active is None or key is None or now - active[1] >= self._code_rotation:
                self._code_active = self._new_code_key(now)
                return self._code_active[0], self._code_keys[self._code_active[0]]
            return active[0], key

    def code_key_by_id(self, kid: str) -> bytes | None:
        """The code key ``kid`` names (``legacy``: an older release's), or None
        once it is deleted."""
        with self._lock:
            if kid in self._code_keys:
                return self._code_keys[kid]
            name = CODE_KEY if kid == LEGACY_CODE_KID else CODE_KEY_PREFIX + kid
            value = self._secrets.get(name)
            if value is None:
                return None
            key = base64.urlsafe_b64decode(value)
            self._code_keys[kid] = key
            return key

    def purge(self) -> int:
        """Delete what no longer protects anything: the private half and the
        document of each signing key retired for longer than it stays published,
        and each code key replaced for longer than a code lives. Returns how many."""
        with self._lock:
            now, removed = self._clock(), 0
            for doc in self._all(KEYS):
                retired = doc.data.get("retired_at")
                if retired is not None and now - retired >= RETIRED_KEPT_SECONDS:
                    self._secrets.remove(SIGNING_KEY_PREFIX + doc.id)
                    removed += self._store.delete(KEYS, doc.id, version=doc.version)
                    self._keys.pop(doc.id, None)
            # A replaced code key stays a code's life, and the time another
            # replica takes to see its successor (it signs with it until then).
            keep = self._code_ttl + REFRESH_SECONDS
            codes = sorted(self._all(CODE_KEYS), key=lambda d: d.data["created_at"])
            for older, newer in itertools.pairwise(codes):
                if now - newer.data["created_at"] >= keep:
                    self._secrets.remove(CODE_KEY_PREFIX + older.id)
                    removed += self._store.delete(
                        CODE_KEYS, older.id, version=older.version
                    )
                    self._code_keys.pop(older.id, None)
            if codes and now - codes[-1].data["created_at"] >= keep:
                if self._secrets.get(CODE_KEY) is not None:
                    self._secrets.remove(CODE_KEY)
                    removed += 1
                self._code_keys.pop(LEGACY_CODE_KID, None)
            return removed

    def _newest_code_key(self) -> tuple[str, float] | None:
        newest = max(
            self._all(CODE_KEYS), key=lambda d: d.data["created_at"], default=None
        )
        return (newest.id, float(newest.data["created_at"])) if newest else None

    def _new_code_key(self, now: float) -> tuple[str, float]:
        kid = f"{time.strftime('%Y%m%d', time.gmtime(now))}-{secrets.token_hex(4)}"
        key = secrets.token_bytes(32)
        # The secret first: a key named by a document but missing opens nothing.
        self._secrets.set(CODE_KEY_PREFIX + kid, base64.urlsafe_b64encode(key).decode())
        self._store.create(CODE_KEYS, kid, {"kid": kid, "created_at": now})
        self._code_keys[kid] = key
        return kid, now

    def _all(self, collection: str) -> list[Any]:
        found, after = [], None
        while True:
            page = self._store.find(collection, limit=100, after=after)
            found.extend(page.items)
            after = page.cursor
            if after is None:
                return found

    # -- storage ----------------------------------------------------------------

    def _rotate_locked(self) -> SigningKey:
        now = self._clock()
        generated = JsonWebKey.generate_key("EC", "P-256", is_private=True)
        kid = f"{time.strftime('%Y%m%d', time.gmtime(now))}-{secrets.token_hex(4)}"
        public = public_jwk(generated, kid)
        # The private half first: a published key whose secret is missing signs nothing.
        self._secrets.set(
            SIGNING_KEY_PREFIX + kid, generated.as_pem(is_private=True).decode()
        )
        self._store.create(
            KEYS,
            kid,
            {"kid": kid, "public": public, "created_at": now, "retired_at": None},
        )
        for old in list(self._keys.values()):
            if old.retired_at is None:
                self._retire(old.kid, now)
        self._read_at = float("-inf")
        self._refresh()
        return self._keys[kid]

    def _retire(self, kid: str, now: float) -> None:
        for _ in range(3):
            doc = self._store.get(KEYS, kid)
            if doc is None or doc.data.get("retired_at") is not None:
                return
            if self._store.replace(doc, KEYS, {**doc.data, "retired_at": now}):
                return

    def _refresh(self, *, force: bool = False) -> None:
        now = self._clock()
        if not force and now - self._read_at < REFRESH_SECONDS:
            return
        found: dict[str, SigningKey] = {}
        after = None
        while True:
            page = self._store.find(KEYS, limit=100, after=after)
            for doc in page.items:
                found[doc.id] = self._load(doc.data)
            after = page.cursor
            if after is None:
                break
        self._keys = found
        self._read_at = now

    def _load(self, data: dict[str, Any]) -> SigningKey:
        kid = data["kid"]
        known = self._keys.get(kid)
        key = known.key if known is not None else None
        if key is None and data.get("retired_at") is None:
            pem = self._secrets.get(SIGNING_KEY_PREFIX + kid)
            if pem is not None:
                key = JsonWebKey.import_key(
                    pem, {"kty": "EC", "kid": kid, "alg": "ES256", "use": "sig"}
                )
        return SigningKey(
            kid=kid,
            key=key,
            public=data["public"],
            created_at=float(data["created_at"]),
            retired_at=data.get("retired_at"),
        )

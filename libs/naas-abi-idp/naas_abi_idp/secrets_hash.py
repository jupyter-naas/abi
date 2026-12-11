"""Hashes for passwords, client secrets, opaque tokens and sign-in codes.

Passwords use scrypt from the standard library (no extra dependency): a person
picks them, so each guess must cost. Client secrets are random values the
provider or its operator generates, checked on every ``/token`` and
``/revoke`` call before anyone is authenticated: a SHA-256 (``sha256$``), as
opaque tokens, so a flood of wrong secrets costs nothing (a ``scrypt$`` hash
of an older release is still read, and replaced once its secret is shown).
Opaque tokens (refresh tokens, authorization codes, session cookies) are
256-bit random values, so a plain SHA-256 is enough. Sign-in codes
are a few digits (eight by default), which no hash protects from guessing: they are an HMAC under a
key held in the secret service, so a copy of the documents alone gives nothing.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

_N, _R, _P = 2**14, 8, 1


def hash_secret(value: str) -> str:
    """``scrypt$<salt>$<hash>``, salted."""
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(value.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return f"scrypt${_b64(salt)}${_b64(digest)}"


def verify_secret(value: str, stored: str) -> bool:
    try:
        kind, salt, digest = stored.split("$")
        if kind != "scrypt":
            return False
        candidate = hashlib.scrypt(
            value.encode(), salt=_unb64(salt), n=_N, r=_R, p=_P, dklen=32
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(candidate, _unb64(digest))


def hash_client_secret(value: str) -> str:
    """``sha256$<hex>``: a client secret is random, so no salt or stretching."""
    return "sha256$" + hashlib.sha256(value.encode()).hexdigest()


def verify_client_secret(value: str, stored: str) -> bool:
    """A client secret against its hash: ``sha256$``, or ``scrypt$`` (legacy)."""
    if not isinstance(value, str) or not isinstance(stored, str):
        return False
    kind, _, digest = stored.partition("$")
    if kind == "sha256":
        candidate = hashlib.sha256(value.encode()).hexdigest()
        return hmac.compare_digest(candidate.encode(), digest.encode())
    if kind == "scrypt":
        return verify_secret(value, stored)
    return False


def is_legacy_client_hash(stored: str | None) -> bool:
    return bool(stored) and not str(stored).startswith("sha256$")


def token_id(token: str) -> str:
    """The id a token is kept under: its SHA-256."""
    return hashlib.sha256(token.encode()).hexdigest()


def new_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def code_digest(key: bytes, email: str, code: str) -> str:
    """The HMAC of a sign-in code, bound to the address it was sent to."""
    message = f"{email}\0{code}".encode()
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def equal(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))

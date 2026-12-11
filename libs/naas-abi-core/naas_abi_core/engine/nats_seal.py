"""Seals on the records the engine keeps in JetStream (finding E1 of #904).

JetStream answers a request on the reply subject its sender chose, and a stream
stores whatever lands on its subjects. A module that may publish on one bus
topic, or fetch from one consumer, can make the server write onto any subject:
a pub ack (``{"stream": ..., "seq": ...}``) or an empty acknowledgement lands on
``$KV.ABI_ENGINE.owner`` or ``$KV.ABI_DISCOVERY_<project>.registry`` as a new
revision of the key. The broker checks no reply subject, so the engine checks
what it reads: every record it writes there carries an HMAC-SHA256, and a
revision without a valid one is none of the engine's.

The key is derived from the credentials of the engine's own broker login (the
password of the ``engine`` user): every engine of the account has it before it
opens any backend (the lease is claimed first), and no module does (modules log
in as ``sa`` with their service key). A broker without a password gives the
empty key: there anyone may write any subject anyway.
"""

from __future__ import annotations

import hashlib
import hmac
from typing import Any
from urllib.parse import SplitResult, unquote, urlsplit

# What the seal key is derived for: bumped if the derivation ever changes.
_LABEL = b"abi engine records v1"
_MAGIC = b"ABIS1"
_MAC_BYTES = 32


def _derive(secret: str) -> bytes:
    return hmac.new(_LABEL, secret.encode("utf-8"), hashlib.sha256).digest()


def _login(url: SplitResult) -> str | None:
    """The secret of a server URL's login: its password, else a token (the
    user part alone); None for a URL with no login."""
    if url.password:
        return unquote(url.password)
    if url.username:
        return unquote(url.username)
    return None


def engine_seal_key(nats_url: str) -> bytes:
    """The seal key of the engine's configured login (``nats.nats_url``).

    Several servers (comma-separated): the first that carries a login. A URL
    with no login anywhere is a broker without authentication: the empty key.
    A URL that names a login (``@``) and yields none raises: never the empty
    key by mistake."""
    servers = [s.strip() for s in (nats_url or "").split(",") if s.strip()]
    for server in servers:
        secret = _login(urlsplit(server if "://" in server else f"nats://{server}"))
        if secret:
            return _derive(secret)
    if any("@" in server for server in servers):
        raise ValueError("The NATS URL names a login, but no password or token")
    return _derive("")


def engine_seal_key_of(nc: Any) -> bytes:
    """The seal key of the login ``nc`` (a ``nats.aio.client.Client``) was
    configured with: the servers it was given, or the user and password
    passed apart. Never the server it happens to be connected to, which may
    be one it learned (no login in its URL) or none while it reconnects."""
    for url in getattr(nc, "servers", None) or ():
        secret = _login(url)
        if secret:
            return _derive(secret)
    options = getattr(nc, "options", None) or {}
    for name in ("password", "token"):
        value = options.get(name)
        if isinstance(value, str) and value:
            return _derive(value)
    return _derive("")


def _mac(key: bytes, purpose: str, data: bytes) -> bytes:
    message = purpose.encode("utf-8") + b"\x00" + data
    return hmac.new(key, message, hashlib.sha256).digest()


def seal(key: bytes, purpose: str, data: bytes) -> bytes:
    """``data`` sealed for ``purpose`` (where it is stored: one record's name)."""
    return _MAGIC + _mac(key, purpose, data) + data


def unseal(key: bytes, purpose: str, value: bytes | None) -> bytes | None:
    """The data ``seal`` sealed, or None when ``value`` is not sealed with this
    key for this purpose."""
    head = len(_MAGIC) + _MAC_BYTES
    if not value or len(value) < head or not value.startswith(_MAGIC):
        return None
    mac, data = value[len(_MAGIC) : head], value[head:]
    return data if hmac.compare_digest(mac, _mac(key, purpose, data)) else None


def seal_text(key: bytes, purpose: str, data: bytes) -> str:
    """The hex MAC of ``data``, for a record that carries its seal as a field."""
    return _mac(key, purpose, data).hex()


def sealed_text(key: bytes, purpose: str, data: bytes, mac: object) -> bool:
    return isinstance(mac, str) and hmac.compare_digest(
        mac.encode("ascii", "replace"), seal_text(key, purpose, data).encode()
    )

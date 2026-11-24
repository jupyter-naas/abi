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
from urllib.parse import unquote

# What the seal key is derived for: bumped if the derivation ever changes.
_LABEL = b"abi engine records v1"
_MAGIC = b"ABIS1"
_MAC_BYTES = 32


def engine_seal_key(nc: Any) -> bytes:
    """The seal key of the login ``nc`` connected with (``nats.aio.client.Client``)."""
    url = getattr(nc, "connected_url", None)
    options = getattr(nc, "options", None) or {}
    secret = ""
    if url is not None and (url.password or url.username):
        secret = unquote(url.password or url.username or "")
    for name in ("password", "token"):
        value = options.get(name)
        if not secret and isinstance(value, str):
            secret = value
    return hmac.new(_LABEL, secret.encode("utf-8"), hashlib.sha256).digest()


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

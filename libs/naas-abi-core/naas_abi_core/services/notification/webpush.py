"""Web push: message encryption (RFC 8291, ``aes128gcm`` of RFC 8188) and
VAPID (RFC 8292), on ``cryptography``, ``pyjwt`` and ``httpx``.

No web push library: the protocol is small, and these three are already
dependencies of the core.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import struct
import time
from collections.abc import Callable
from urllib.parse import urlsplit

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from naas_abi_core.services.notification.NotificationPorts import (
    PushDevice,
    PushMessage,
    PushResult,
    VapidKeys,
)

RECORD_SIZE = 4096
# The largest plaintext one aes128gcm record of RECORD_SIZE holds: the record
# minus the header (86), the tag (16) and the delimiter (1).
MAX_PLAINTEXT = RECORD_SIZE - 86 - 16 - 1
# A VAPID token lives at most 24 hours (RFC 8292, section 2); 12 is common.
VAPID_TOKEN_SECONDS = 12 * 3600


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(value: str) -> bytes:
    value = value.strip()
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _hmac(key: bytes, data: bytes) -> bytes:
    return hmac.new(key, data, hashlib.sha256).digest()


def _hkdf(salt: bytes, ikm: bytes, info: bytes, length: int) -> bytes:
    """HKDF-SHA-256 for one block (``length`` <= 32), as RFC 8291 uses it."""
    prk = _hmac(salt, ikm)
    return _hmac(prk, info + b"\x01")[:length]


def _public_bytes(key: ec.EllipticCurvePublicKey) -> bytes:
    return key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)


def load_public_key(raw: bytes) -> ec.EllipticCurvePublicKey:
    """A P-256 public key from its 65-byte uncompressed point. Raises
    ``ValueError`` for anything else."""
    if len(raw) != 65 or raw[0] != 4:
        raise ValueError("Not an uncompressed P-256 point")
    return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)


def load_private_key(raw: bytes) -> ec.EllipticCurvePrivateKey:
    if len(raw) != 32:
        raise ValueError("Not a 32-byte P-256 private key")
    return ec.derive_private_key(int.from_bytes(raw, "big"), ec.SECP256R1())


def encrypt(
    plaintext: bytes,
    ua_public: bytes,
    auth_secret: bytes,
    *,
    as_private: ec.EllipticCurvePrivateKey | None = None,
    salt: bytes | None = None,
    record_size: int = RECORD_SIZE,
) -> bytes:
    """The ``aes128gcm`` body of a push message to a browser (RFC 8291,
    section 3.4): the header (salt, record size, the sender's public key)
    then one record. ``as_private`` and ``salt`` are fresh for each message;
    tests pass the RFC's values."""
    if len(auth_secret) != 16:
        raise ValueError("The auth secret must be 16 bytes")
    if len(plaintext) > record_size - 86 - 16 - 1:
        raise ValueError("The push payload is too long for one record")
    ua_key = load_public_key(ua_public)
    as_private = as_private or ec.generate_private_key(ec.SECP256R1())
    as_public = _public_bytes(as_private.public_key())
    salt = salt if salt is not None else os.urandom(16)

    ecdh_secret = as_private.exchange(ec.ECDH(), ua_key)
    key_info = b"WebPush: info\x00" + ua_public + as_public
    ikm = _hkdf(auth_secret, ecdh_secret, key_info, 32)
    cek = _hkdf(salt, ikm, b"Content-Encoding: aes128gcm\x00", 16)
    nonce = _hkdf(salt, ikm, b"Content-Encoding: nonce\x00", 12)

    # One record, the last: the content, then the delimiter 0x02, no padding.
    record = AESGCM(cek).encrypt(nonce, plaintext + b"\x02", None)
    header = salt + struct.pack("!I", record_size) + bytes([len(as_public)]) + as_public
    return header + record


def generate_vapid_keys() -> VapidKeys:
    private = ec.generate_private_key(ec.SECP256R1())
    return vapid_keys_from(
        b64url_encode(private.private_numbers().private_value.to_bytes(32, "big"))
    )


def vapid_keys_from(private_key: str) -> VapidKeys:
    """The key pair of a stored private key (its public key is derived)."""
    private = load_private_key(b64url_decode(private_key))
    return VapidKeys(
        private_key=private_key,
        public_key=b64url_encode(_public_bytes(private.public_key())),
    )


def push_origin(endpoint: str) -> str:
    parts = urlsplit(endpoint)
    return f"{parts.scheme}://{parts.netloc}"


def vapid_token(
    endpoint: str,
    vapid: VapidKeys,
    subject: str,
    *,
    now: float | None = None,
    lifetime: int = VAPID_TOKEN_SECONDS,
) -> str:
    """The signed JWT of RFC 8292: the push service's origin as ``aud``, an
    expiry, and the contact ``sub`` (a ``mailto:`` or ``https:`` URL)."""
    private = load_private_key(b64url_decode(vapid.private_key))
    issued = int(now if now is not None else time.time())
    claims = {"aud": push_origin(endpoint), "exp": issued + lifetime, "sub": subject}
    return jwt.encode(claims, private, algorithm="ES256", headers={"typ": "JWT"})


def vapid_authorization(
    endpoint: str, vapid: VapidKeys, subject: str, *, now: float | None = None
) -> str:
    """The ``Authorization`` header value (RFC 8292, section 3)."""
    token = vapid_token(endpoint, vapid, subject, now=now)
    return f"vapid t={token}, k={vapid.public_key}"


def endpoint_host_allowed(endpoint: str, allowed_hosts: tuple[str, ...]) -> bool:
    """``endpoint`` is an ``https`` URL on one of the push services named in
    ``allowed_hosts`` (a host, or ``*.`` and a domain). Thus a user cannot
    make the server send requests to any other host."""
    try:
        parts = urlsplit(endpoint)
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host or parts.username or parts.password:
        return False
    for allowed in allowed_hosts:
        allowed = allowed.lower()
        if allowed.startswith("*."):
            if host.endswith(allowed[1:]):
                return True
        elif host == allowed:
            return True
    return False


# The push services of the browsers Nexus supports: Chrome and Edge (FCM, WNS),
# Firefox (Mozilla autopush), Safari and iPhone Home Screen web apps (Apple).
DEFAULT_PUSH_HOSTS: tuple[str, ...] = (
    "fcm.googleapis.com",
    "android.googleapis.com",
    "updates.push.services.mozilla.com",
    "*.push.services.mozilla.com",
    "*.push.apple.com",
    "*.notify.windows.com",
)


class HttpxPushSender:
    """Sends push messages over HTTP with ``httpx``.

    A 404 or 410 means the subscription is gone. A 429 or a 5xx is tried
    again, up to ``attempts`` times, after ``Retry-After`` (at most
    ``max_delay`` seconds) or an exponential delay. Redirects are not
    followed.
    """

    def __init__(
        self,
        *,
        timeout: float = 10.0,
        attempts: int = 3,
        base_delay: float = 1.0,
        max_delay: float = 30.0,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._client = client or httpx.Client(timeout=timeout, follow_redirects=False)
        self._attempts = max(1, attempts)
        self._base_delay = base_delay
        self._max_delay = max_delay
        self._sleep = sleep

    def close(self) -> None:
        self._client.close()

    def send(
        self, device: PushDevice, message: PushMessage, vapid: VapidKeys, subject: str
    ) -> PushResult:
        try:
            ua_public = b64url_decode(device.p256dh)
            auth_bytes = b64url_decode(device.auth)
            load_public_key(ua_public)
            if len(auth_bytes) != 16:
                raise ValueError("the auth value is not 16 bytes")
        except ValueError as exc:
            # The stored keys are not usable: the subscription cannot work.
            return PushResult("gone", None, f"invalid subscription keys: {exc}")
        try:
            body = encrypt(message.payload, ua_public, auth_bytes)
        except ValueError as exc:
            # The message is wrong (too long), not the device: keep it.
            return PushResult("failed", None, f"push not encrypted: {exc}")
        headers = {
            "TTL": str(max(0, int(message.ttl_seconds))),
            "Urgency": message.urgency,
            "Content-Encoding": "aes128gcm",
            "Content-Type": "application/octet-stream",
        }
        if message.topic:
            headers["Topic"] = message.topic
        result = PushResult("failed", None, "not sent")
        for attempt in range(self._attempts):
            # A fresh token for each try: a long Retry-After must not expire it.
            headers["Authorization"] = vapid_authorization(
                device.endpoint, vapid, subject
            )
            try:
                response = self._client.post(
                    device.endpoint, content=body, headers=headers
                )
            except httpx.HTTPError as exc:
                result = PushResult("failed", None, type(exc).__name__)
                retry_after = None
            else:
                status = response.status_code
                if 200 <= status < 300:
                    return PushResult("sent", status)
                if status in (404, 410):
                    return PushResult("gone", status)
                result = PushResult("failed", status, _reason(response))
                if status != 429 and status < 500:
                    return result
                retry_after = _retry_after(response)
            if attempt + 1 < self._attempts:
                delay = (
                    retry_after
                    if retry_after is not None
                    else self._base_delay * (2**attempt)
                )
                self._sleep(min(self._max_delay, max(0.0, delay)))
        return result


def _reason(response: httpx.Response) -> str:
    # Push services answer with a short reason; never more than a line of it.
    text = response.text.strip().splitlines()[0] if response.text.strip() else ""
    return text[:200]


def _retry_after(response: httpx.Response) -> float | None:
    value = response.headers.get("Retry-After")
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None

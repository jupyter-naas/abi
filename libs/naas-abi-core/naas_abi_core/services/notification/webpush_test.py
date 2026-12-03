"""Web push: the RFC 8291 test vectors, the VAPID token (RFC 8292), and the
sender against a fake push service (a local HTTP server)."""

from __future__ import annotations

import http.server
import json
import struct
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from naas_abi_core.engine.call_context import CallContext, use_call_context, user
from naas_abi_core.services.notification.adapters.secondary.NotificationEngineAdapters import (
    MemoryVapidKeyStore,
)
from naas_abi_core.services.notification.adapters.secondary.NotificationMemoryStore import (
    NotificationMemoryStore,
)
from naas_abi_core.services.notification.NotificationPorts import (
    NEEDS_YOU,
    OpenGate,
    PushDevice,
    PushMessage,
)
from naas_abi_core.services.notification.NotificationService import (
    NotificationService,
)
from naas_abi_core.services.notification.webpush import (
    DEFAULT_PUSH_HOSTS,
    HttpxPushSender,
    _hkdf,
    b64url_decode,
    b64url_encode,
    encrypt,
    endpoint_host_allowed,
    generate_vapid_keys,
    load_private_key,
    load_public_key,
    vapid_authorization,
    vapid_keys_from,
    vapid_token,
)

# RFC 8291, Appendix A.
PLAINTEXT = b"When I grow up, I want to be a watermelon"
AS_SCALAR = "yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"
AS_PUBLIC = "BP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A8"
UA_SCALAR = "q1dXpw3UpT5VOmu_cf_v6ih07Aems3njxI-JWgLcM94"
UA_PUBLIC = "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"
SALT = "DGv6ra1nlYgDCS1FRnbzlw"
UA_RANDOM16 = "BTBZMqHH6r4Tts7J_aSIgg"
ECDH_VALUE = "kyrL1jIIOHEzg3sM2ZWRHDRB62YACZhhSlknJ672kSs"
IKM = "S4lYMb_L0FxCeq0WhDx813KgSYqU26kOyzWUdsXYyrg"
CEK = "oIhVW04MRdy2XN9CiKLxTg"
NONCE = "4h_95klXJ5E_qnoN"
MESSAGE = (
    "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vC"
    "YLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXL"
    "WyouBWLVWGNWQexSgSxsj_Qulcy4a-fN"
)


def test_rfc8291_message_encryption_test_vector():
    body = encrypt(
        PLAINTEXT,
        b64url_decode(UA_PUBLIC),
        b64url_decode(UA_RANDOM16),
        as_private=load_private_key(b64url_decode(AS_SCALAR)),
        salt=b64url_decode(SALT),
    )
    assert b64url_encode(body) == MESSAGE


def test_rfc8291_intermediate_values():
    as_private = load_private_key(b64url_decode(AS_SCALAR))
    assert vapid_keys_from(AS_SCALAR).public_key == AS_PUBLIC
    ua_public = b64url_decode(UA_PUBLIC)
    ecdh = as_private.exchange(ec.ECDH(), load_public_key(ua_public))
    assert b64url_encode(ecdh) == ECDH_VALUE
    key_info = b"WebPush: info\x00" + ua_public + b64url_decode(AS_PUBLIC)
    ikm = _hkdf(b64url_decode(UA_RANDOM16), ecdh, key_info, 32)
    assert b64url_encode(ikm) == IKM
    salt = b64url_decode(SALT)
    assert (
        b64url_encode(_hkdf(salt, ikm, b"Content-Encoding: aes128gcm\x00", 16)) == CEK
    )
    assert b64url_encode(_hkdf(salt, ikm, b"Content-Encoding: nonce\x00", 12)) == NONCE


def decrypt(body: bytes, ua_private: ec.EllipticCurvePrivateKey, auth: bytes) -> bytes:
    """What the browser does (RFC 8291 and RFC 8188), to check a round trip."""
    salt, (record_size,), id_length = (
        body[:16],
        struct.unpack("!I", body[16:20]),
        body[20],
    )
    as_public = body[21 : 21 + id_length]
    record = body[21 + id_length :]
    assert record_size == 4096 and len(record) <= record_size
    ua_public = ua_private.public_key().public_bytes(
        Encoding.X962, PublicFormat.UncompressedPoint
    )
    ecdh = ua_private.exchange(ec.ECDH(), load_public_key(as_public))
    ikm = _hkdf(auth, ecdh, b"WebPush: info\x00" + ua_public + as_public, 32)
    cek = _hkdf(salt, ikm, b"Content-Encoding: aes128gcm\x00", 16)
    nonce = _hkdf(salt, ikm, b"Content-Encoding: nonce\x00", 12)
    plain = AESGCM(cek).decrypt(nonce, record, None)
    assert plain.endswith(b"\x02")  # the last record
    return plain[:-1]


def test_a_fresh_message_decrypts_in_the_browser():
    ua_private = load_private_key(b64url_decode(UA_SCALAR))
    auth = b64url_decode(UA_RANDOM16)
    payload = json.dumps({"title": "Approve", "body": "é" * 50}).encode()
    first = encrypt(payload, b64url_decode(UA_PUBLIC), auth)
    second = encrypt(payload, b64url_decode(UA_PUBLIC), auth)
    assert first != second  # a fresh key and salt each time
    assert decrypt(first, ua_private, auth) == payload


def test_encrypt_refuses_bad_keys_and_long_payloads():
    with pytest.raises(ValueError):
        encrypt(b"x", b"\x04" + b"\x00" * 64, b64url_decode(UA_RANDOM16))
    with pytest.raises(ValueError):
        encrypt(b"x", b64url_decode(UA_PUBLIC), b"short")
    with pytest.raises(ValueError):
        encrypt(b"x" * 4000, b64url_decode(UA_PUBLIC), b64url_decode(UA_RANDOM16))


def test_the_vapid_token():
    keys = generate_vapid_keys()
    now = time.time()
    endpoint = "https://fcm.googleapis.com/fcm/send/abc:def"
    token = vapid_token(endpoint, keys, "https://nexus.example", now=now)
    assert jwt.get_unverified_header(token) == {"alg": "ES256", "typ": "JWT"}
    public = load_public_key(b64url_decode(keys.public_key))
    claims = jwt.decode(
        token, public, algorithms=["ES256"], audience="https://fcm.googleapis.com"
    )
    assert claims["sub"] == "https://nexus.example"
    assert now < claims["exp"] <= now + 24 * 3600
    header = vapid_authorization(endpoint, keys, "mailto:ops@example.com")
    t, k = header.removeprefix("vapid ").split(", ")
    assert k == f"k={keys.public_key}" and t.startswith("t=")
    assert len(b64url_decode(keys.public_key)) == 65
    assert vapid_keys_from(keys.private_key) == keys


def test_endpoints_must_be_https_on_a_known_push_service():
    allowed = DEFAULT_PUSH_HOSTS
    assert endpoint_host_allowed("https://fcm.googleapis.com/fcm/send/x", allowed)
    assert endpoint_host_allowed("https://web.push.apple.com/QG", allowed)
    assert endpoint_host_allowed(
        "https://updates.push.services.mozilla.com/wpush/v2/x", allowed
    )
    assert endpoint_host_allowed("https://db5p.notify.windows.com/w/?token=x", allowed)
    for endpoint in (
        "http://fcm.googleapis.com/x",
        "https://fcm.googleapis.com.evil.example/x",
        "https://evilpush.apple.com/x",
        "https://127.0.0.1/x",
        "https://user@fcm.googleapis.com/x",
        "not a url",
    ):
        assert not endpoint_host_allowed(endpoint, allowed), endpoint


# -- the sender against a fake push service -------------------------------------------


class PushService(http.server.BaseHTTPRequestHandler):
    statuses: list[int] = []
    received: list[dict] = []

    def do_POST(self) -> None:
        length = int(self.headers["Content-Length"])
        PushService.received.append(
            {"headers": dict(self.headers), "body": self.rfile.read(length)}
        )
        status = PushService.statuses.pop(0) if PushService.statuses else 201
        self.send_response(status)
        if status == 429:
            self.send_header("Retry-After", "0")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args) -> None:
        return None


@contextmanager
def push_service(*statuses: int) -> Iterator[str]:
    PushService.statuses = list(statuses)
    PushService.received = []
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), PushService)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/push/abc"
    finally:
        server.shutdown()
        server.server_close()


def device(endpoint: str, application_server_key: str = "") -> PushDevice:
    return PushDevice(
        id="d1",
        recipient="bob",
        endpoint=endpoint,
        p256dh=UA_PUBLIC,
        auth=UA_RANDOM16,
        label="Laptop",
        added_at=datetime(2026, 12, 1, tzinfo=UTC),
        application_server_key=application_server_key,
    )


MESSAGE_OUT = PushMessage(payload=b'{"title":"T"}', ttl_seconds=3600, urgency="high")


def test_the_sender_posts_an_encrypted_signed_push():
    keys = generate_vapid_keys()
    sleeps: list[float] = []
    with push_service(201) as endpoint:
        result = HttpxPushSender(sleep=sleeps.append).send(
            device(endpoint), MESSAGE_OUT, keys, "mailto:ops@example.com"
        )
    assert result.outcome == "sent" and result.status == 201
    [request] = PushService.received
    headers = {k.lower(): v for k, v in request["headers"].items()}
    assert headers["ttl"] == "3600" and headers["urgency"] == "high"
    assert headers["content-encoding"] == "aes128gcm"
    assert headers["authorization"].startswith("vapid t=")
    ua_private = load_private_key(b64url_decode(UA_SCALAR))
    assert (
        decrypt(request["body"], ua_private, b64url_decode(UA_RANDOM16))
        == MESSAGE_OUT.payload
    )
    assert sleeps == []


def test_the_sender_tries_again_on_429_and_5xx_then_stops():
    keys = generate_vapid_keys()
    sleeps: list[float] = []
    with push_service(429, 503, 201) as endpoint:
        result = HttpxPushSender(sleep=sleeps.append).send(
            device(endpoint), MESSAGE_OUT, keys, "mailto:ops@example.com"
        )
    assert result.outcome == "sent" and len(PushService.received) == 3
    assert sleeps == [0.0, 2.0]  # Retry-After: 0, then the exponential delay
    with push_service(500, 500, 500, 500) as endpoint:
        result = HttpxPushSender(sleep=lambda _s: None).send(
            device(endpoint), MESSAGE_OUT, keys, "mailto:ops@example.com"
        )
    assert result.outcome == "failed" and result.status == 500
    assert len(PushService.received) == 3
    with push_service(400) as endpoint:
        result = HttpxPushSender(sleep=lambda _s: None).send(
            device(endpoint), MESSAGE_OUT, keys, "mailto:ops@example.com"
        )
    assert result.outcome == "failed" and len(PushService.received) == 1


@pytest.mark.parametrize("status", [404, 410])
def test_a_device_the_push_service_does_not_know_is_removed(status):
    store = NotificationMemoryStore()
    vapid = MemoryVapidKeyStore()
    service = NotificationService(
        store,
        push_sender=HttpxPushSender(sleep=lambda _s: None),
        gate=OpenGate(),
        vapid_store=vapid,
        push_runner=lambda work: work(),
    )
    with use_call_context(CallContext(principal=user("bob"))):
        public = service.vapid_public_key()
    with push_service(status) as endpoint:
        store.put_device(device(endpoint, application_server_key=public))
        service.notify(["bob"], NEEDS_YOU, "k", "Title", "Body", "/x")
    assert len(PushService.received) == 1
    assert store.list_devices("bob") == []


def test_a_failed_push_counts_on_the_device():
    store = NotificationMemoryStore()
    service = NotificationService(
        store,
        push_sender=HttpxPushSender(sleep=lambda _s: None),
        gate=OpenGate(),
        vapid_store=MemoryVapidKeyStore(),
        push_runner=lambda work: work(),
    )
    with use_call_context(CallContext(principal=user("bob"))):
        public = service.vapid_public_key()
    with push_service(500, 500, 500) as endpoint:
        store.put_device(device(endpoint, application_server_key=public))
        service.notify(["bob"], NEEDS_YOU, "k", "Title", "Body", "/x")
    [kept] = store.list_devices("bob")
    assert kept.failures == 1 and kept.last_success_at is None

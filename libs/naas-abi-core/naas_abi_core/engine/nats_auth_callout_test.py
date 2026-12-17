import asyncio
import threading
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.engine.nats_auth_callout import AUTH_SUBJECT, AuthCallout
from naas_abi_core.engine.nats_connection_warden import Admissions, Connection
from naas_abi_core.engine.nats_nkeys import (
    PREFIX_SERVER,
    PREFIX_USER,
    KeyPair,
    decode_jwt,
    encode_jwt,
)
from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import (
    IAMStoreMemory,
)
from naas_abi_core.services.iam.IAMPorts import IAMError, KeyRefusedError
from naas_abi_core.services.iam.IAMService import IAMService

KEY = "abi_sk_aaaaaaaaaaaaaaaa_dGVzdC1vbmx5LXNlcnZpY2Uta2V5"


def _request(user: str = "sa", password: str = KEY) -> dict:
    return {
        "nats": {
            "user_nkey": KeyPair.create(PREFIX_USER).public_key,
            "server_id": {"id": "SERVER"},
            "client_info": {"host": "127.0.0.1"},
            "connect_opts": {"user": user, "pass": password},
        }
    }


class _Failing:
    def __init__(self, error: Exception) -> None:
        self.error = error

    def authenticate_key(self, value):
        raise self.error


@pytest.mark.parametrize(
    "error",
    [
        KeyRefusedError(),
        IAMError("boom"),
        ValueError("a store returned nonsense"),
        RuntimeError("the store is down"),
    ],
)
def test_every_failure_is_answered_with_a_refusal(error):
    """An unanswered request would hold the connection until the server's
    own timeout, and kill the task silently."""
    callout = AuthCallout(
        SimpleNamespace(authenticate_key=_Failing(error).authenticate_key),
        KeyPair.create().seed,
        "nats://127.0.0.1:1",
    )
    response = decode_jwt(callout.answer(_request()))
    body = response["nats"]
    assert body["type"] == "authorization_response"
    assert body["error"] and "jwt" not in body


# -- the pass, and the admission the warden checks ------------------------------


def _module_key(
    expires_at: datetime | None = None, name: str = "module/default/people"
) -> tuple[IAMService, str, str]:
    iam = IAMService(IAMStoreMemory())
    iam.bootstrap()
    with as_service_account("engine"):
        account = iam.create_service_account(name)
        key = iam.create_key(account.id, expires_at=expires_at)
    return iam, account.id, key.value


def _admit(callout: AuthCallout, key: str, client_id: int = 7) -> dict:
    request = _request(password=key)
    request["nats"]["client_info"]["id"] = client_id
    response = decode_jwt(callout.answer(request))
    return decode_jwt(response["nats"]["jwt"])


def test_a_pass_lasts_until_its_key_expires_and_no_longer_by_default():
    """Connections end on IAM changes (the warden), not on a timer. A module's
    key always expires (in a year by default); another account's need not."""
    iam, _, key = _module_key(name="scripts/nightly")
    callout = AuthCallout(iam, KeyPair.create().seed, "nats://127.0.0.1:1")
    assert "exp" not in _admit(callout, key)

    expiry = datetime.now(UTC) + timedelta(days=3)
    iam, _, key = _module_key(expires_at=expiry)
    callout = AuthCallout(iam, KeyPair.create().seed, "nats://127.0.0.1:1")
    assert _admit(callout, key)["exp"] == int(expiry.timestamp())


def test_each_admission_is_recorded_for_the_warden():
    iam, account_id, key = _module_key()
    admissions = Admissions()
    callout = AuthCallout(
        iam, KeyPair.create().seed, "nats://127.0.0.1:1", admissions=admissions
    )
    _admit(callout, key, client_id=42)
    admitted = admissions.get(Connection("SERVER", 42))
    assert admitted is not None
    assert admitted.principal_id == account_id
    assert admitted.key_id == key.split("_")[2]
    assert admitted.permissions == iam.connection_permissions(
        account_id, admitted.key_id
    )


def test_a_refused_connection_is_not_recorded():
    admissions = Admissions()
    callout = AuthCallout(
        SimpleNamespace(authenticate_key=_Failing(KeyRefusedError()).authenticate_key),
        KeyPair.create().seed,
        "nats://127.0.0.1:1",
        admissions=admissions,
    )
    callout.answer(_request())
    assert len(admissions) == 0


# -- what the callout answers: the server's own requests only (finding E3) --------


SERVER = KeyPair.create(PREFIX_SERVER)
SERVER_INBOX = "$SYS._INBOX.W5auZyhY.Si63Z0AZ"


def _signed(signer: KeyPair = SERVER, server_id: str | None = None, key=KEY) -> bytes:
    """A request as nats-server sends it: a JWT its own nkey signs."""
    request = _request(password=key)
    request["nats"]["server_id"] = {"id": server_id or signer.public_key}
    request["nats"]["client_info"]["id"] = 9
    return encode_jwt(request, signer).encode()


def _served(callout: AuthCallout, *, subject=AUTH_SUBJECT, reply=SERVER_INBOX, data):
    msg = SimpleNamespace(subject=subject, reply=reply, data=data, respond=AsyncMock())

    async def serve():
        await callout._handle(msg)
        await asyncio.gather(*list(callout._tasks))

    asyncio.run(serve())
    return msg.respond


def _connected(callout: AuthCallout, server: KeyPair = SERVER) -> AuthCallout:
    callout._nc = SimpleNamespace(
        _server_info={"server_id": server.public_key}, max_payload=1024 * 1024
    )
    return callout


def test_the_servers_own_request_is_answered_and_recorded():
    iam, _, key = _module_key()
    admissions = Admissions()
    callout = _connected(
        AuthCallout(iam, KeyPair.create().seed, "nats://x:1", admissions=admissions)
    )
    respond = _served(callout, data=_signed(key=key))
    respond.assert_awaited_once()
    assert admissions.get(Connection(SERVER.public_key, 9)) is not None


@pytest.mark.parametrize(
    "where",
    [
        # A module's queued message, delivered by a fetch it aimed here: the
        # subject is its topic's, the reply JetStream's acknowledgement.
        {"subject": "demo.inbox.a", "reply": "$JS.ACK.naas-abi-x.c.1.5.5.1.0"},
        {"reply": "$JS.ACK.naas-abi-x.c.1.5.5.1.0"},
        {"reply": ""},  # a pub ack aimed here has no reply
        {"reply": "_INBOX.someone.else"},
    ],
)
def test_a_request_the_server_did_not_send_records_nothing(where):
    iam, _, key = _module_key()
    admissions = Admissions()
    callout = _connected(
        AuthCallout(iam, KeyPair.create().seed, "nats://x:1", admissions=admissions)
    )
    respond = _served(callout, data=_signed(key=key), **where)
    respond.assert_not_awaited()
    assert len(admissions) == 0


def test_a_request_signed_by_another_key_than_the_servers_records_nothing():
    """Self-signed: any nkey signs a JWT naming itself as the server."""
    iam, _, key = _module_key()
    admissions = Admissions()
    callout = _connected(
        AuthCallout(iam, KeyPair.create().seed, "nats://x:1", admissions=admissions)
    )
    forger = KeyPair.create(PREFIX_SERVER)
    for data in (
        _signed(forger, key=key),
        _signed(forger, server_id=SERVER.public_key, key=key),
    ):
        _served(callout, data=data).assert_not_awaited()
    assert len(admissions) == 0


# -- limits (finding E8) --------------------------------------------------------------


def test_a_modules_pass_carries_finite_limits():
    iam, _, key = _module_key()
    callout = _connected(AuthCallout(iam, KeyPair.create().seed, "nats://x:1"))
    limits = _admit(callout, key)["nats"]
    assert 0 < limits["subs"] <= 4096
    # The broker's own max_payload: a module never sends more than it allows.
    assert limits["payload"] == 1024 * 1024
    # nats-server enforces no data limit on a user: none is claimed.
    assert limits["data"] == -1


def test_logins_beyond_the_pending_bound_are_dropped_not_queued():
    iam, _, key = _module_key()
    callout = _connected(
        AuthCallout(iam, KeyPair.create().seed, "nats://x:1", max_pending=2)
    )
    started = threading.Event()
    release = threading.Event()
    answer = callout._answer

    def slow(request):
        started.set()
        release.wait(5)
        return answer(request)

    callout._answer = slow
    messages = [
        SimpleNamespace(
            subject=AUTH_SUBJECT,
            reply=SERVER_INBOX,
            data=_signed(key=key),
            respond=AsyncMock(),
        )
        for _ in range(5)
    ]

    async def flood():
        for msg in messages:
            await callout._handle(msg)
        assert len(callout._tasks) == 2
        await asyncio.to_thread(started.wait, 5)
        release.set()
        await asyncio.gather(*list(callout._tasks))

    asyncio.run(flood())
    assert sum(m.respond.await_count for m in messages) == 2

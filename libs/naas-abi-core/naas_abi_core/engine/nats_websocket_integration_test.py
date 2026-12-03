"""Enrolled machines over the broker's TLS WebSocket listener.

A real ``nats-server`` on ABI's own ``.deploy/docker/nats/nats.conf`` (its
static users, its auth callout, its ``websocket`` listener), with TLS on the
listener: a certificate made here stands for the deployment's edge, which ends
TLS in front of the ``no_tls`` listener. The engine's responder, connection
warden and IAM run in this process; clients log in through the SDK transport.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import secrets
import socket
import ssl
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import nats
import nats.aio.client
import pytest
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.engine.nats_auth_callout import AuthCallout
from naas_abi_core.engine.nats_connection_warden import Admissions, ConnectionWarden
from naas_abi_core.engine.nats_nkeys import KeyPair
from naas_abi_core.engine.nats_test_server import (
    native_nats_server,
    nats_server_binary,
)
from naas_abi_core.services.iam.adapters.primary.iam__primary_adapter__NATS import (
    IAMPrimaryAdapterNATS,
)
from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import (
    IAMStoreMemory,
)
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_proto.iam.v1 import iam_pb2 as pb
from naas_abi_sdk.transport import RPCError, Transport

pytestmark = pytest.mark.skipif(
    nats_server_binary() is None, reason="nats-server is not installed"
)

# A kernel service subject: a machine holds no grant to it.
SECRET_GET = "abi.svc.secret.v1.get"
# The broker configuration the deployments ship (``abi deploy local`` renders
# the same text).
NATS_CONF = Path(__file__).resolve().parents[4] / ".deploy/docker/nats/nats.conf"
MONITORING_LINE = 'http: "nats-monitor:8222"\n'
LISTENER = "  port: 8080\n  no_tls: true\n"
# How long a revoked machine may stay connected: the warden reads the store's
# revision every 2 s (its default), as for any change another process makes.
CUT_OFF_SECONDS = 6.0


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _certificates(directory: Path) -> tuple[Path, Path, Path]:
    """A private CA, and a server certificate for 127.0.0.1 it signed:
    (CA file, certificate file, key file)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    now = datetime.now(UTC)

    def name(common: str) -> x509.Name:
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common)])

    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca = (
        x509.CertificateBuilder()
        .subject_name(name("test edge CA"))
        .issuer_name(name("test edge CA"))
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )
    key = ec.generate_private_key(ec.SECP256R1())
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name("localhost"))
        .issuer_name(ca.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(
            x509.SubjectAlternativeName(
                [
                    x509.DNSName("localhost"),
                    x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
                ]
            ),
            critical=False,
        )
        .add_extension(
            x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]),
            critical=False,
        )
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )
    ca_file, cert_file, key_file = (
        directory / "ca.pem",
        directory / "server.pem",
        directory / "server-key.pem",
    )
    ca_file.write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    cert_file.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return ca_file, cert_file, key_file


@pytest.fixture
def stack(tmp_path, monkeypatch):
    """The broker of a deployment, with its listener for enrolled machines."""
    # As `abi deploy` makes them (admin_credentials.generate_nats_password):
    # nats.conf reads $VAR as a config value, which must not start with a
    # digit or "-".
    engine_pw, auth_pw, sys_pw = (f"nats-{secrets.token_urlsafe(16)}" for _ in range(3))
    issuer = KeyPair.create()
    ca_file, cert_file, key_file = _certificates(tmp_path)
    ws_port = _free_port()
    shipped = NATS_CONF.read_text(encoding="utf-8")
    assert MONITORING_LINE in shipped and LISTENER in shipped
    # As shipped, but for the monitoring address (a compose network alias) and
    # the edge's TLS, which the listener holds itself here.
    config = shipped.replace(MONITORING_LINE, "").replace(
        LISTENER,
        f"  host: 127.0.0.1\n  port: {ws_port}\n"
        f'  tls {{ cert_file: "{cert_file}", key_file: "{key_file}" }}\n',
    )
    # nats.conf reads them from the environment (nats-server inherits it).
    monkeypatch.setenv("NATS_ENGINE_PASSWORD", engine_pw)
    monkeypatch.setenv("NATS_AUTH_PASSWORD", auth_pw)
    monkeypatch.setenv("NATS_SYSTEM_PASSWORD", sys_pw)
    monkeypatch.setenv("NATS_AUTH_CALLOUT_ISSUER", issuer.public_key)
    with native_nats_server(tmp_path, config=config) as url:
        deadline = time.monotonic() + 5
        while True:  # the WebSocket listener starts with the client port
            try:
                socket.create_connection(("127.0.0.1", ws_port), timeout=0.1).close()
                break
            except OSError:
                assert time.monotonic() < deadline, "no WebSocket listener"
                time.sleep(0.02)
        store = IAMStoreMemory()
        iam = IAMService(store)
        iam.bootstrap()
        host = url.removeprefix("nats://")
        yield {
            "url": url,
            "wss": f"wss://127.0.0.1:{ws_port}/nats",
            "tls": ssl.create_default_context(cafile=str(ca_file)),
            "engine": f"nats://engine:{engine_pw}@{host}",
            "auth": f"nats://auth:{auth_pw}@{host}",
            "sys": f"nats://sys:{sys_pw}@{host}",
            "passwords": {"engine": engine_pw, "auth": auth_pw, "sys": sys_pw},
            "issuer": issuer,
            "iam": iam,
            "store": store,
        }


def account(iam: IAMService, name: str) -> tuple[str, str]:
    """A service account and a key for it."""
    with as_service_account("engine"):
        record = iam.create_service_account(name)
        return record.id, iam.create_key(record.id).value


def run(stack, scenario):
    """The engine's side of the broker: the callout, the warden (its default
    revision check), IAM's NATS endpoints and a kernel service."""

    async def main():
        engine = await nats.connect(stack["engine"])
        admissions = Admissions()
        callout = AuthCallout(
            stack["iam"], stack["issuer"].seed, stack["auth"], admissions=admissions
        )
        await callout.start()
        warden = ConnectionWarden(
            stack["iam"],
            admissions,
            stack["sys"],
            settle_seconds=0.05,
            first_sweep_seconds=3600,
        )
        await warden.start()
        primary = IAMPrimaryAdapterNATS(stack["iam"], stack["iam"].verifier())
        await primary.start(engine)
        served: list[str] = []

        async def kernel(msg):
            served.append(msg.subject)
            await msg.respond(b"")

        await engine.subscribe(SECRET_GET, cb=kernel)
        await engine.flush()
        try:
            return await scenario(engine, served)
        finally:
            await primary.stop()
            await warden.stop()
            await callout.stop()
            await engine.close()

    return asyncio.run(main())


def _collect(errors: list[str]):
    async def collect(error):
        errors.append(str(error))

    return collect


def machine_transport(stack, key: str, errors: list[str], events: list[str]):
    async def disconnected():
        events.append("disconnected")

    async def reconnected():
        events.append("reconnected")

    return Transport(
        stack["wss"],
        key,
        timeout=2,
        tls=stack["tls"],
        reconnect_time_wait=0.2,
        error_cb=_collect(errors),
        disconnected_cb=disconnected,
        reconnected_cb=reconnected,
    )


def violated(errors: list[str]) -> bool:
    return any("permissions violation" in error.lower() for error in errors)


def test_a_machine_connects_over_tls_websocket_with_its_own_key_and_is_confined(
    stack,
):
    iam = stack["iam"]
    _, key = account(iam, "machine/ada-laptop")

    async def scenario(engine, served):
        errors: list[str] = []
        transport = machine_transport(stack, key, errors, [])
        try:
            nc = await transport.connect()
            assert nc.connected_url.scheme == "wss"
            # Allowed: IAM's self-service subjects, the key exchange among them.
            reply = await nc.request(
                "abi.iam.v1.jwks", pb.JwksRequest().SerializeToString(), timeout=2
            )
            assert "keys" in pb.JwksResponse.FromString(reply.data).jwks_json
            assert await transport.access_token()
            # Refused by the broker: a kernel service's subjects.
            with contextlib.suppress(Exception):
                await nc.request(SECRET_GET, b"", timeout=1)
            await asyncio.sleep(0.2)
            assert violated(errors)
            assert SECRET_GET not in served
        finally:
            await transport.close()

    run(stack, scenario)


def test_a_revoked_machine_is_cut_off_within_seconds_and_cannot_come_back(stack):
    iam, store = stack["iam"], stack["store"]
    account_id, key = account(iam, "machine/ada-laptop")
    # `abi iam machine revoke` is another process on the same store: it
    # revokes there and publishes the change notice.
    operator = IAMService(store)

    async def scenario(engine, served):
        errors: list[str] = []
        events: list[str] = []
        transport = machine_transport(stack, key, errors, events)
        try:
            nc = await transport.connect()
            await nc.request(
                "abi.iam.v1.jwks", pb.JwksRequest().SerializeToString(), timeout=2
            )

            with as_service_account("engine"):
                await asyncio.to_thread(
                    operator.revoke_key, account_id, key.split("_")[2]
                )
            await engine.publish(
                "abi.iam.v1.changed",
                pb.ChangeEvent(revision=store.revision()).SerializeToString(),
            )
            revoked_at = time.monotonic()
            while "disconnected" not in events:
                assert time.monotonic() - revoked_at < CUT_OFF_SECONDS, (
                    "the revoked machine kept its connection"
                )
                await asyncio.sleep(0.05)
            # nats-py tries again, and the callout refuses each attempt.
            await asyncio.sleep(1.5)
            assert "reconnected" not in events
            assert not nc.is_connected
            assert any("authorization violation" in e.lower() for e in errors)
        finally:
            await transport.close()

        # A new login with the key is refused too.
        refused = Transport(
            stack["wss"],
            key,
            timeout=2,
            tls=stack["tls"],
            allow_reconnect=False,
            max_reconnect_attempts=0,
        )
        with pytest.raises(Exception, match="(?i)authorization"):
            await refused.connect()
        await refused.close()

    run(stack, scenario)


@pytest.mark.parametrize("name", ["module/default/people", "ci/nightly"])
def test_any_other_key_is_refused_on_the_listener_and_works_on_the_client_port(
    stack, name
):
    _, key = account(stack["iam"], name)

    async def scenario(engine, served):
        on_websocket = Transport(
            stack["wss"],
            key,
            timeout=2,
            tls=stack["tls"],
            allow_reconnect=False,
            max_reconnect_attempts=0,
        )
        with pytest.raises(Exception, match="(?i)authorization"):
            await on_websocket.connect()
        await on_websocket.close()

        on_client_port = Transport(stack["url"], key, timeout=2)
        try:
            nc = await on_client_port.connect()
            reply = await nc.request(
                "abi.iam.v1.jwks", pb.JwksRequest().SerializeToString(), timeout=2
            )
            assert "keys" in pb.JwksResponse.FromString(reply.data).jwks_json
        finally:
            await on_client_port.close()

    run(stack, scenario)


def test_a_machine_also_logs_in_on_the_client_port(stack):
    _, key = account(stack["iam"], "machine/build-1")

    async def scenario(engine, served):
        transport = Transport(stack["url"], key, timeout=2)
        try:
            assert await transport.access_token()
        finally:
            await transport.close()

    run(stack, scenario)


@pytest.mark.parametrize("user", ["engine", "auth", "sys"])
def test_the_static_users_log_in_on_the_client_port_only(stack, user):
    """They skip the callout, so its listener rule cannot hold them: nats.conf
    keeps them off the WebSocket listener (allowed_connection_types)."""
    password = stack["passwords"][user]

    async def scenario():
        refused = nats.aio.client.Client()
        try:
            with pytest.raises(Exception, match="(?i)authorization"):
                await refused.connect(
                    stack["wss"],
                    user=user,
                    password=password,
                    tls=stack["tls"],
                    allow_reconnect=False,
                    max_reconnect_attempts=0,
                    connect_timeout=2,
                )
        finally:
            await refused.close()  # its aiohttp session too
        nc = await nats.connect(
            stack["url"],
            user=user,
            password=password,
            allow_reconnect=False,
            connect_timeout=2,
        )
        await nc.close()

    asyncio.run(scenario())


# -- the node of an enrolled machine (node/v1) ------------------------------------------


def _node_token(account_id: str) -> str:
    from naas_abi_core.services.iam.modules import subject_token

    return subject_token(account_id)


def test_a_node_reaches_its_own_subtree_only_and_answers_the_engines_requests(stack):
    from naas_abi_proto.node import contract

    iam = stack["iam"]
    ours_id, ours_key = account(iam, "machine/ada-laptop-a1b2c3")
    theirs_id, _ = account(iam, "machine/bob-devbox-d4e5f6")
    ours, theirs = _node_token(ours_id), _node_token(theirs_id)

    async def scenario(engine, served):
        errors: list[str] = []
        heartbeats: list[str] = []
        stolen: list[str] = []

        async def heard(msg):
            heartbeats.append(msg.subject)

        async def leaked(msg):
            stolen.append(msg.subject)

        await engine.subscribe(contract.HEARTBEATS, cb=heard)
        await engine.subscribe(f"{contract.prefix(theirs)}.>", cb=leaked)
        await engine.flush()
        transport = machine_transport(stack, ours_key, errors, [])
        try:
            nc = await transport.connect()

            async def ping(msg):
                await msg.respond(b"pong")

            await nc.subscribe(contract.subject(ours, "ping"), cb=ping)
            await nc.flush()
            # The engine asks; the node answers on the reply inbox.
            reply = await engine.request(contract.subject(ours, "ping"), b"", timeout=2)
            assert reply.data == b"pong"
            # Its heartbeat reaches the engine.
            await nc.publish(contract.subject(ours, contract.HEARTBEAT), b"")
            await nc.flush()
            await asyncio.sleep(0.2)
            assert heartbeats == [contract.subject(ours, contract.HEARTBEAT)]
            assert not violated(errors)
            # Another node's subtree, every node's, and any other subject: refused.
            for pattern in (
                f"{contract.prefix(theirs)}.>",
                "abi.node.>",
                "abi.node.*.ping",
                "abi.svc.agent_session.v1.>",
            ):
                errors.clear()
                await nc.subscribe(pattern)
                await nc.flush()
                await asyncio.sleep(0.2)
                assert violated(errors), pattern
            for subject in (
                contract.subject(theirs, "ping"),
                contract.subject(theirs, contract.HEARTBEAT),
                "abi.svc.agent_session.v1.list_machines",
            ):
                errors.clear()
                await nc.publish(subject, b"")
                await nc.flush()
                await asyncio.sleep(0.2)
                assert violated(errors), subject
            assert stolen == []
            assert heartbeats == [contract.subject(ours, contract.HEARTBEAT)]
        finally:
            await transport.close()

    run(stack, scenario)


def test_a_node_rotates_its_own_key_and_cannot_touch_another_accounts_keys(stack):
    iam = stack["iam"]
    ours_id, ours_key = account(iam, "machine/ada-laptop-a1b2c3")
    theirs_id, theirs_key = account(iam, "machine/bob-devbox-d4e5f6")
    ours_key_id, theirs_key_id = ours_key.split("_")[2], theirs_key.split("_")[2]

    async def scenario(engine, served):
        errors: list[str] = []
        transport = machine_transport(stack, ours_key, errors, [])
        try:
            await transport.connect()

            async def call(operation, request, response_cls):
                return await transport.call(
                    f"abi.iam.v1.{operation}", request, response_cls
                )

            # Another account's keys: not listed, not made, not revoked.
            listed = await call(
                "list_keys",
                pb.ListKeysRequest(principal_id=theirs_id),
                pb.ListKeysResponse,
            )
            assert list(listed.keys) == []
            with pytest.raises(RPCError, match="NOT_FOUND|PERMISSION_DENIED"):
                await call(
                    "create_key",
                    pb.CreateKeyRequest(principal_id=theirs_id),
                    pb.CreateKeyResponse,
                )
            with pytest.raises(RPCError, match="NOT_FOUND|PERMISSION_DENIED"):
                await call(
                    "revoke_key",
                    pb.RevokeKeyRequest(principal_id=theirs_id, key_id=theirs_key_id),
                    pb.RevokeKeyResponse,
                )
            # Its own: a new key, then the old one revoked.
            made = await call(
                "create_key",
                pb.CreateKeyRequest(principal_id=ours_id, description="rotated"),
                pb.CreateKeyResponse,
            )
            assert made.value.startswith("abi_sk_")
            revoked = await call(
                "revoke_key",
                pb.RevokeKeyRequest(principal_id=ours_id, key_id=ours_key_id),
                pb.RevokeKeyResponse,
            )
            assert revoked.key.revoked_at.seconds > 0
            assert not violated(errors)
        finally:
            await transport.close()

        # The new key logs in; the old one is refused; the other account's
        # key still works.
        renewed = Transport(stack["wss"], made.value, timeout=2, tls=stack["tls"])
        try:
            assert await renewed.access_token()
        finally:
            await renewed.close()
        old = Transport(
            stack["wss"],
            ours_key,
            timeout=2,
            tls=stack["tls"],
            allow_reconnect=False,
            max_reconnect_attempts=0,
        )
        with pytest.raises(Exception, match="(?i)authorization"):
            await old.connect()
        await old.close()
        other = Transport(stack["wss"], theirs_key, timeout=2, tls=stack["tls"])
        try:
            assert await other.access_token()
        finally:
            await other.close()

    run(stack, scenario)


def test_removing_a_machine_cuts_its_node_off_within_seconds(stack, tmp_path):
    from naas_abi_core.engine.IEngine import IEngine
    from naas_abi_core.services.agent_session.MachinePorts import MachineState
    from naas_abi_core.services.agent_session.tests.machine_support import (
        FACTS,
        as_user,
    )
    from naas_abi_core.services.agent_session.tests.support import build
    from naas_abi_core.services.iam.kernel_catalogs import kernel_catalogs
    from naas_abi_core.services.iam.tests.iam_harness import IAMHarness

    iam = stack["iam"]
    for catalog in kernel_catalogs():
        iam._register_catalog(catalog)
    service = build(tmp_path)
    service.set_services(IEngine.Services(iam=iam))
    alice = IAMHarness(iam).user("alice")
    with as_user(alice):
        code = service.machines.create_enrol_code().code
    with as_service_account("api"):
        enrolment = service.machines.enrol(code, **FACTS)

    async def scenario(engine, served):
        errors: list[str] = []
        events: list[str] = []
        transport = machine_transport(stack, enrolment.key, errors, events)
        try:
            await transport.connect()
            assert await transport.access_token()
            with as_user(alice):
                removed = await asyncio.to_thread(
                    service.machines.remove, enrolment.machine.id
                )
            assert removed.state == MachineState.REMOVED
            removed_at = time.monotonic()
            while "disconnected" not in events:
                assert time.monotonic() - removed_at < CUT_OFF_SECONDS, (
                    "the removed machine kept its connection"
                )
                await asyncio.sleep(0.05)
            await asyncio.sleep(1.0)
            assert "reconnected" not in events
        finally:
            await transport.close()

    run(stack, scenario)


# -- abi-node: key rotation and revocation, with the SDK's node server ------------------


def _ticking_node(
    stack, tmp_path, account_id: str, key: str, *, transport_factory=None, **options
):
    """The SDK's node for ``account_id``, direct mode only (no gateway): what
    rotation and revocation do to a running process does not depend on where
    it runs."""
    from naas_abi_sdk.node.direct import DirectSessions
    from naas_abi_sdk.node.server import NodeServer
    from naas_abi_sdk.node.state import NodeRecord

    token = _node_token(account_id)
    record = NodeRecord(
        api_url="https://api.example.test",
        nats_url=stack["wss"],
        machine_id="mch_test",
        name="ada-laptop",
        account_id=account_id,
        account_name="machine/ada-laptop-a1b2c3",
        subject_prefix=f"abi.node.{token}",
        key_id=key.split("_")[2],
        owner="usr_ada",
    )
    saved: list[str] = []
    server = NodeServer(
        record,
        key,
        transport_factory=transport_factory
        or (
            lambda k, **o: Transport(
                stack["wss"],
                k,
                timeout=2,
                tls=stack["tls"],
                reconnect_time_wait=0.2,
                **o,
            )
        ),
        jailed=None,
        direct=DirectSessions(tmp_path / "sessions"),
        allow_direct=True,
        facts=("linux", "amd64", "test"),
        save_key=saved.append,
        tick_seconds=0.1,
        **options,
    )
    return server, token, saved


TICKER = "i=0; while true; do echo $i; i=$((i+1)); sleep 0.05; done"


async def _open_ticker(engine, token: str, session: str = "ses_1"):
    from naas_abi_proto.node import contract
    from naas_abi_proto.node.v1 import node_pb2 as node_pb
    from naas_abi_sdk.app_frames import FrameReader

    reply = await engine.request(
        contract.subject(token, "open"),
        node_pb.OpenRequest(
            session_id=session,
            owner="usr_ada",
            command="sh",
            args=["-c", TICKER],
            direct=True,
        ).SerializeToString(),
        timeout=5,
    )
    opened = node_pb.OpenResponse.FromString(reply.data)
    assert not opened.error.code, opened.error
    return opened, FrameReader(engine, opened.output_inbox)


async def _ticks(reader, count: int) -> list[int]:
    seen: list[int] = []
    text = b""
    while len(seen) < count:
        message = await asyncio.wait_for(reader.receive(), 5)
        assert not message.closed, message
        text += message.data
        *lines, rest = text.split(b"\n")
        seen.extend(int(line) for line in lines)
        text = rest
    return seen


def test_the_node_rotates_its_key_and_drops_no_process(stack, tmp_path):
    from naas_abi_proto.node import contract

    iam = stack["iam"]
    account_id, key = account(iam, "machine/ada-laptop-a1b2c3")
    old_id = key.split("_")[2]
    # The key has 90 days: "rotate when less than 100 days are left" rotates now.
    server, token, saved = _ticking_node(
        stack, tmp_path, account_id, key, rotate_before=timedelta(days=0)
    )

    async def scenario(engine, served):
        await server.start()
        try:
            _, reader = await _open_ticker(engine, token)
            before = await _ticks(reader, 5)
            old_connection = server.nc
            assert not await server.check_key()  # 90 days left: nothing to do
            assert server.record.key_expires_at
            server.rotate_before = timedelta(days=100)
            assert await server.check_key()
            assert server.rotations == 1
            # The process kept running; its output goes on with no gap.
            after = await _ticks(reader, 20)
            ticks = before + after
            assert ticks == list(range(ticks[0], ticks[0] + len(ticks)))
            assert old_connection.is_closed
            # The node answers on its new connection.
            ping = await engine.request(contract.subject(token, "ping"), b"", timeout=5)
            assert ping.data is not None
            new_key = saved[-1]
            assert new_key != key and server.record.key_id == new_key.split("_")[2]
            assert server.record.retired_key_ids == []  # the old one is revoked
            await reader.stop()
        finally:
            await server.shutdown()
        # The new key works; the old one does not.
        renewed = Transport(stack["wss"], new_key, timeout=2, tls=stack["tls"])
        try:
            assert await renewed.access_token()
        finally:
            await renewed.close()
        old = Transport(
            stack["wss"],
            key,
            timeout=2,
            tls=stack["tls"],
            allow_reconnect=False,
            max_reconnect_attempts=0,
        )
        with pytest.raises(Exception, match="(?i)authorization"):
            await old.connect()
        await old.close()
        with as_service_account("engine"):
            keys = {k.key_id: k for k in iam.list_keys(account_id)}
        assert keys[old_id].revoked_at is not None

    run(stack, scenario)


def test_a_revoked_node_stops_its_processes_and_exits_within_seconds(stack, tmp_path):
    from naas_abi_sdk.node.server import EXIT_REVOKED

    iam, store = stack["iam"], stack["store"]
    account_id, key = account(iam, "machine/ada-laptop-a1b2c3")
    operator = IAMService(store)
    server, token, _ = _ticking_node(stack, tmp_path, account_id, key)

    async def scenario(engine, served):
        running = asyncio.create_task(server.run())
        while server.nc is None or not server.nc.is_connected:
            await asyncio.sleep(0.05)
        _, reader = await _open_ticker(engine, token)
        await _ticks(reader, 3)
        (process,) = [r.process for r in server.processes.values()]
        with as_service_account("engine"):
            await asyncio.to_thread(operator.revoke_key, account_id, key.split("_")[2])
        await engine.publish(
            "abi.iam.v1.changed",
            pb.ChangeEvent(revision=store.revision()).SerializeToString(),
        )
        revoked_at = time.monotonic()
        code = await asyncio.wait_for(running, 20)
        elapsed = time.monotonic() - revoked_at
        assert code == EXIT_REVOKED
        assert elapsed < CUT_OFF_SECONDS + 8, elapsed
        assert process.done and process.exit_code is not None
        await reader.stop()

    run(stack, scenario)


def _in_order(ticks: list[int]) -> bool:
    return ticks == list(range(ticks[0], ticks[0] + len(ticks)))


def test_a_rotation_that_fails_part_of_the_way_keeps_the_old_connection(
    stack, tmp_path, monkeypatch
):
    from naas_abi_proto.node import contract
    from naas_abi_sdk.iam import IamClient

    iam = stack["iam"]
    account_id, key = account(iam, "machine/ada-laptop-a1b2c3")
    old_id = key.split("_")[2]
    server, token, saved = _ticking_node(
        stack, tmp_path, account_id, key, rotate_before=timedelta(days=0)
    )

    def active_keys() -> set[str]:
        with as_service_account("engine"):
            return {k.key_id for k in iam.list_keys(account_id) if not k.revoked_at}

    async def refused(*args, **kwargs):
        raise RuntimeError("subscription refused")

    async def scenario(engine, served):
        await server.start()
        try:
            _, first = await _open_ticker(engine, token, "ses_1")
            _, second = await _open_ticker(engine, token, "ses_2")
            for reader in (first, second):
                assert _in_order(await _ticks(reader, 3))
            while not server.record.key_expires_at:  # the check at the start
                await asyncio.sleep(0.05)
            # The key has 90 days: from now on a check rotates.
            server.rotate_before = timedelta(days=100)
            old_connection = server.nc
            sources = [r.source for r in server.processes.values()]
            # The second source cannot subscribe on the new connection, after
            # the operations and the first source did.
            sources[1].subscribe_on = refused
            with pytest.raises(RuntimeError, match="subscription refused"):
                await server.check_key()
            assert server.nc is old_connection and old_connection.is_connected
            assert server.rotations == 0 and saved == []
            assert all(source.nc is old_connection for source in sources)
            assert server.record.key_id == old_id
            assert active_keys() == {old_id}  # the new key was revoked
            for reader in (first, second):
                assert _in_order(await _ticks(reader, 20))
            ping = await engine.request(contract.subject(token, "ping"), b"", timeout=5)
            assert ping.data is not None

            # Again, and IAM cannot revoke the new key: the node keeps it to
            # revoke at the next check.
            real_revoke = IamClient.revoke_key

            async def unreachable(self, request):
                raise RuntimeError("IAM unreachable")

            monkeypatch.setattr(IamClient, "revoke_key", unreachable)
            with pytest.raises(RuntimeError, match="subscription refused"):
                await server.check_key()
            monkeypatch.setattr(IamClient, "revoke_key", real_revoke)
            (left,) = server.record.retired_key_ids
            assert active_keys() == {old_id, left}

            # The next check revokes it, then rotates; no process lost a tick.
            del sources[1].subscribe_on
            assert await server.check_key()
            assert server.rotations == 1 and server.nc is not old_connection
            assert old_connection.is_closed
            assert all(source.nc is server.nc for source in sources)
            assert server.record.retired_key_ids == []
            assert active_keys() == {server.record.key_id}
            for reader in (first, second):
                assert _in_order(await _ticks(reader, 20))
                await reader.stop()
        finally:
            await server.shutdown()

    run(stack, scenario)


def test_up_with_a_revoked_key_exits_3_within_seconds(stack, tmp_path, monkeypatch):
    """The transport of ``abi-node up`` tries again for ever; the node stops
    at the third refusal, and leaves no WebSocket session open."""
    import io

    import aiohttp
    from naas_abi_sdk.node import commands
    from naas_abi_sdk.node.server import EXIT_REVOKED
    from naas_abi_sdk.node.state import NodePaths

    iam = stack["iam"]
    account_id, key = account(iam, "machine/ada-laptop-a1b2c3")
    with as_service_account("engine"):
        iam.revoke_key(account_id, key.split("_")[2])
    ctx = commands.Context(
        NodePaths(tmp_path / "config", tmp_path / "state"),
        io.StringIO(),
        io.StringIO(),
        io.StringIO(),
    )
    holder: list = []
    server, _, _ = _ticking_node(
        stack,
        tmp_path,
        account_id,
        key,
        transport_factory=lambda k, **o: ctx.transport(
            holder[0].record, k, tls=stack["tls"], reconnect_time_wait=0.2, **o
        ),
    )
    holder.append(server)
    open_sessions: set[int] = set()
    made, closed = aiohttp.ClientSession.__init__, aiohttp.ClientSession.close

    def init(session, *args, **kwargs):
        made(session, *args, **kwargs)
        open_sessions.add(id(session))

    async def close(session):
        open_sessions.discard(id(session))
        return await closed(session)

    monkeypatch.setattr(aiohttp.ClientSession, "__init__", init)
    monkeypatch.setattr(aiohttp.ClientSession, "close", close)

    async def scenario(engine, served):
        started = time.monotonic()
        code = await asyncio.wait_for(commands.serve(server), 30)
        elapsed = time.monotonic() - started
        assert code == EXIT_REVOKED
        assert elapsed < 10, elapsed
        assert server.revoked.is_set() and server.nc is None
        assert not open_sessions

    run(stack, scenario)

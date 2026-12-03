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
from naas_abi_sdk.transport import Transport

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

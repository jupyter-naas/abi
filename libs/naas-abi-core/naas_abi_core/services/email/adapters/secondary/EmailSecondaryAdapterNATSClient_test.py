import asyncio
import shutil
import socket
import subprocess
import time
from contextlib import contextmanager
from email import message_from_bytes
from pathlib import Path
from threading import Event as ThreadingEvent
from threading import Thread
from unittest.mock import AsyncMock

import nats
import pytest
from naas_abi_core import logger
from naas_abi_core.engine.nats_auth import StaticTokenSource
from naas_abi_core.engine.nats_test_tokens import OTHER_TOKENS, TEST_TOKENS
from naas_abi_core.proto.common.v1 import common_pb2
from naas_abi_core.services.email.adapters.primary.email__primary_adapter__NATS import (
    EmailPrimaryAdapterNATS,
)
from naas_abi_core.services.email.adapters.secondary.EmailSecondaryAdapterNATSClient import (
    EmailSecondaryAdapterNATSClient,
    _raise_for_error,
    _to_list,
)
from naas_abi_core.services.email.adapters.secondary.FilesystemAdapter import (
    FilesystemAdapter,
)
from naas_abi_core.services.email.tests.email__secondary_adapter__generic_test import (
    GenericEmailSecondaryAdapterTest,
)

JWT_SECRET = TEST_TOKENS.verifier


# ---------------------------------------------------------------------------
# Construction is lazy -- no network I/O until a method is actually called.
# ---------------------------------------------------------------------------


def test_init_is_lazy(monkeypatch):
    connect = AsyncMock()
    monkeypatch.setattr(nats, "connect", connect)
    EmailSecondaryAdapterNATSClient("nats://127.0.0.1:4222", TEST_TOKENS.source("api"))
    connect.assert_not_called()


def test_close_without_connecting_is_a_noop():
    client = EmailSecondaryAdapterNATSClient(
        "nats://127.0.0.1:4222", TEST_TOKENS.source("api")
    )
    client.close()  # must not raise, must not connect


def test_context_manager_calls_close():
    closed = []
    client = EmailSecondaryAdapterNATSClient(
        "nats://127.0.0.1:4222", TEST_TOKENS.source("api")
    )
    client.close = lambda: closed.append(True)  # type: ignore[method-assign]

    with client:
        pass

    assert closed == [True]


# ---------------------------------------------------------------------------
# _to_list: normalizes the port's list[str] | str | None recipient shape
# into the plain list the wire's `repeated string` field carries.
# ---------------------------------------------------------------------------


def test_to_list_normalizes_none_to_empty_list():
    assert _to_list(None) == []


def test_to_list_normalizes_bare_string_to_one_element_list():
    assert _to_list("a@example.com") == ["a@example.com"]


def test_to_list_passes_through_a_list_unchanged():
    assert _to_list(["a@example.com", "b@example.com"]) == [
        "a@example.com",
        "b@example.com",
    ]


# ---------------------------------------------------------------------------
# Error mapping: EMAIL_DELIVERY_FAILED maps to EmailDeliveryError; every
# other error code the server can report -- including its own INTERNAL
# catch-all and UNAUTHENTICATED -- falls through to the generic RuntimeError.
# ---------------------------------------------------------------------------


def test_raise_for_error_maps_internal_to_runtime_error():
    with pytest.raises(RuntimeError, match="INTERNAL"):
        _raise_for_error(common_pb2.CallError(code="INTERNAL", message="boom"))


def test_raise_for_error_maps_invalid_recipient_only():
    from naas_abi_core.services.email.EmailPorts import InvalidRecipient

    with pytest.raises(InvalidRecipient):
        _raise_for_error(
            common_pb2.CallError(code="INVALID_RECIPIENT", message="not an address")
        )
    # The primary's "invalid protobuf request" is no recipient error.
    with pytest.raises(RuntimeError, match="INVALID_ARGUMENT"):
        _raise_for_error(
            common_pb2.CallError(
                code="INVALID_ARGUMENT", message="invalid protobuf request"
            )
        )


def test_raise_for_error_maps_email_delivery_failed_to_its_error():
    from naas_abi_core.services.email.EmailPorts import EmailDeliveryError

    with pytest.raises(EmailDeliveryError, match="ErrorInvalidUser"):
        _raise_for_error(
            common_pb2.CallError(
                code="EMAIL_DELIVERY_FAILED", message="(404): ErrorInvalidUser"
            )
        )


def test_raise_for_error_maps_unauthenticated_to_runtime_error():
    with pytest.raises(RuntimeError, match="UNAUTHENTICATED"):
        _raise_for_error(
            common_pb2.CallError(code="UNAUTHENTICATED", message="no token")
        )


# ---------------------------------------------------------------------------
# Token issuance: issued once, reused, reissued only close to expiry.
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Real round trip: a live NATS container, a real EmailPrimaryAdapterNATS
# wrapping a real FilesystemAdapter, and the client talking to it over the
# wire. Skips cleanly when Docker/testcontainers is unavailable.
# ---------------------------------------------------------------------------


class _PrimaryAdapterServer:
    """Runs EmailPrimaryAdapterNATS on its own background event loop for as
    long as a test needs it -- the server-side mirror of the client's own
    background loop, since nats-py has no synchronous API on either side."""

    def __init__(self, nats_url: str, verifier, wrapped_adapter) -> None:
        self._nats_url = nats_url
        self._verifier = verifier
        self._wrapped_adapter = wrapped_adapter
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: Thread | None = None
        self._nc: nats.NATS | None = None
        self._primary: EmailPrimaryAdapterNATS | None = None

    def start(self) -> None:
        ready = ThreadingEvent()
        errors: list[BaseException] = []

        def _run() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            self._loop = loop
            try:
                loop.run_until_complete(self._start_async())
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)
            finally:
                ready.set()
            if not errors:
                loop.run_forever()
            loop.close()

        thread = Thread(target=_run, daemon=True, name="email-nats-primary-test-loop")
        thread.start()
        ready.wait(timeout=15)
        self._thread = thread
        if errors:
            raise errors[0]

    async def _start_async(self) -> None:
        self._nc = await nats.connect(self._nats_url)
        self._primary = EmailPrimaryAdapterNATS(self._wrapped_adapter, self._verifier)
        await self._primary.start(self._nc)

    def stop(self) -> None:
        loop = self._loop
        if loop is None:
            return
        try:
            future = asyncio.run_coroutine_threadsafe(self._stop_async(), loop)
            future.result(timeout=5.0)
        except Exception as exc:  # noqa: BLE001
            # Best-effort teardown of a test-only harness -- the loop gets
            # stopped and the thread joined regardless, right below.
            logger.debug(f"test harness: error stopping NATS test server: {exc}")
        loop.call_soon_threadsafe(loop.stop)
        if self._thread is not None:
            self._thread.join(timeout=5.0)

    async def _stop_async(self) -> None:
        if self._primary is not None:
            await self._primary.stop()
        if self._nc is not None:
            await self._nc.close()


@contextmanager
def _native_nats_server(binary: str, workdir):
    """A throwaway local ``nats-server`` on a free port (no Docker needed)."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with (workdir / "nats.log").open("w") as log:
        process = subprocess.Popen(
            [binary, "-a", "127.0.0.1", "-p", str(port)],
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    pytest.fail("nats-server exited before accepting connections")
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                        break
                except OSError:
                    time.sleep(0.01)
            else:
                pytest.fail("nats-server did not become ready")
            yield f"nats://127.0.0.1:{port}"
        finally:
            process.terminate()
            process.wait(timeout=5)


@pytest.fixture(scope="session")
def nats_url(tmp_path_factory):
    # A local nats-server binary first (fast, no Docker), else a container.
    binary = shutil.which("nats-server")
    if binary is not None:
        with _native_nats_server(binary, tmp_path_factory.mktemp("nats")) as url:
            yield url
        return
    try:
        # Imported here, not at module level: testcontainers is a dev-only
        # dependency, absent from environments that don't run
        # `uv sync --all-extras` for this package -- see the identical
        # pattern in NATSJetStreamAdapter_test.py / ObjectStorageSecondaryAdapterNATSClient_test.py.
        from testcontainers.core.container import DockerContainer

        with DockerContainer("nats:2.14.7-alpine").with_exposed_ports(
            4222
        ) as container:
            host = container.get_container_host_ip()
            port = container.get_exposed_port(4222)
            url = f"nats://{host}:{port}"

            deadline = time.time() + 30
            last_exc: Exception | None = None

            async def _probe() -> None:
                nc = await nats.connect(url, connect_timeout=2)
                await nc.close()

            while time.time() < deadline:
                try:
                    asyncio.run(_probe())
                    break
                except Exception as exc:  # noqa: BLE001
                    last_exc = exc
                    time.sleep(0.5)
            else:
                pytest.fail(f"NATS container did not become ready in time: {last_exc}")

            yield url
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Docker/Testcontainers unavailable: {exc}")


@pytest.mark.integration
class TestEmailSecondaryAdapterNATSClient(GenericEmailSecondaryAdapterTest):
    """Round-trips the shared adapter contract through a real primary
    adapter (wrapping a real filesystem adapter) and the real client, over a
    live NATS server."""

    @pytest.fixture
    def adapter_class(self):
        return EmailSecondaryAdapterNATSClient

    @pytest.fixture
    def adapter(self, nats_url, tmp_path):
        wrapped = FilesystemAdapter(directory=str(tmp_path))
        server = _PrimaryAdapterServer(nats_url, JWT_SECRET, wrapped)
        server.start()

        client = EmailSecondaryAdapterNATSClient(
            nats_url=nats_url,
            credentials=TEST_TOKENS.source("api"),
            timeout_seconds=10.0,
        )
        yield client
        client.close()
        server.stop()

    def test_send_round_trips_through_real_nats(
        self, adapter: EmailSecondaryAdapterNATSClient, tmp_path: Path
    ) -> None:
        adapter.send(
            to_email="alice@example.com",
            subject="Hello",
            text_body="Hello world",
            html_body="<p>hi</p>",
            from_email="noreply@example.com",
            from_name="NEXUS",
            reply_to="support@example.com",
        )

        files = list(tmp_path.glob("*.eml"))
        assert len(files) == 1
        msg = message_from_bytes(files[0].read_bytes())
        assert msg["To"] == "alice@example.com"
        assert msg["Subject"] == "Hello"
        assert msg["From"] == "NEXUS <noreply@example.com>"
        assert msg["Reply-To"] == "support@example.com"

    def test_kept_mail_round_trips_through_real_nats(
        self, adapter: EmailSecondaryAdapterNATSClient
    ) -> None:
        from naas_abi_core.services.email.EmailPorts import SentEmailNotFound

        first = adapter.send(
            to_email="alice@example.com",
            subject="one",
            text_body="1",
            from_email="n@example.com",
        )
        assert first is not None
        second = adapter.send(
            to_email="bob@example.com",
            subject="two",
            text_body="2",
            from_email="n@example.com",
        )

        listed = adapter.list_sent(limit=10)
        older = adapter.list_sent(limit=10, before=second)
        got = adapter.get_sent(first)
        adapter.delete_sent(first)

        assert [m.message_id for m in listed] == [second, first]
        assert [m.snippet for m in listed] == ["2", "1"]
        assert [m.subject for m in older] == ["one"]
        assert message_from_bytes(got.raw)["To"] == "alice@example.com"
        with pytest.raises(SentEmailNotFound):
            adapter.get_sent(first)


@pytest.mark.integration
def test_adapters_keeping_no_mail_say_so_over_nats(nats_url):
    from naas_abi_core.services.email.EmailPorts import IEmailAdapter, SentEmailsNotKept

    class _HandsOff(IEmailAdapter):
        def send(self, **kwargs):
            return None

    server = _PrimaryAdapterServer(nats_url, JWT_SECRET, _HandsOff())
    server.start()
    client = EmailSecondaryAdapterNATSClient(
        nats_url, TEST_TOKENS.source("api"), timeout_seconds=10.0
    )
    try:
        with pytest.raises(SentEmailsNotKept):
            client.list_sent()
        assert (
            client.send(
                to_email="a@example.com",
                subject="s",
                text_body="t",
                from_email="f@x.io",
            )
            is None
        )
    finally:
        client.close()
        server.stop()


@pytest.mark.integration
def test_wrong_secret_surfaces_as_runtime_error(nats_url, tmp_path):
    wrapped = FilesystemAdapter(directory=str(tmp_path))
    server = _PrimaryAdapterServer(nats_url, JWT_SECRET, wrapped)
    server.start()
    client = EmailSecondaryAdapterNATSClient(
        nats_url=nats_url,
        credentials=OTHER_TOKENS.source("api"),
        timeout_seconds=5.0,
    )
    try:
        with pytest.raises(RuntimeError, match="UNAUTHENTICATED"):
            client.send(
                to_email="alice@example.com",
                subject="Hello",
                text_body="Hello world",
                from_email="noreply@example.com",
            )
    finally:
        client.close()
        server.stop()


def test_the_client_presents_its_credentials_token():
    client = EmailSecondaryAdapterNATSClient(
        "nats://127.0.0.1:4222", StaticTokenSource("token-1", "api")
    )
    assert client._current_token() == "token-1"

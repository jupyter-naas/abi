import asyncio
from threading import Event as ThreadingEvent
from threading import Thread
from unittest.mock import AsyncMock

import nats
import pytest
from naas_abi_core import logger
from naas_abi_core.engine.nats_auth import StaticTokenSource
from naas_abi_core.engine.nats_test_server import (
    native_nats_server,
    nats_server_binary,
)
from naas_abi_core.engine.nats_test_tokens import OTHER_TOKENS, TEST_TOKENS
from naas_abi_core.proto.common.v1 import common_pb2
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.secret.adaptors.primary.secret__primary_adapter__NATS import (
    SecretPrimaryAdapterNATS,
)
from naas_abi_core.services.secret.adaptors.secondary.SecretSecondaryAdapterNATSClient import (
    SecretSecondaryAdapterNATSClient,
    _raise_for_error,
)
from naas_abi_core.services.secret.SecretPorts import (
    ISecretAdapter,
    SecretAuthenticationError,
)
from naas_abi_core.services.secret.tests.secret__secondary_adapter__generic_test import (
    SecretAdapterContract,
)

JWT_SECRET = TEST_TOKENS.verifier


class _InMemorySecretAdapter(ISecretAdapter):
    def __init__(self) -> None:
        self.secrets: dict[str, str | None] = {}

    def get(self, key: str, default=None):
        return self.secrets.get(key, default)

    def set(self, key: str, value: str) -> None:
        self.secrets[key] = value

    def remove(self, key: str) -> None:
        self.secrets.pop(key, None)

    def list(self) -> dict[str, str | None]:
        return dict(self.secrets)


# ---------------------------------------------------------------------------
# Construction is lazy -- no network I/O until a method is actually called.
# ---------------------------------------------------------------------------


def test_init_is_lazy(monkeypatch):
    connect = AsyncMock()
    monkeypatch.setattr(nats, "connect", connect)
    SecretSecondaryAdapterNATSClient("nats://127.0.0.1:4222", TEST_TOKENS.source("api"))
    connect.assert_not_called()


def test_close_without_connecting_is_a_noop():
    client = SecretSecondaryAdapterNATSClient(
        "nats://127.0.0.1:4222", TEST_TOKENS.source("api")
    )
    client.close()  # must not raise, must not connect


def test_context_manager_calls_close():
    closed = []
    client = SecretSecondaryAdapterNATSClient(
        "nats://127.0.0.1:4222", TEST_TOKENS.source("api")
    )
    client.close = lambda: closed.append(True)  # type: ignore[method-assign]

    with client:
        pass

    assert closed == [True]


# ---------------------------------------------------------------------------
# Error-code -> exception mapping. Must stay exactly symmetric with how
# SecretPrimaryAdapterNATS encodes CallError.code.
# ---------------------------------------------------------------------------


def test_raise_for_error_maps_secret_auth_failed():
    error = common_pb2.CallError(code="SECRET_AUTH_FAILED", message="nope")
    with pytest.raises(SecretAuthenticationError):
        _raise_for_error(error)


def test_raise_for_error_maps_unknown_code_to_runtime_error():
    error = common_pb2.CallError(code="SOMETHING_ELSE", message="huh")
    with pytest.raises(RuntimeError, match="SOMETHING_ELSE"):
        _raise_for_error(error)


def test_raise_for_error_maps_unauthenticated_to_runtime_error():
    error = common_pb2.CallError(code="UNAUTHENTICATED", message="no token")
    with pytest.raises(RuntimeError, match="UNAUTHENTICATED"):
        _raise_for_error(error)


# ---------------------------------------------------------------------------
# Token issuance / reissue.
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Real live round trip against a real NATS server (a local nats-server).
# ---------------------------------------------------------------------------


class _PrimaryAdapterServer:
    """Runs a real SecretPrimaryAdapterNATS on its own background loop,
    mirroring the identical test harness in every sibling
    *SecondaryAdapterNATSClient_test.py."""

    def __init__(self, nats_url: str, verifier, wrapped_adapter) -> None:
        self._nats_url = nats_url
        self._verifier = verifier
        self._wrapped_adapter = wrapped_adapter
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: Thread | None = None
        self._nc: nats.NATS | None = None
        self._primary: SecretPrimaryAdapterNATS | None = None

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

        thread = Thread(target=_run, daemon=True, name="secret-nats-primary-test-loop")
        thread.start()
        ready.wait(timeout=15)
        self._thread = thread
        if errors:
            raise errors[0]

    async def _start_async(self) -> None:
        self._nc = await nats.connect(self._nats_url)
        self._primary = SecretPrimaryAdapterNATS(self._wrapped_adapter, self._verifier)
        await self._primary.start(self._nc)

    def stop(self) -> None:
        loop = self._loop
        if loop is None:
            return
        try:
            future = asyncio.run_coroutine_threadsafe(self._stop_async(), loop)
            future.result(timeout=5.0)
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"test harness: error stopping NATS test server: {exc}")
        loop.call_soon_threadsafe(loop.stop)
        if self._thread is not None:
            self._thread.join(timeout=5.0)

    async def _stop_async(self) -> None:
        if self._primary is not None:
            await self._primary.stop()
        if self._nc is not None:
            await self._nc.close()


@pytest.fixture(scope="session")
def nats_url(tmp_path_factory):
    if nats_server_binary() is None:
        pytest.skip("nats-server is not installed")
    with native_nats_server(tmp_path_factory.mktemp("nats")) as url:
        yield url


@pytest.mark.integration
class TestSecretSecondaryAdapterNATSClient(SecretAdapterContract):
    """As ``engine``: the only account that reaches the platform's keys."""

    @pytest.fixture
    def again(self, nats_url):
        server = _PrimaryAdapterServer(nats_url, JWT_SECRET, _InMemorySecretAdapter())
        server.start()
        clients = []

        def client():
            clients.append(
                SecretSecondaryAdapterNATSClient(
                    nats_url=nats_url,
                    credentials=TEST_TOKENS.source("engine"),
                    timeout_seconds=10.0,
                )
            )
            return clients[-1]

        yield client
        for each in clients:
            each.close()
        server.stop()

    @pytest.fixture
    def adapter(self, again):
        return again()


@pytest.mark.integration
def test_another_account_does_not_reach_a_platform_key(nats_url):
    wrapped = _InMemorySecretAdapter()
    wrapped.set("API_KEY", "value")
    server = _PrimaryAdapterServer(nats_url, JWT_SECRET, wrapped)
    server.start()
    client = SecretSecondaryAdapterNATSClient(
        nats_url=nats_url, credentials=TEST_TOKENS.source("api"), timeout_seconds=10.0
    )
    try:
        for call in (
            lambda: client.get("API_KEY"),
            lambda: client.set("API_KEY", "other"),
            lambda: client.remove("API_KEY"),
        ):
            with pytest.raises(PermissionDeniedError):
                call()
        assert client.list() == {}
        assert wrapped.secrets == {"API_KEY": "value"}
    finally:
        client.close()
        server.stop()


@pytest.mark.integration
def test_wrong_secret_surfaces_as_runtime_error(nats_url):
    wrapped = _InMemorySecretAdapter()
    server = _PrimaryAdapterServer(nats_url, JWT_SECRET, wrapped)
    server.start()
    client = SecretSecondaryAdapterNATSClient(
        nats_url=nats_url,
        credentials=OTHER_TOKENS.source("api"),
        timeout_seconds=5.0,
    )
    try:
        with pytest.raises(RuntimeError, match="UNAUTHENTICATED"):
            client.get("K")
    finally:
        client.close()
        server.stop()


def test_the_client_presents_its_credentials_token():
    client = SecretSecondaryAdapterNATSClient(
        "nats://127.0.0.1:4222", StaticTokenSource("token-1", "api")
    )
    assert client._current_token() == "token-1"

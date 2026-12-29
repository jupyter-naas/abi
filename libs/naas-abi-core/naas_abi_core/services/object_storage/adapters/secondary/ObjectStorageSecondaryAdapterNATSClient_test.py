import asyncio
import io
import time
from threading import Event as ThreadingEvent
from threading import Thread
from unittest.mock import AsyncMock

import nats
import pytest
from naas_abi_core import logger
from naas_abi_core.engine.nats_auth import StaticTokenSource
from naas_abi_core.engine.nats_test_tokens import OTHER_TOKENS, TEST_TOKENS
from naas_abi_core.proto.common.v1 import common_pb2
from naas_abi_core.services.object_storage.adapters.primary.object_storage__primary_adapter__NATS import (
    ObjectStoragePrimaryAdapterNATS,
)
from naas_abi_core.services.object_storage.adapters.secondary.ObjectStorageSecondaryAdapterFS import (
    ObjectStorageSecondaryAdapterFS,
)
from naas_abi_core.services.object_storage.adapters.secondary.ObjectStorageSecondaryAdapterNATSClient import (
    ObjectStorageSecondaryAdapterNATSClient,
    _raise_for_error,
)
from naas_abi_core.services.object_storage.ObjectStoragePort import Exceptions
from naas_abi_core.services.object_storage.tests.object_storage__secondary_adapter__generic_test import (
    ObjectStorageSecondaryAdapterContract,
)

JWT_SECRET = TEST_TOKENS.verifier


# ---------------------------------------------------------------------------
# Construction is lazy -- no network I/O until a method is actually called.
# ---------------------------------------------------------------------------


def test_init_is_lazy(monkeypatch):
    connect = AsyncMock()
    monkeypatch.setattr(nats, "connect", connect)
    ObjectStorageSecondaryAdapterNATSClient(
        "nats://127.0.0.1:4222", TEST_TOKENS.source("api")
    )
    connect.assert_not_called()


def test_close_without_connecting_is_a_noop():
    client = ObjectStorageSecondaryAdapterNATSClient(
        "nats://127.0.0.1:4222", TEST_TOKENS.source("api")
    )
    client.close()  # must not raise, must not connect


def test_context_manager_calls_close():
    closed = []
    client = ObjectStorageSecondaryAdapterNATSClient(
        "nats://127.0.0.1:4222", TEST_TOKENS.source("api")
    )
    client.close = lambda: closed.append(True)  # type: ignore[method-assign]

    with client:
        pass

    assert closed == [True]


def test_summaries_from_a_server_without_sizes_are_not_implemented(monkeypatch):
    """A serving engine older than ``with_sizes`` answers the keys alone: the
    caller is told it cannot list sizes, not handed an empty listing."""
    from naas_abi_core.proto.object_storage.v1 import object_storage_pb2

    client = ObjectStorageSecondaryAdapterNATSClient(
        "nats://127.0.0.1:4222", TEST_TOKENS.source("api")
    )
    sent = []

    def old_server(subject, request, response_type):
        sent.append(request)
        return response_type(keys=object_storage_pb2.Keys(keys=["p/a"]))

    monkeypatch.setattr(client, "_call", old_server)
    monkeypatch.setattr(client, "_context", lambda: None)

    with pytest.raises(NotImplementedError):
        client.list_objects_recursive_summaries("p", max_objects=3, max_bytes=10)
    assert sent[0].with_sizes is True
    assert (sent[0].max_objects, sent[0].max_bytes) == (3, 10)


# ---------------------------------------------------------------------------
# Streaming cleanup remains deterministic when consumers stop early.
# ---------------------------------------------------------------------------


def test_get_object_stream_closes_after_partial_read(monkeypatch):
    from naas_abi_proto.transfer.v1 import transfer_pb2 as pb

    client = ObjectStorageSecondaryAdapterNATSClient(
        "nats://unused", TEST_TOKENS.source("api")
    )
    monkeypatch.setattr(
        client,
        "_open_transfer",
        lambda *args: pb.OpenResponse(id="one", chunk_bytes=4096),
    )
    calls = []

    def call(operation, request, response_type, transfer=None):
        calls.append(operation)
        if operation == "read":
            return pb.ReadResponse(data=b"hello", frame_end=True)
        return response_type()

    monkeypatch.setattr(client, "_transfer_call", call)
    with client.get_object_stream("prefix", "key") as stream:
        assert stream.read(1) == b"h"
    assert calls == ["start", "read", "close"]


def test_a_stream_of_a_service_s_own_storage_is_read_as_who_opened_it(monkeypatch):
    """The transfer host refuses a read by another caller than the opener:
    ``own_storage`` opens as the engine, and its caller reads the bytes."""
    from naas_abi_core.engine.call_context import (
        CallContext,
        current_call_context,
        service_account,
        use_call_context,
        user,
    )
    from naas_abi_core.services.iam.enforcement import own_storage
    from naas_abi_proto.transfer.v1 import transfer_pb2 as pb

    client = ObjectStorageSecondaryAdapterNATSClient(
        "nats://unused", TEST_TOKENS.source("api")
    )
    callers = []
    parts = [b"hello", b" world", b""]

    def call(operation, request, response_type, transfer=None):
        context = current_call_context()
        callers.append((operation, context.principal.id, context.on_behalf_of))
        if operation == "open":
            return pb.OpenResponse(id="one", chunk_bytes=4096)
        if operation == "read":
            data = parts[request.sequence]
            return pb.ReadResponse(
                sequence=request.sequence, data=data, frame_end=True, done=not data
            )
        return response_type()

    async def connected():
        return AsyncMock(max_payload=1024 * 1024)

    monkeypatch.setattr(client, "_ensure_connection_async", connected)
    monkeypatch.setattr(client, "_transfer_call", call)
    person = CallContext(principal=service_account("api"), on_behalf_of=user("u-1"))
    with (
        use_call_context(person),
        own_storage(client).get_object_stream("prefix", "key") as stream,
    ):
        assert stream.read() == b"hello world"
        assert current_call_context() == person
    client.close()

    assert [operation for operation, *_ in callers] == [
        "open",
        "start",
        "read",
        "read",
        "read",
        "close",
    ]
    engine = service_account("engine").id
    assert {(who, whom) for _, who, whom in callers} == {(engine, None)}


def test_incomplete_upload_closes_without_start(monkeypatch):
    from naas_abi_proto.transfer.v1 import transfer_pb2 as pb

    client = ObjectStorageSecondaryAdapterNATSClient(
        "nats://unused", TEST_TOKENS.source("api")
    )
    monkeypatch.setattr(
        client,
        "_open_transfer",
        lambda *args: pb.OpenResponse(id="one", chunk_bytes=4096),
    )
    calls = []
    monkeypatch.setattr(client, "_transfer_call", lambda op, *args: calls.append(op))

    class Broken(io.BytesIO):
        def read(self, size=-1):
            raise OSError("source failed")

    with pytest.raises(OSError, match="source failed"):
        client.put_object_stream("prefix", "key", Broken())
    assert calls == ["close"]


# ---------------------------------------------------------------------------
# Error-code -> exception mapping. Must stay exactly symmetric with how
# ObjectStoragePrimaryAdapterNATS encodes CallError.code.
# ---------------------------------------------------------------------------


def test_raise_for_error_maps_object_not_found():
    with pytest.raises(Exceptions.ObjectNotFound):
        _raise_for_error(common_pb2.CallError(code="OBJECT_NOT_FOUND", message="x"))


def test_raise_for_error_maps_object_already_exists():
    with pytest.raises(Exceptions.ObjectAlreadyExists):
        _raise_for_error(
            common_pb2.CallError(code="OBJECT_ALREADY_EXISTS", message="x")
        )


def test_raise_for_error_maps_not_a_directory():
    with pytest.raises(NotADirectoryError, match="drive/a.pdf"):
        _raise_for_error(
            common_pb2.CallError(code="NOT_A_DIRECTORY", message="drive/a.pdf")
        )


def test_raise_for_error_maps_unknown_code_to_runtime_error():
    with pytest.raises(RuntimeError, match="INTERNAL"):
        _raise_for_error(common_pb2.CallError(code="INTERNAL", message="boom"))


def test_raise_for_error_maps_unauthenticated_to_runtime_error():
    with pytest.raises(RuntimeError, match="UNAUTHENTICATED"):
        _raise_for_error(
            common_pb2.CallError(code="UNAUTHENTICATED", message="no token")
        )


# ---------------------------------------------------------------------------
# Token issuance: issued once, reused, reissued only close to expiry.
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Real round trip: a live NATS container, a real ObjectStoragePrimaryAdapterNATS
# wrapping a real ObjectStorageSecondaryAdapterFS, and the client talking to
# it over the wire. Skips cleanly when Docker/testcontainers is unavailable.
# ---------------------------------------------------------------------------


class _PrimaryAdapterServer:
    """Runs ObjectStoragePrimaryAdapterNATS on its own background event loop
    for as long as a test needs it -- the server-side mirror of the client's
    own background loop, since nats-py has no synchronous API on either
    side."""

    def __init__(self, nats_url: str, verifier, wrapped_adapter) -> None:
        self._nats_url = nats_url
        self._verifier = verifier
        self._wrapped_adapter = wrapped_adapter
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: Thread | None = None
        self._nc: nats.NATS | None = None
        self._primary: ObjectStoragePrimaryAdapterNATS | None = None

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

        thread = Thread(
            target=_run, daemon=True, name="object-storage-nats-primary-test-loop"
        )
        thread.start()
        ready.wait(timeout=15)
        self._thread = thread
        if errors:
            raise errors[0]

    async def _start_async(self) -> None:
        self._nc = await nats.connect(self._nats_url)
        self._primary = ObjectStoragePrimaryAdapterNATS(
            self._wrapped_adapter, self._verifier
        )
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


@pytest.fixture(scope="session")
def nats_url():
    try:
        # Imported here, not at module level: testcontainers is a dev-only
        # dependency, absent from environments that don't run
        # `uv sync --all-extras` for this package -- see the identical
        # pattern in NATSJetStreamAdapter_test.py / ApacheJenaTDB2_integration_test.py.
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
class TestObjectStorageSecondaryAdapterNATSClient(
    ObjectStorageSecondaryAdapterContract
):
    """Round-trips the shared adapter contract through a real primary adapter
    (wrapping a real filesystem adapter) and the real client, over a live
    NATS server."""

    @pytest.fixture
    def adapter(self, nats_url, tmp_path):
        wrapped = ObjectStorageSecondaryAdapterFS(str(tmp_path))
        server = _PrimaryAdapterServer(nats_url, JWT_SECRET, wrapped)
        server.start()

        client = ObjectStorageSecondaryAdapterNATSClient(
            nats_url=nats_url,
            credentials=TEST_TOKENS.source("api"),
            timeout_seconds=10.0,
        )
        yield client
        client.close()
        server.stop()


@pytest.mark.integration
def test_wrong_secret_surfaces_as_runtime_error(nats_url, tmp_path):
    wrapped = ObjectStorageSecondaryAdapterFS(str(tmp_path))
    server = _PrimaryAdapterServer(nats_url, JWT_SECRET, wrapped)
    server.start()
    client = ObjectStorageSecondaryAdapterNATSClient(
        nats_url=nats_url,
        credentials=OTHER_TOKENS.source("api"),
        timeout_seconds=5.0,
    )
    try:
        with pytest.raises(RuntimeError, match="UNAUTHENTICATED"):
            client.put_object("prefix", "key", b"content")
    finally:
        client.close()
        server.stop()


def test_the_client_presents_its_credentials_token():
    client = ObjectStorageSecondaryAdapterNATSClient(
        "nats://127.0.0.1:4222", StaticTokenSource("token-1", "api")
    )
    assert client._current_token() == "token-1"

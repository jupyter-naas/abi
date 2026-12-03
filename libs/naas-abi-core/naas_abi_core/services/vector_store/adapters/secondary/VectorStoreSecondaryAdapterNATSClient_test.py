"""Tests for VectorStoreSecondaryAdapterNATSClient.

Structured like ObjectStorageSecondaryAdapterNATSClient_test.py: fast unit
tests need no network I/O at all, and a slower ``@pytest.mark.integration``
suite round-trips through a real NATS server (skipped cleanly when
Docker/testcontainers is unavailable -- confirmed unavailable in this
environment, so that suite self-skips here, which is expected).

Test coverage note (see the task's item 7): there is no
``tests/vector_store__secondary_adapter__generic_test.py`` -- the
adapter-agnostic contract lives in ``IVectorStorePort_test.py``'s
``GenericVectorStoreAdapterTest`` instead, the same base class
``QdrantAdapter_test.py``/``QdrantInMemoryAdapter_test.py`` already
subclass. Its ``adapter`` fixture shape (one function-scoped fixture
returning a ready-to-use ``IVectorStorePort``) plugs a NATS-backed pair in
cleanly, so this file parametrizes the client into it directly
(``TestVectorStoreSecondaryAdapterNATSClient`` below) rather than
duplicating a bespoke integration class -- preferred per the task's
instructions, and it buys genuine round-trip coverage (real similarity
search, real float precision) for free by wrapping a real
``QdrantInMemoryAdapter(storage_path=":memory:")`` server-side, the same way
the object_storage contract test wraps a real
``ObjectStorageSecondaryAdapterFS``.
"""

import asyncio
import shutil
import socket
import subprocess
import time
from threading import Event as ThreadingEvent
from threading import Thread
from unittest.mock import AsyncMock, patch

import nats
import numpy as np
import pytest
from naas_abi_core import logger
from naas_abi_core.engine.nats_auth import StaticTokenSource
from naas_abi_core.engine.nats_test_tokens import OTHER_TOKENS, TEST_TOKENS
from naas_abi_core.proto.common.v1 import common_pb2
from naas_abi_core.proto.vector_store.v1 import vector_store_pb2
from naas_abi_core.services.vector_store.adapters.primary.vector_store__primary_adapter__NATS import (
    VectorStorePrimaryAdapterNATS,
)
from naas_abi_core.services.vector_store.adapters.QdrantInMemoryAdapter import (
    QdrantInMemoryAdapter,
)
from naas_abi_core.services.vector_store.adapters.QdrantInMemoryAdapter_test import (
    legacy_store_for,
)
from naas_abi_core.services.vector_store.adapters.secondary.VectorStoreSecondaryAdapterNATSClient import (
    VectorStoreSecondaryAdapterNATSClient,
    _raise_for_error,
)
from naas_abi_core.services.vector_store.IVectorStorePort import (
    EmbeddingModelLockedError,
    VectorDocument,
)
from naas_abi_core.services.vector_store.IVectorStorePort_test import (
    GenericVectorStoreAdapterTest,
)
from naas_abi_proto.vector_store.values import decode_object, encode_object
from nats.errors import NoRespondersError

JWT_SECRET = TEST_TOKENS.verifier


# ---------------------------------------------------------------------------
# Construction is lazy -- no network I/O until a method is actually called.
# ---------------------------------------------------------------------------


def test_init_is_lazy(monkeypatch):
    connect = AsyncMock()
    monkeypatch.setattr(nats, "connect", connect)
    VectorStoreSecondaryAdapterNATSClient(
        "nats://127.0.0.1:4222", TEST_TOKENS.source("api")
    )
    connect.assert_not_called()


def test_close_without_connecting_is_a_noop():
    client = VectorStoreSecondaryAdapterNATSClient(
        "nats://127.0.0.1:4222", TEST_TOKENS.source("api")
    )
    client.close()  # must not raise, must not connect


def test_context_manager_calls_close():
    closed = []
    client = VectorStoreSecondaryAdapterNATSClient(
        "nats://127.0.0.1:4222", TEST_TOKENS.source("api")
    )
    client.close = lambda: closed.append(True)  # type: ignore[method-assign]

    with client:
        pass

    assert closed == [True]


# ---------------------------------------------------------------------------
# close() is a deliberate exception to the "one port method, one RPC" rule --
# see VectorStoreSecondaryAdapterNATSClient.close's docstring: the adapter
# behind the primary server is shared across every caller, so this client
# must never ask the server to tear it down on its behalf.
# ---------------------------------------------------------------------------


def test_close_does_not_invoke_the_remote_rpc():
    client = VectorStoreSecondaryAdapterNATSClient(
        "nats://127.0.0.1:4222", TEST_TOKENS.source("api")
    )

    def _fail_if_called(*args, **kwargs):
        raise AssertionError("close() must not call the wire")

    client._call = _fail_if_called  # type: ignore[method-assign]

    client.close()  # must not raise -- proves _call was never invoked


# ---------------------------------------------------------------------------
# create_collection's **kwargs is out of scope for the v1 wire contract --
# rejected explicitly rather than silently dropped.
# ---------------------------------------------------------------------------


def test_create_collection_rejects_kwargs_with_not_implemented():
    client = VectorStoreSecondaryAdapterNATSClient(
        "nats://127.0.0.1:4222", TEST_TOKENS.source("api")
    )
    with pytest.raises(NotImplementedError):
        client.create_collection("docs", 4, on_disk_payload=True)


# ---------------------------------------------------------------------------
# Error-code -> exception mapping. IVectorStorePort declares no typed
# exceptions (see VectorStorePrimaryAdapterNATS's module docstring), so
# every server-reported failure surfaces as a plain RuntimeError.
# ---------------------------------------------------------------------------


def test_raise_for_error_maps_internal_to_runtime_error():
    with pytest.raises(RuntimeError, match="INTERNAL"):
        _raise_for_error(common_pb2.CallError(code="INTERNAL", message="boom"))


def test_raise_for_error_maps_unimplemented_to_not_implemented():
    with pytest.raises(NotImplementedError, match="no keyword search"):
        _raise_for_error(
            common_pb2.CallError(code="UNIMPLEMENTED", message="no keyword search")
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
# Real round trip: a live NATS container, a real VectorStorePrimaryAdapterNATS
# wrapping a real QdrantInMemoryAdapter, and the client talking to it over
# the wire. Skips cleanly when Docker/testcontainers is unavailable.
# ---------------------------------------------------------------------------


class _PrimaryAdapterServer:
    """Runs VectorStorePrimaryAdapterNATS on its own background event loop
    for as long as a test needs it -- the server-side mirror of the client's
    own background loop, since nats-py has no synchronous API on either
    side."""

    def __init__(
        self,
        nats_url: str,
        verifier,
        wrapped_adapter,
        primary_cls: type[
            VectorStorePrimaryAdapterNATS
        ] = VectorStorePrimaryAdapterNATS,
    ) -> None:
        self._nats_url = nats_url
        self._verifier = verifier
        self._wrapped_adapter = wrapped_adapter
        self._primary_cls = primary_cls
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: Thread | None = None
        self._nc: nats.NATS | None = None
        self._primary: VectorStorePrimaryAdapterNATS | None = None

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
            target=_run, daemon=True, name="vector-store-nats-primary-test-loop"
        )
        thread.start()
        ready.wait(timeout=15)
        self._thread = thread
        if errors:
            raise errors[0]

    async def _start_async(self) -> None:
        self._nc = await nats.connect(self._nats_url)
        self._primary = self._primary_cls(self._wrapped_adapter, self._verifier)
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


def _local_nats_server(binary: str, workdir):
    """A throwaway local nats-server (no Docker), yielded as its URL."""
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
        yield from _local_nats_server(binary, tmp_path_factory.mktemp("nats"))
        return
    try:
        # Imported here, not at module level: testcontainers is a dev-only
        # dependency, absent from environments that don't run
        # `uv sync --all-extras` for this package -- see the identical
        # pattern in ObjectStorageSecondaryAdapterNATSClient_test.py.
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
class TestVectorStoreSecondaryAdapterNATSClient(GenericVectorStoreAdapterTest):
    """Round-trips the shared IVectorStorePort contract through a real
    primary adapter (wrapping a real in-memory Qdrant adapter) and the real
    client, over a live NATS server."""

    @pytest.fixture
    def wrapped(self):
        return QdrantInMemoryAdapter(storage_path=":memory:")

    @pytest.fixture
    def legacy_store(self, wrapped):
        # Older code wrote the point on the serving side: the client reads it back.
        return legacy_store_for(wrapped)

    @pytest.fixture
    def adapter(self, nats_url, wrapped):
        server = _PrimaryAdapterServer(nats_url, JWT_SECRET, wrapped)
        server.start()

        client = VectorStoreSecondaryAdapterNATSClient(
            nats_url=nats_url,
            credentials=TEST_TOKENS.source("api"),
            timeout_seconds=10.0,
        )
        yield client
        client.close()
        server.stop()

    # Keyword search runs on the engine's store: the shared search_text tests
    # (and supports_text_search True) come from the base class, over the wire.


@pytest.mark.integration
def test_wrong_secret_surfaces_as_runtime_error(nats_url):
    wrapped = QdrantInMemoryAdapter(storage_path=":memory:")
    server = _PrimaryAdapterServer(nats_url, JWT_SECRET, wrapped)
    server.start()
    client = VectorStoreSecondaryAdapterNATSClient(
        nats_url=nats_url,
        credentials=OTHER_TOKENS.source("api"),
        timeout_seconds=5.0,
    )
    try:
        with pytest.raises(RuntimeError, match="UNAUTHENTICATED"):
            client.create_collection("docs", 4)
    finally:
        client.close()
        server.stop()


@pytest.mark.integration
def test_search_round_trips_real_similarity_scores(nats_url):
    wrapped = QdrantInMemoryAdapter(storage_path=":memory:")
    server = _PrimaryAdapterServer(nats_url, JWT_SECRET, wrapped)
    server.start()
    client = VectorStoreSecondaryAdapterNATSClient(
        nats_url=nats_url,
        credentials=TEST_TOKENS.source("api"),
        timeout_seconds=10.0,
    )
    try:
        client.initialize()
        client.create_collection("docs", 3)
        client.store_vectors(
            "docs",
            [
                VectorDocument(
                    id="doc-1",
                    vector=np.array([1.0, 0.0, 0.0], dtype=np.float32),
                    metadata={"category": "a", "raw": "x"},
                )
            ],
        )

        results = client.search(
            "docs",
            np.array([1.0, 0.0, 0.0], dtype=np.float32),
            k=1,
            include_vectors=True,
            include_metadata=True,
        )

        assert len(results) == 1
        assert results[0].id == "doc-1"
        assert results[0].score >= 0.99
        assert results[0].metadata == {"category": "a", "raw": "x"}
    finally:
        client.close()
        server.stop()


@pytest.mark.integration
def test_list_vectors_stream_without_a_streaming_engine_raises(nats_url):
    # No primary at all: nobody answers the transfer open, and the client
    # does not fall back to paging (NATS mode has no older engines).
    client = VectorStoreSecondaryAdapterNATSClient(
        nats_url=nats_url,
        credentials=TEST_TOKENS.source("api"),
        timeout_seconds=5.0,
    )
    try:
        with (
            pytest.raises(RuntimeError, match="UNAVAILABLE"),
            client.list_vectors_stream("docs") as documents,
        ):
            list(documents)
    finally:
        client.close()


def test_the_client_presents_its_credentials_token():
    client = VectorStoreSecondaryAdapterNATSClient(
        "nats://127.0.0.1:4222", StaticTokenSource("token-1", "api")
    )
    assert client._current_token() == "token-1"


# ---------------------------------------------------------------------------
# Keyword search over the wire: the engine's store answers both whether it
# can and the search itself; an engine without the subjects means "cannot".
# ---------------------------------------------------------------------------


def _client(url: str = "nats://127.0.0.1:4222", timeout: float = 10.0):
    return VectorStoreSecondaryAdapterNATSClient(
        url, TEST_TOKENS.source("api"), timeout_seconds=timeout
    )


def test_supports_text_search_is_the_engines_answer_asked_once_without_retry():
    client = _client()
    calls = []

    def answer(subject, request, response_cls, **kwargs):
        calls.append((subject, type(request).__name__, kwargs))
        return response_cls(supported=True)

    client._call = answer  # type: ignore[method-assign]

    assert client.supports_text_search() is True
    # Nobody serving the subject is an engine without it, not a handover to wait out.
    assert calls == [
        (
            "abi.svc.vector_store.v1.supports_text_search",
            "SupportsTextSearchRequest",
            {"retry_no_responders": False},
        )
    ]


def test_supports_text_search_is_false_when_the_engine_says_so():
    client = _client()
    client._call = lambda subject, request, response_cls, **kw: response_cls(  # type: ignore[method-assign]
        supported=False
    )
    assert client.supports_text_search() is False


@pytest.mark.parametrize("failure", [NoRespondersError(), TimeoutError()])
def test_supports_text_search_is_false_when_no_engine_answers(failure):
    client = _client()

    def unanswered(*args, **kwargs):
        raise failure

    client._call = unanswered  # type: ignore[method-assign]
    assert client.supports_text_search() is False


def test_supports_text_search_raises_a_refusal():
    client = _client()
    client._call = lambda subject, request, response_cls, **kw: response_cls(  # type: ignore[method-assign]
        error=common_pb2.CallError(code="INTERNAL", message="boom")
    )
    with pytest.raises(RuntimeError, match="INTERNAL"):
        client.supports_text_search()


def test_search_text_sends_the_ports_arguments():
    client = _client()
    sent = []

    def answer(subject, request, response_cls, **kwargs):
        sent.append((subject, request))
        return response_cls(
            results=vector_store_pb2.SearchResultList(
                results=[
                    vector_store_pb2.SearchResult(
                        id="doc-1", score=1.0, metadata=encode_object({"n": 7})
                    )
                ]
            )
        )

    client._call = answer  # type: ignore[method-assign]

    [hit] = client.search_text(
        "docs", "python", fields=["title"], k=3, filter={"n": 7}, include_vectors=True
    )
    bare = client.search_text("docs", "python")

    assert (hit.id, hit.score, hit.metadata, hit.vector) == (
        "doc-1",
        1.0,
        {"n": 7},
        None,
    )
    assert len(bare) == 1
    (subject, request), (_, default) = sent
    assert subject == "abi.svc.vector_store.v1.search_text"
    assert (request.collection_name, request.query, list(request.fields)) == (
        "docs",
        "python",
        ["title"],
    )
    assert (request.k, request.include_vectors) == (3, True)
    assert decode_object(request.filter) == {"n": 7}
    assert (list(default.fields), default.k, default.HasField("filter")) == (
        [],
        10,
        False,
    )


def test_search_text_without_an_engine_serving_it_is_not_implemented():
    client = _client()

    def unanswered(*args, **kwargs):
        raise NoRespondersError()

    client._call = unanswered  # type: ignore[method-assign]
    with pytest.raises(NotImplementedError):
        client.search_text("docs", "python")


def test_search_text_the_engines_store_cannot_do_is_not_implemented():
    client = _client()
    client._call = lambda subject, request, response_cls, **kw: response_cls(  # type: ignore[method-assign]
        error=common_pb2.CallError(code="UNIMPLEMENTED", message="no keywords")
    )
    with pytest.raises(NotImplementedError):
        client.search_text("docs", "python")


class _NoKeywordStore(QdrantInMemoryAdapter):
    """An engine store that cannot search by keyword."""

    def search_text(self, *args, **kwargs):
        raise NotImplementedError("this store has no keyword search")

    def supports_text_search(self) -> bool:
        return False


class _OlderPrimary(VectorStorePrimaryAdapterNATS):
    """An engine from before keyword search was on the wire: it serves every
    other subject, and nobody answers search_text / supports_text_search."""

    async def start(self, nc) -> None:
        from naas_abi_core.services.vector_store.adapters.primary import (
            vector_store__primary_adapter__NATS as module,
        )

        real = module.add_traced_service

        async def without_keyword_search(*args, **kwargs):
            service = await real(*args, **kwargs)
            add = service.add_endpoint

            async def add_endpoint(*, name, **rest):
                if name not in ("search_text", "supports_text_search"):
                    await add(name=name, **rest)

            service.add_endpoint = add_endpoint  # type: ignore[method-assign]
            return service

        with patch.object(module, "add_traced_service", without_keyword_search):
            await super().start(nc)


@pytest.mark.integration
def test_an_engine_store_without_keyword_search_says_so_over_the_wire(nats_url):
    server = _PrimaryAdapterServer(
        nats_url, JWT_SECRET, _NoKeywordStore(storage_path=":memory:")
    )
    server.start()
    client = _client(nats_url)
    try:
        client.create_collection("docs", 3)
        assert client.supports_text_search() is False
        with pytest.raises(NotImplementedError):
            client.search_text("docs", "python")
    finally:
        client.close()
        server.stop()


@pytest.mark.integration
def test_an_older_engine_has_no_keyword_search_and_answers_at_once(nats_url):
    wrapped = QdrantInMemoryAdapter(storage_path=":memory:")
    server = _PrimaryAdapterServer(nats_url, JWT_SECRET, wrapped, _OlderPrimary)
    server.start()
    client = _client(nats_url, timeout=3.0)
    try:
        client.create_collection("docs", 3)  # the older engine serves the rest
        started = time.monotonic()
        assert client.supports_text_search() is False
        assert time.monotonic() - started < 1.0  # no wait for a handover
        with pytest.raises(NotImplementedError):
            client.search_text("docs", "python")
    finally:
        client.close()
        server.stop()


# ---------------------------------------------------------------------------
# The collection's embedding model over the wire: sent at creation, read with
# the info, set through its own subject. An engine older than the field and
# the subject answers None and cannot set it.
# ---------------------------------------------------------------------------


def test_create_collection_sends_the_model_and_none_as_unset():
    client = _client()
    sent = []

    def answer(subject, request, response_cls, **kwargs):
        sent.append((subject, request))
        return response_cls()

    client._call = answer  # type: ignore[method-assign]

    client.create_collection("docs", 4, embedding_model="acme/embed-a")
    client.create_collection("bare", 4)

    (subject, with_model), (_, without) = sent
    assert subject == "abi.svc.vector_store.v1.create_collection"
    assert with_model.embedding_model == "acme/embed-a"
    assert not without.HasField("embedding_model")


def test_collection_info_reads_the_model_and_none_when_unset():
    client = _client()
    infos = iter(
        [
            vector_store_pb2.CollectionInfo(
                name="docs", dimension=4, size=0, embedding_model="acme/embed-a"
            ),
            # An older engine's info has no such field.
            vector_store_pb2.CollectionInfo(name="docs", dimension=4, size=0),
        ]
    )
    client._call = lambda subject, request, response_cls, **kw: response_cls(  # type: ignore[method-assign]
        info=next(infos)
    )

    assert client.get_collection_info("docs").embedding_model == "acme/embed-a"
    assert client.get_collection_info("docs").embedding_model is None


def test_set_collection_embedding_model_sends_the_model_or_none():
    client = _client()
    sent = []

    def answer(subject, request, response_cls, **kwargs):
        sent.append((subject, request))
        return response_cls()

    client._call = answer  # type: ignore[method-assign]

    client.set_collection_embedding_model("docs", "acme/embed-a")
    client.set_collection_embedding_model("docs", None)

    (subject, set_), (_, cleared) = sent
    assert subject == "abi.svc.vector_store.v1.set_collection_embedding_model"
    assert (set_.collection_name, set_.embedding_model) == ("docs", "acme/embed-a")
    assert not cleared.HasField("embedding_model")


def test_a_refused_model_change_is_raised_as_embedding_model_locked():
    client = _client()
    client._call = lambda subject, request, response_cls, **kw: response_cls(  # type: ignore[method-assign]
        error=common_pb2.CallError(
            code="EMBEDDING_MODEL_LOCKED", message="docs holds 3 vectors"
        )
    )

    with pytest.raises(EmbeddingModelLockedError, match="docs holds 3 vectors"):
        client.set_collection_embedding_model("docs", "acme/embed-b")


def test_setting_the_model_without_an_engine_serving_it_is_not_implemented():
    client = _client()

    def unanswered(*args, **kwargs):
        raise NoRespondersError()

    client._call = unanswered  # type: ignore[method-assign]
    with pytest.raises(NotImplementedError):
        client.set_collection_embedding_model("docs", "acme/embed-a")


class _EngineBeforeTheModel(VectorStorePrimaryAdapterNATS):
    """An engine from before the collection's model was on the wire: it ignores
    the field on create, sends none with the info, and serves no
    set_collection_embedding_model."""

    def _call_create_collection(self, req):
        req.ClearField("embedding_model")
        return super()._call_create_collection(req)

    def _call_get_collection_info(self, req):
        response = super()._call_get_collection_info(req)
        response.info.ClearField("embedding_model")
        return response

    async def start(self, nc) -> None:
        from naas_abi_core.services.vector_store.adapters.primary import (
            vector_store__primary_adapter__NATS as module,
        )

        real = module.add_traced_service

        async def without_the_model(*args, **kwargs):
            service = await real(*args, **kwargs)
            add = service.add_endpoint

            async def add_endpoint(*, name, **rest):
                if name != "set_collection_embedding_model":
                    await add(name=name, **rest)

            service.add_endpoint = add_endpoint  # type: ignore[method-assign]
            return service

        with patch.object(module, "add_traced_service", without_the_model):
            await super().start(nc)


@pytest.mark.integration
def test_an_older_engine_records_no_model_and_cannot_set_one(nats_url):
    wrapped = QdrantInMemoryAdapter(storage_path=":memory:")
    server = _PrimaryAdapterServer(
        nats_url, JWT_SECRET, wrapped, _EngineBeforeTheModel
    )
    server.start()
    client = _client(nats_url, timeout=3.0)
    try:
        client.create_collection("docs", 3, embedding_model="acme/embed-a")
        assert client.get_collection_info("docs").embedding_model is None
        with pytest.raises(NotImplementedError):
            client.set_collection_embedding_model("docs", "acme/embed-a")
    finally:
        client.close()
        server.stop()

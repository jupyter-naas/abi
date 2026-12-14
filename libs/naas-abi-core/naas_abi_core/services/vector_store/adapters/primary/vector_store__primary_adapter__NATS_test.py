"""Unit tests for VectorStorePrimaryAdapterNATS's auth/dispatch/error-mapping.

None of these need a real NATS server: each handler is invoked directly
against a minimal fake ``Request`` that records whatever gets passed to
``respond``, matching the "test the handler logic directly" option called
out for this adapter (see the object_storage sibling test's docstring).

The stub ``IVectorStorePort`` below is plain Python lists/dicts -- no real
vector math -- since the point of these tests is round-tripping data through
the wire encoding faithfully, not exercising similarity search.
"""

import asyncio
from typing import Any

import numpy as np
from naas_abi_core.engine.nats_test_tokens import OTHER_TOKENS, TEST_TOKENS
from naas_abi_core.proto.vector_store.v1 import vector_store_pb2
from naas_abi_core.services.vector_store.adapters.primary.vector_store__primary_adapter__NATS import (
    AUTH_HEADER,
    VectorStorePrimaryAdapterNATS,
)
from naas_abi_core.services.vector_store.IVectorStorePort import (
    CollectionInfo,
    IVectorStorePort,
    SearchResult,
    VectorDocument,
    VectorPage,
    must_write_embedding_model,
)
from naas_abi_core.services.vector_store.VectorStoreService import VectorStoreService
from naas_abi_proto.vector_store.values import decode_object, encode_object

SECRET = TEST_TOKENS.verifier


def _publishing_into(events: list) -> Any:
    """Engine services whose EventService records what is published."""
    from types import SimpleNamespace

    return SimpleNamespace(
        events_available=lambda: True,
        events=SimpleNamespace(publish=events.append, emit=events.append),
    )


class _FakeRequest:
    """Stands in for nats.micro.request.Request: same ``.data``/``.headers``
    surface, and ``respond`` just records the payload instead of publishing
    it anywhere."""

    def __init__(
        self,
        data: bytes,
        headers: dict[str, str] | None = None,
        subject: str = "abi.svc.vector_store.v1.list_collections",
    ) -> None:
        self.data = data
        self.headers = headers
        self.subject = subject
        self.responses: list[bytes] = []

    async def respond(
        self, data: bytes = b"", headers: dict[str, str] | None = None
    ) -> None:
        self.responses.append(data)


class _StubAdapter(IVectorStorePort):
    """Minimal in-memory IVectorStorePort for driving the handlers."""

    def __init__(self) -> None:
        self.initialized = False
        self.closed = False
        self.collections: dict[str, dict[str, Any]] = {}
        self.vectors: dict[str, dict[str, VectorDocument]] = {}
        self.models: dict[str, str | None] = {}

    def initialize(self) -> None:
        self.initialized = True

    def create_collection(
        self,
        collection_name: str,
        dimension: int,
        distance_metric: str = "cosine",
        embedding_model: str | None = None,
        **kwargs,
    ) -> None:
        self.collections[collection_name] = {
            "dimension": dimension,
            "distance_metric": distance_metric,
        }
        self.models[collection_name] = embedding_model
        self.vectors.setdefault(collection_name, {})

    def set_collection_embedding_model(
        self,
        collection_name: str,
        embedding_model: str | None,
        correct: bool = False,
    ) -> None:
        if must_write_embedding_model(
            collection_name,
            self.models.get(collection_name),
            embedding_model,
            self.count_vectors(collection_name),
            correct,
        ):
            self.models[collection_name] = embedding_model

    def delete_collection(self, collection_name: str) -> None:
        self.collections.pop(collection_name, None)
        self.vectors.pop(collection_name, None)
        self.models.pop(collection_name, None)

    def list_collections(self) -> list[str]:
        return list(self.collections.keys())

    def store_vectors(
        self, collection_name: str, documents: list[VectorDocument]
    ) -> None:
        coll = self.vectors.setdefault(collection_name, {})
        for doc in documents:
            coll[doc.id] = doc

    def search(
        self,
        collection_name: str,
        query_vector: np.ndarray,
        k: int = 10,
        filter: dict[str, Any] | None = None,
        include_vectors: bool = False,
        include_metadata: bool = True,
    ) -> list[SearchResult]:
        results = []
        for doc in self.vectors.get(collection_name, {}).values():
            if filter and any(
                doc.metadata.get(key) != value for key, value in filter.items()
            ):
                continue
            results.append(
                SearchResult(
                    id=doc.id,
                    score=1.0,
                    vector=doc.vector if include_vectors else None,
                    metadata=doc.metadata if include_metadata else None,
                )
            )
            if len(results) >= k:
                break
        return results

    def search_text(
        self,
        collection_name: str,
        query: str,
        fields: list[str] | None = None,
        k: int = 10,
        filter: dict[str, Any] | None = None,
        include_vectors: bool = False,
    ) -> list[SearchResult]:
        raise NotImplementedError

    def get_vector(
        self, collection_name: str, vector_id: str, include_vector: bool = True
    ) -> VectorDocument | None:
        doc = self.vectors.get(collection_name, {}).get(vector_id)
        if doc is None:
            return None
        if include_vector:
            return doc
        return VectorDocument(id=doc.id, vector=np.array([]), metadata=doc.metadata)

    def update_vector(
        self,
        collection_name: str,
        vector_id: str,
        vector: np.ndarray | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        existing = self.vectors[collection_name][vector_id]
        self.vectors[collection_name][vector_id] = VectorDocument(
            id=vector_id,
            vector=vector if vector is not None else existing.vector,
            metadata=metadata if metadata is not None else existing.metadata,
        )

    def delete_vectors(self, collection_name: str, vector_ids: list[str]) -> None:
        coll = self.vectors.get(collection_name, {})
        for vector_id in vector_ids:
            coll.pop(vector_id, None)

    def count_vectors(self, collection_name: str) -> int:
        return len(self.vectors.get(collection_name, {}))

    def list_vectors(
        self,
        collection_name: str,
        limit: int = 100,
        cursor: str | None = None,
        include_vectors: bool = False,
    ) -> VectorPage:
        documents = sorted(
            self.vectors.get(collection_name, {}).values(), key=lambda d: d.id
        )
        if cursor is not None:
            documents = [d for d in documents if d.id >= cursor]
        page = [
            VectorDocument(
                id=d.id,
                vector=d.vector if include_vectors else np.array([]),
                metadata=d.metadata,
            )
            for d in documents[:limit]
        ]
        next_cursor = documents[limit].id if len(documents) > limit else None
        return VectorPage(documents=page, next_cursor=next_cursor)

    def get_collection_info(self, collection_name: str) -> CollectionInfo:
        return CollectionInfo(
            name=collection_name,
            dimension=self.collections.get(collection_name, {}).get("dimension"),
            distance_metric=self.collections.get(collection_name, {}).get(
                "distance_metric"
            ),
            size=len(self.vectors.get(collection_name, {})),
            embedding_model=self.models.get(collection_name),
        )

    def close(self) -> None:
        self.closed = True


def _valid_token() -> str:
    return TEST_TOKENS.token("api")


def _list_collections_request() -> bytes:
    return vector_store_pb2.ListCollectionsRequest().SerializeToString()


# ---------------------------------------------------------------------------
# Auth.
# ---------------------------------------------------------------------------


def test_missing_token_returns_unauthenticated():
    adapter = VectorStorePrimaryAdapterNATS(_StubAdapter(), SECRET)
    request = _FakeRequest(data=_list_collections_request(), headers=None)

    asyncio.run(adapter._handle_list_collections(request))

    response = vector_store_pb2.ListCollectionsResponse()
    response.ParseFromString(request.responses[0])
    assert response.HasField("error")
    assert response.error.code == "UNAUTHENTICATED"
    assert response.error.retryable is False


def test_empty_token_header_returns_unauthenticated():
    adapter = VectorStorePrimaryAdapterNATS(_StubAdapter(), SECRET)
    request = _FakeRequest(data=_list_collections_request(), headers={AUTH_HEADER: ""})

    asyncio.run(adapter._handle_list_collections(request))

    response = vector_store_pb2.ListCollectionsResponse()
    response.ParseFromString(request.responses[0])
    assert response.error.code == "UNAUTHENTICATED"


def test_malformed_token_returns_unauthenticated():
    adapter = VectorStorePrimaryAdapterNATS(_StubAdapter(), SECRET)
    request = _FakeRequest(
        data=_list_collections_request(), headers={AUTH_HEADER: "not-a-jwt"}
    )

    asyncio.run(adapter._handle_list_collections(request))

    response = vector_store_pb2.ListCollectionsResponse()
    response.ParseFromString(request.responses[0])
    assert response.error.code == "UNAUTHENTICATED"


def test_token_signed_with_wrong_secret_returns_unauthenticated():
    adapter = VectorStorePrimaryAdapterNATS(_StubAdapter(), SECRET)
    wrong_secret_token = OTHER_TOKENS.token("api")
    request = _FakeRequest(
        data=_list_collections_request(), headers={AUTH_HEADER: wrong_secret_token}
    )

    asyncio.run(adapter._handle_list_collections(request))

    response = vector_store_pb2.ListCollectionsResponse()
    response.ParseFromString(request.responses[0])
    assert response.error.code == "UNAUTHENTICATED"


# ---------------------------------------------------------------------------
# Happy path -- one per IVectorStorePort method.
# ---------------------------------------------------------------------------


def test_successful_initialize_returns_no_error():
    stub = _StubAdapter()
    adapter = VectorStorePrimaryAdapterNATS(stub, SECRET)
    request = _FakeRequest(
        data=vector_store_pb2.InitializeRequest().SerializeToString(),
        headers={AUTH_HEADER: _valid_token()},
        subject="abi.svc.vector_store.v1.initialize",
    )

    asyncio.run(adapter._handle_initialize(request))

    response = vector_store_pb2.InitializeResponse()
    response.ParseFromString(request.responses[0])
    assert not response.HasField("error")
    assert stub.initialized is True


def test_successful_create_collection_returns_no_error():
    stub = _StubAdapter()
    adapter = VectorStorePrimaryAdapterNATS(stub, SECRET)
    request = _FakeRequest(
        data=vector_store_pb2.CreateCollectionRequest(
            collection_name="docs", dimension=4, distance_metric="cosine"
        ).SerializeToString(),
        headers={AUTH_HEADER: _valid_token()},
        subject="abi.svc.vector_store.v1.create_collection",
    )

    asyncio.run(adapter._handle_create_collection(request))

    response = vector_store_pb2.CreateCollectionResponse()
    response.ParseFromString(request.responses[0])
    assert not response.HasField("error")
    assert stub.collections["docs"] == {"dimension": 4, "distance_metric": "cosine"}


def test_successful_delete_collection_returns_no_error():
    stub = _StubAdapter()
    stub.create_collection("docs", 4)
    adapter = VectorStorePrimaryAdapterNATS(stub, SECRET)
    request = _FakeRequest(
        data=vector_store_pb2.DeleteCollectionRequest(
            collection_name="docs"
        ).SerializeToString(),
        headers={AUTH_HEADER: _valid_token()},
        subject="abi.svc.vector_store.v1.delete_collection",
    )

    asyncio.run(adapter._handle_delete_collection(request))

    response = vector_store_pb2.DeleteCollectionResponse()
    response.ParseFromString(request.responses[0])
    assert not response.HasField("error")
    assert "docs" not in stub.collections


def test_list_collections_round_trips_names():
    stub = _StubAdapter()
    stub.create_collection("docs", 4)
    stub.create_collection("images", 8)
    adapter = VectorStorePrimaryAdapterNATS(stub, SECRET)
    request = _FakeRequest(
        data=_list_collections_request(),
        headers={AUTH_HEADER: _valid_token()},
    )

    asyncio.run(adapter._handle_list_collections(request))

    response = vector_store_pb2.ListCollectionsResponse()
    response.ParseFromString(request.responses[0])
    assert not response.HasField("error")
    assert sorted(response.collections.names) == ["docs", "images"]


def test_store_vectors_round_trips_documents():
    stub = _StubAdapter()
    stub.create_collection("docs", 3)
    adapter = VectorStorePrimaryAdapterNATS(stub, SECRET)
    document = vector_store_pb2.VectorDocument(
        id="doc-1",
        vector=vector_store_pb2.VectorData(values=[0.1, 0.2, 0.3]),
        metadata=encode_object({"category": "a", "raw": "x"}),
    )
    request = _FakeRequest(
        data=vector_store_pb2.StoreVectorsRequest(
            collection_name="docs", documents=[document]
        ).SerializeToString(),
        headers={AUTH_HEADER: _valid_token()},
        subject="abi.svc.vector_store.v1.store_vectors",
    )

    asyncio.run(adapter._handle_store_vectors(request))

    response = vector_store_pb2.StoreVectorsResponse()
    response.ParseFromString(request.responses[0])
    assert not response.HasField("error")
    stored = stub.vectors["docs"]["doc-1"]
    assert stored.id == "doc-1"
    np.testing.assert_array_almost_equal(stored.vector, [0.1, 0.2, 0.3], decimal=5)
    assert stored.metadata == {"category": "a", "raw": "x"}


def test_store_vectors_from_an_older_client_merges_its_payload_into_metadata():
    # An older client still sends the nested payload: the adapter gets one metadata,
    # whose own keys win a clash.
    stub = _StubAdapter()
    stub.create_collection("docs", 3)
    adapter = VectorStorePrimaryAdapterNATS(stub, SECRET)
    document = vector_store_pb2.VectorDocument(
        id="doc-1",
        vector=vector_store_pb2.VectorData(values=[0.1, 0.2, 0.3]),
        metadata=encode_object({"category": "a", "raw": "root"}),
        payload=encode_object({"raw": "nested", "body": "x"}),
    )
    request = _FakeRequest(
        data=vector_store_pb2.StoreVectorsRequest(
            collection_name="docs", documents=[document]
        ).SerializeToString(),
        headers={AUTH_HEADER: _valid_token()},
        subject="abi.svc.vector_store.v1.store_vectors",
    )

    asyncio.run(adapter._handle_store_vectors(request))

    stored = stub.vectors["docs"]["doc-1"]
    assert stored.metadata == {"category": "a", "raw": "root", "body": "x"}


def test_search_round_trips_results():
    stub = _StubAdapter()
    stub.create_collection("docs", 2)
    stub.store_vectors(
        "docs",
        [
            VectorDocument(
                id="doc-1",
                vector=np.array([1.0, 0.0], dtype=np.float32),
                metadata={"category": "a", "raw": "x"},
            )
        ],
    )
    adapter = VectorStorePrimaryAdapterNATS(stub, SECRET)
    request = _FakeRequest(
        data=vector_store_pb2.SearchRequest(
            collection_name="docs",
            query_vector=[1.0, 0.0],
            k=5,
            include_vectors=True,
            include_metadata=True,
        ).SerializeToString(),
        headers={AUTH_HEADER: _valid_token()},
        subject="abi.svc.vector_store.v1.search",
    )

    asyncio.run(adapter._handle_search(request))

    response = vector_store_pb2.SearchResponse()
    response.ParseFromString(request.responses[0])
    assert not response.HasField("error")
    assert len(response.results.results) == 1
    result = response.results.results[0]
    assert result.id == "doc-1"
    assert result.HasField("vector")
    np.testing.assert_array_almost_equal(result.vector.values, [1.0, 0.0], decimal=5)
    assert decode_object(result.metadata) == {"category": "a", "raw": "x"}
    assert not result.HasField("payload")


def test_search_with_filter_is_forwarded_to_adapter():
    stub = _StubAdapter()
    stub.create_collection("docs", 2)
    stub.store_vectors(
        "docs",
        [
            VectorDocument(
                id="doc-1",
                vector=np.array([1.0, 0.0], dtype=np.float32),
                metadata={"category": "a"},
            ),
            VectorDocument(
                id="doc-2",
                vector=np.array([0.0, 1.0], dtype=np.float32),
                metadata={"category": "b"},
            ),
        ],
    )
    adapter = VectorStorePrimaryAdapterNATS(stub, SECRET)
    request = _FakeRequest(
        data=vector_store_pb2.SearchRequest(
            collection_name="docs",
            query_vector=[1.0, 0.0],
            k=5,
            filter=encode_object({"category": "b"}),
        ).SerializeToString(),
        headers={AUTH_HEADER: _valid_token()},
        subject="abi.svc.vector_store.v1.search",
    )

    asyncio.run(adapter._handle_search(request))

    response = vector_store_pb2.SearchResponse()
    response.ParseFromString(request.responses[0])
    assert [r.id for r in response.results.results] == ["doc-2"]


def test_get_vector_found_round_trips_document():
    stub = _StubAdapter()
    stub.create_collection("docs", 2)
    stub.store_vectors(
        "docs",
        [
            VectorDocument(
                id="doc-1",
                vector=np.array([1.0, 2.0], dtype=np.float32),
                metadata={"category": "a", "raw": "x"},
            )
        ],
    )
    adapter = VectorStorePrimaryAdapterNATS(stub, SECRET)
    request = _FakeRequest(
        data=vector_store_pb2.GetVectorRequest(
            collection_name="docs", vector_id="doc-1", include_vector=True
        ).SerializeToString(),
        headers={AUTH_HEADER: _valid_token()},
        subject="abi.svc.vector_store.v1.get_vector",
    )

    asyncio.run(adapter._handle_get_vector(request))

    response = vector_store_pb2.GetVectorResponse()
    response.ParseFromString(request.responses[0])
    assert not response.HasField("error")
    assert response.found.HasField("document")
    document = response.found.document
    assert document.id == "doc-1"
    np.testing.assert_array_almost_equal(document.vector.values, [1.0, 2.0], decimal=5)
    assert decode_object(document.metadata) == {"category": "a", "raw": "x"}
    assert not document.HasField("payload")


def test_get_vector_missing_returns_found_with_no_document():
    stub = _StubAdapter()
    stub.create_collection("docs", 2)
    adapter = VectorStorePrimaryAdapterNATS(stub, SECRET)
    request = _FakeRequest(
        data=vector_store_pb2.GetVectorRequest(
            collection_name="docs", vector_id="missing"
        ).SerializeToString(),
        headers={AUTH_HEADER: _valid_token()},
        subject="abi.svc.vector_store.v1.get_vector",
    )

    asyncio.run(adapter._handle_get_vector(request))

    response = vector_store_pb2.GetVectorResponse()
    response.ParseFromString(request.responses[0])
    assert not response.HasField("error")
    assert response.HasField("found")
    assert not response.found.HasField("document")


def test_successful_update_vector_returns_no_error():
    stub = _StubAdapter()
    stub.create_collection("docs", 2)
    stub.store_vectors(
        "docs",
        [
            VectorDocument(
                id="doc-1",
                vector=np.array([1.0, 2.0], dtype=np.float32),
                metadata={"category": "a"},
            )
        ],
    )
    adapter = VectorStorePrimaryAdapterNATS(stub, SECRET)
    request = _FakeRequest(
        data=vector_store_pb2.UpdateVectorRequest(
            collection_name="docs",
            vector_id="doc-1",
            metadata=encode_object({"category": "updated"}),
        ).SerializeToString(),
        headers={AUTH_HEADER: _valid_token()},
        subject="abi.svc.vector_store.v1.update_vector",
    )

    asyncio.run(adapter._handle_update_vector(request))

    response = vector_store_pb2.UpdateVectorResponse()
    response.ParseFromString(request.responses[0])
    assert not response.HasField("error")
    updated = stub.vectors["docs"]["doc-1"]
    assert updated.metadata == {"category": "updated"}
    np.testing.assert_array_almost_equal(updated.vector, [1.0, 2.0], decimal=5)


def test_update_vector_from_an_older_client_merges_its_payload_into_metadata():
    stub = _StubAdapter()
    stub.create_collection("docs", 2)
    stub.store_vectors(
        "docs",
        [VectorDocument(id="doc-1", vector=np.array([1.0, 2.0]), metadata={})],
    )
    adapter = VectorStorePrimaryAdapterNATS(stub, SECRET)
    request = _FakeRequest(
        data=vector_store_pb2.UpdateVectorRequest(
            collection_name="docs",
            vector_id="doc-1",
            metadata=encode_object({"category": "updated"}),
            payload=encode_object({"category": "nested", "body": "x"}),
        ).SerializeToString(),
        headers={AUTH_HEADER: _valid_token()},
        subject="abi.svc.vector_store.v1.update_vector",
    )

    asyncio.run(adapter._handle_update_vector(request))

    updated = stub.vectors["docs"]["doc-1"]
    assert updated.metadata == {"category": "updated", "body": "x"}


def test_successful_delete_vectors_returns_no_error():
    stub = _StubAdapter()
    stub.create_collection("docs", 2)
    stub.store_vectors(
        "docs",
        [
            VectorDocument(
                id="doc-1", vector=np.array([1.0, 2.0], dtype=np.float32), metadata={}
            ),
            VectorDocument(
                id="doc-2", vector=np.array([3.0, 4.0], dtype=np.float32), metadata={}
            ),
        ],
    )
    adapter = VectorStorePrimaryAdapterNATS(stub, SECRET)
    request = _FakeRequest(
        data=vector_store_pb2.DeleteVectorsRequest(
            collection_name="docs", vector_ids=["doc-1"]
        ).SerializeToString(),
        headers={AUTH_HEADER: _valid_token()},
        subject="abi.svc.vector_store.v1.delete_vectors",
    )

    asyncio.run(adapter._handle_delete_vectors(request))

    response = vector_store_pb2.DeleteVectorsResponse()
    response.ParseFromString(request.responses[0])
    assert not response.HasField("error")
    assert list(stub.vectors["docs"].keys()) == ["doc-2"]


def test_count_vectors_round_trips_count():
    stub = _StubAdapter()
    stub.create_collection("docs", 2)
    stub.store_vectors(
        "docs",
        [
            VectorDocument(
                id="doc-1", vector=np.array([1.0, 2.0], dtype=np.float32), metadata={}
            ),
            VectorDocument(
                id="doc-2", vector=np.array([3.0, 4.0], dtype=np.float32), metadata={}
            ),
        ],
    )
    adapter = VectorStorePrimaryAdapterNATS(stub, SECRET)
    request = _FakeRequest(
        data=vector_store_pb2.CountVectorsRequest(
            collection_name="docs"
        ).SerializeToString(),
        headers={AUTH_HEADER: _valid_token()},
        subject="abi.svc.vector_store.v1.count_vectors",
    )

    asyncio.run(adapter._handle_count_vectors(request))

    response = vector_store_pb2.CountVectorsResponse()
    response.ParseFromString(request.responses[0])
    assert not response.HasField("error")
    assert response.count == 2


def test_successful_close_returns_no_error():
    stub = _StubAdapter()
    service = VectorStoreService(stub)
    service.initialize()
    adapter = VectorStorePrimaryAdapterNATS(service, SECRET)
    request = _FakeRequest(
        data=vector_store_pb2.CloseRequest().SerializeToString(),
        headers={AUTH_HEADER: _valid_token()},
        subject="abi.svc.vector_store.v1.close",
    )

    asyncio.run(adapter._handle_close(request))

    response = vector_store_pb2.CloseResponse()
    response.ParseFromString(request.responses[0])
    assert not response.HasField("error")
    assert stub.closed is True


# ---------------------------------------------------------------------------
# Generic exception mapping -- IVectorStorePort declares no typed exceptions,
# so every adapter failure maps to INTERNAL (see the module docstring).
# ---------------------------------------------------------------------------


def test_unexpected_exception_maps_to_internal_and_does_not_leak_message():
    class _BoomAdapter(_StubAdapter):
        def list_collections(self) -> list[str]:
            raise RuntimeError("some sensitive internal detail")

    adapter = VectorStorePrimaryAdapterNATS(_BoomAdapter(), SECRET)
    request = _FakeRequest(
        data=_list_collections_request(), headers={AUTH_HEADER: _valid_token()}
    )

    asyncio.run(adapter._handle_list_collections(request))

    response = vector_store_pb2.ListCollectionsResponse()
    response.ParseFromString(request.responses[0])
    assert response.error.code == "INTERNAL"
    assert response.error.retryable is True
    assert "sensitive internal detail" not in response.error.message


# ---------------------------------------------------------------------------
# Lifecycle no-ops.
# ---------------------------------------------------------------------------


def test_stop_without_start_is_a_noop():
    adapter = VectorStorePrimaryAdapterNATS(_StubAdapter(), SECRET)
    asyncio.run(adapter.stop())  # must not raise


def test_owner_emits_audit_for_remote_vector_mutations():
    from unittest.mock import Mock

    from naas_abi_core.services.vector_store.ontologies.modules.VectorStoreEventOntology import (
        CollectionDeleted,
        CollectionEnsured,
        DocumentsDeleted,
    )

    events: list = []
    service = VectorStoreService(Mock())
    service.set_services(_publishing_into(events))
    primary = VectorStorePrimaryAdapterNATS(service, SECRET)
    primary._call_create_collection(
        vector_store_pb2.CreateCollectionRequest(collection_name="test", dimension=3)
    )
    primary._call_delete_vectors(
        vector_store_pb2.DeleteVectorsRequest(
            collection_name="test", vector_ids=["one"]
        )
    )
    primary._call_delete_collection(
        vector_store_pb2.DeleteCollectionRequest(collection_name="test")
    )
    assert [type(e) for e in events] == [
        CollectionEnsured,
        DocumentsDeleted,
        CollectionDeleted,
    ]
    assert events[1].document_count == 1


def test_remote_calls_reach_the_domain_service_and_audit_once():
    """Every endpoint goes through VectorStoreService: one event per mutation,
    reads publish nothing, and the port's arguments pass as given."""
    from naas_abi_core.services.vector_store.ontologies.modules.VectorStoreEventOntology import (
        CollectionEnsured,
        DocumentsAdded,
        DocumentsDeleted,
        DocumentUpdated,
        VectorStoreError,
    )

    events: list = []
    stub = _StubAdapter()
    service = VectorStoreService(stub)
    service.set_services(_publishing_into(events))
    primary = VectorStorePrimaryAdapterNATS(service, SECRET)

    def call(handler, message, subject):
        request = _FakeRequest(
            data=message.SerializeToString(),
            headers={AUTH_HEADER: _valid_token()},
            subject=f"abi.svc.vector_store.v1.{subject}",
        )
        asyncio.run(handler(request))
        return request.responses[0]

    call(
        primary._handle_create_collection,
        vector_store_pb2.CreateCollectionRequest(
            collection_name="docs", dimension=2, distance_metric="cosine"
        ),
        "create_collection",
    )
    call(
        primary._handle_store_vectors,
        vector_store_pb2.StoreVectorsRequest(
            collection_name="docs",
            documents=[
                vector_store_pb2.VectorDocument(
                    id="a", vector=vector_store_pb2.VectorData(values=[0.1, 0.2])
                )
            ],
        ),
        "store_vectors",
    )
    call(
        primary._handle_update_vector,
        vector_store_pb2.UpdateVectorRequest(
            collection_name="docs", vector_id="a", metadata=encode_object({"k": 1})
        ),
        "update_vector",
    )
    call(
        primary._handle_count_vectors,
        vector_store_pb2.CountVectorsRequest(collection_name="docs"),
        "count_vectors",
    )
    # The port's contract, unchanged over NATS: deleting no ids is a no-op.
    emptied = vector_store_pb2.DeleteVectorsResponse.FromString(
        call(
            primary._handle_delete_vectors,
            vector_store_pb2.DeleteVectorsRequest(collection_name="docs"),
            "delete_vectors",
        )
    )

    assert [type(e) for e in events] == [
        CollectionEnsured,
        DocumentsAdded,
        DocumentUpdated,
        DocumentsDeleted,
    ]
    assert not emptied.HasField("error")
    assert not any(isinstance(e, VectorStoreError) for e in events)


# ---------------------------------------------------------------------------
# list_vectors / get_collection_info (admin browsing).
# ---------------------------------------------------------------------------


def _seeded_stub() -> _StubAdapter:
    stub = _StubAdapter()
    stub.create_collection("docs", 2, "euclidean")
    stub.store_vectors(
        "docs",
        [
            VectorDocument(
                id=f"doc-{i}",
                vector=np.array([float(i), 1.0], dtype=np.float32),
                metadata={"i": i, "text": f"t{i}"} if i else {"i": i},
            )
            for i in range(3)
        ],
    )
    return stub


def _list_vectors(adapter, **fields) -> vector_store_pb2.ListVectorsResponse:
    request = _FakeRequest(
        data=vector_store_pb2.ListVectorsRequest(**fields).SerializeToString(),
        headers={AUTH_HEADER: _valid_token()},
        subject="abi.svc.vector_store.v1.list_vectors",
    )
    asyncio.run(adapter._handle_list_vectors(request))
    response = vector_store_pb2.ListVectorsResponse()
    response.ParseFromString(request.responses[0])
    return response


def test_list_vectors_round_trips_pages_and_cursor():
    adapter = VectorStorePrimaryAdapterNATS(_seeded_stub(), SECRET)

    first = _list_vectors(adapter, collection_name="docs", limit=2)
    second = _list_vectors(
        adapter, collection_name="docs", limit=2, cursor=first.page.next_cursor
    )

    assert [d.id for d in first.page.documents] == ["doc-0", "doc-1"]
    assert first.page.next_cursor == "doc-2"
    assert [d.id for d in second.page.documents] == ["doc-2"]
    assert not second.page.HasField("next_cursor")
    doc = first.page.documents[1]
    assert decode_object(doc.metadata) == {"i": 1, "text": "t1"}  # an int, not 1.0
    assert decode_object(first.page.documents[0].metadata) == {"i": 0}
    assert not doc.HasField("payload")


def test_list_vectors_sends_vectors_only_on_request():
    adapter = VectorStorePrimaryAdapterNATS(_seeded_stub(), SECRET)

    light = _list_vectors(adapter, collection_name="docs", limit=1)
    full = _list_vectors(adapter, collection_name="docs", limit=1, include_vectors=True)

    assert list(light.page.documents[0].vector.values) == []
    assert list(full.page.documents[0].vector.values) == [0.0, 1.0]


def test_get_collection_info_round_trips():
    adapter = VectorStorePrimaryAdapterNATS(_seeded_stub(), SECRET)
    request = _FakeRequest(
        data=vector_store_pb2.GetCollectionInfoRequest(
            collection_name="docs"
        ).SerializeToString(),
        headers={AUTH_HEADER: _valid_token()},
        subject="abi.svc.vector_store.v1.get_collection_info",
    )

    asyncio.run(adapter._handle_get_collection_info(request))

    response = vector_store_pb2.GetCollectionInfoResponse()
    response.ParseFromString(request.responses[0])
    assert not response.HasField("error")
    assert (response.info.name, response.info.dimension) == ("docs", 2)
    assert (response.info.distance_metric, response.info.size) == ("euclidean", 3)


def test_get_collection_info_leaves_unknown_fields_unset():
    stub = _seeded_stub()
    stub.collections["docs"] = {}
    adapter = VectorStorePrimaryAdapterNATS(stub, SECRET)
    request = _FakeRequest(
        data=vector_store_pb2.GetCollectionInfoRequest(
            collection_name="docs"
        ).SerializeToString(),
        headers={AUTH_HEADER: _valid_token()},
        subject="abi.svc.vector_store.v1.get_collection_info",
    )

    asyncio.run(adapter._handle_get_collection_info(request))

    response = vector_store_pb2.GetCollectionInfoResponse()
    response.ParseFromString(request.responses[0])
    assert not response.info.HasField("dimension")
    assert not response.info.HasField("distance_metric")


def test_new_endpoints_require_a_token():
    adapter = VectorStorePrimaryAdapterNATS(_seeded_stub(), SECRET)
    request = _FakeRequest(
        data=vector_store_pb2.ListVectorsRequest(
            collection_name="docs"
        ).SerializeToString(),
        headers={},
        subject="abi.svc.vector_store.v1.list_vectors",
    )

    asyncio.run(adapter._handle_list_vectors(request))

    response = vector_store_pb2.ListVectorsResponse()
    response.ParseFromString(request.responses[0])
    assert response.error.code == "UNAUTHENTICATED"


# ---------------------------------------------------------------------------
# Streamed listing: the transfer operation's frames.
# ---------------------------------------------------------------------------


def test_list_vectors_transfer_frames_carry_every_document_in_bounded_pages():
    from naas_abi_core.services.vector_store.adapters.QdrantInMemoryAdapter import (
        QdrantInMemoryAdapter,
    )
    from naas_abi_core.services.vector_store.adapters.vector_store_stream_codec import (
        decode_frame,
    )

    store = QdrantInMemoryAdapter(storage_path=":memory:")
    store.initialize()
    store.create_collection("docs", 256)
    store.store_vectors(
        "docs",
        [
            VectorDocument(
                id=f"d{i:04d}",
                vector=np.full(256, i, dtype=np.float32),
                metadata={"i": i},
            )
            for i in range(1_200)
        ],
    )
    primary = VectorStorePrimaryAdapterNATS(store, SECRET)
    metadata = vector_store_pb2.ListVectorsRequest(
        collection_name="docs", include_vectors=True
    ).SerializeToString()

    async def frames():
        return [
            frame
            async for frame in primary._transfer_frames("list_vectors", metadata, None)
        ]

    collected = asyncio.run(frames())

    assert len(collected) > 1 and all(len(f) < 512 * 1024 for f in collected)
    documents = [d for frame in collected for d in decode_frame(frame)]
    assert len(documents) == 1_200 and len({d.id for d in documents}) == 1_200
    assert all(len(d.vector.values) == 256 for d in documents)


def test_port_arguments_the_convenience_methods_refuse_pass_over_nats():
    """search with k=0 and an update with nothing to change reach the port as
    they would locally; only VectorStoreService's convenience methods refuse."""
    stub = _seeded_stub()
    primary = VectorStorePrimaryAdapterNATS(stub, SECRET)

    def call(handler, message, subject):
        request = _FakeRequest(
            data=message.SerializeToString(),
            headers={AUTH_HEADER: _valid_token()},
            subject=f"abi.svc.vector_store.v1.{subject}",
        )
        asyncio.run(handler(request))
        return request.responses[0]

    searched = vector_store_pb2.SearchResponse.FromString(
        call(
            primary._handle_search,
            vector_store_pb2.SearchRequest(
                collection_name="docs", query_vector=[1.0, 1.0], k=0
            ),
            "search",
        )
    )
    updated = vector_store_pb2.UpdateVectorResponse.FromString(
        call(
            primary._handle_update_vector,
            vector_store_pb2.UpdateVectorRequest(
                collection_name="docs", vector_id="doc-1"
            ),
            "update_vector",
        )
    )
    assert not searched.HasField("error")
    assert not updated.HasField("error")


def test_the_owner_prepares_its_adapter_before_serving_a_call():
    # An engine's adapter may need initialize() (SqliteVec does); remote
    # callers must not depend on something in-process touching it first.
    from naas_abi_core.services.vector_store.adapters.SqliteVecAdapter import (
        SqliteVecAdapter,
    )

    store = SqliteVecAdapter(":memory:")
    adapter = VectorStorePrimaryAdapterNATS(VectorStoreService(store), SECRET)
    request = _FakeRequest(
        data=vector_store_pb2.CreateCollectionRequest(
            collection_name="docs", dimension=4, distance_metric="cosine"
        ).SerializeToString(),
        headers={AUTH_HEADER: _valid_token()},
        subject="abi.svc.vector_store.v1.create_collection",
    )

    asyncio.run(adapter._handle_create_collection(request))

    response = vector_store_pb2.CreateCollectionResponse()
    response.ParseFromString(request.responses[0])
    assert not response.HasField("error")
    assert store.list_collections() == ["docs"]


# ---------------------------------------------------------------------------
# Keyword search: search_text, and supports_text_search answered by the
# engine's own store.
# ---------------------------------------------------------------------------


class _KeywordStub(_StubAdapter):
    """A store that searches by keyword, recording the arguments it got."""

    def __init__(self) -> None:
        super().__init__()
        self.text_calls: list[dict[str, Any]] = []

    def search_text(
        self,
        collection_name: str,
        query: str,
        fields: list[str] | None = None,
        k: int = 10,
        filter: dict[str, Any] | None = None,
        include_vectors: bool = False,
    ) -> list[SearchResult]:
        self.text_calls.append(
            {
                "collection_name": collection_name,
                "query": query,
                "fields": fields,
                "k": k,
                "filter": filter,
                "include_vectors": include_vectors,
            }
        )
        return [
            SearchResult(
                id=doc.id,
                score=1.0,
                vector=doc.vector if include_vectors else None,
                metadata=doc.metadata,
            )
            for doc in self.vectors.get(collection_name, {}).values()
            if query.lower() in str((doc.metadata or {}).get("text", "")).lower()
        ][:k]

    def supports_text_search(self) -> bool:
        return True


def _keyword_stub() -> _KeywordStub:
    stub = _KeywordStub()
    stub.create_collection("docs", 2)
    stub.store_vectors(
        "docs",
        [
            VectorDocument(
                id="doc-1",
                vector=np.array([1.0, 0.0], dtype=np.float32),
                metadata={"text": "Python engineer", "n": 7},
            ),
            VectorDocument(
                id="doc-2",
                vector=np.array([0.0, 1.0], dtype=np.float32),
                metadata={"text": "Rust"},
            ),
        ],
    )
    return stub


def _search_text(adapter, token: str | None = None, **fields):
    request = _FakeRequest(
        data=vector_store_pb2.SearchTextRequest(**fields).SerializeToString(),
        headers={AUTH_HEADER: token if token is not None else _valid_token()},
        subject="abi.svc.vector_store.v1.search_text",
    )
    asyncio.run(adapter._handle_search_text(request))
    return vector_store_pb2.SearchTextResponse.FromString(request.responses[0])


def _supports_text_search(adapter, token: str | None = None):
    request = _FakeRequest(
        data=vector_store_pb2.SupportsTextSearchRequest().SerializeToString(),
        headers={AUTH_HEADER: token if token is not None else _valid_token()},
        subject="abi.svc.vector_store.v1.supports_text_search",
    )
    asyncio.run(adapter._handle_supports_text_search(request))
    return vector_store_pb2.SupportsTextSearchResponse.FromString(request.responses[0])


def test_search_text_round_trips_results_and_forwards_every_argument():
    stub = _keyword_stub()
    adapter = VectorStorePrimaryAdapterNATS(stub, SECRET)

    response = _search_text(
        adapter,
        collection_name="docs",
        query="python",
        fields=["text", "title"],
        k=3,
        filter=encode_object({"n": 7}),
        include_vectors=True,
    )

    assert not response.HasField("error")
    [result] = response.results.results
    assert (result.id, result.score) == ("doc-1", 1.0)
    np.testing.assert_array_almost_equal(result.vector.values, [1.0, 0.0], decimal=5)
    assert decode_object(result.metadata) == {"text": "Python engineer", "n": 7}
    assert stub.text_calls == [
        {
            "collection_name": "docs",
            "query": "python",
            "fields": ["text", "title"],
            "k": 3,
            "filter": {"n": 7},  # an int, not 7.0
            "include_vectors": True,
        }
    ]


def test_search_text_without_fields_or_filter_reaches_the_store_as_none():
    stub = _keyword_stub()
    adapter = VectorStorePrimaryAdapterNATS(stub, SECRET)

    response = _search_text(adapter, collection_name="docs", query="rust", k=10)

    assert [r.id for r in response.results.results] == ["doc-2"]
    assert not response.results.results[0].HasField("vector")
    call = stub.text_calls[0]
    assert (call["fields"], call["filter"], call["include_vectors"]) == (
        None,
        None,
        False,
    )


def test_search_text_on_a_store_that_cannot_is_unimplemented():
    adapter = VectorStorePrimaryAdapterNATS(_seeded_stub(), SECRET)

    response = _search_text(adapter, collection_name="docs", query="t1", k=10)

    assert response.error.code == "UNIMPLEMENTED"
    assert response.error.retryable is False


def test_search_text_checks_the_collection_name():
    adapter = VectorStorePrimaryAdapterNATS(_keyword_stub(), SECRET)

    response = _search_text(adapter, collection_name="no such/name", query="x", k=1)

    assert response.error.code == "INVALID_ARGUMENT"


def test_supports_text_search_is_the_engine_stores_answer():
    yes = _supports_text_search(VectorStorePrimaryAdapterNATS(_keyword_stub(), SECRET))
    no = _supports_text_search(VectorStorePrimaryAdapterNATS(_seeded_stub(), SECRET))

    assert (yes.HasField("supported"), yes.supported) == (True, True)
    assert (no.HasField("supported"), no.supported) == (True, False)


def test_keyword_endpoints_require_a_token():
    adapter = VectorStorePrimaryAdapterNATS(_keyword_stub(), SECRET)

    searched = _search_text(adapter, token="", collection_name="docs", query="x", k=1)
    asked = _supports_text_search(adapter, token="")

    assert searched.error.code == "UNAUTHENTICATED"
    assert asked.error.code == "UNAUTHENTICATED"


def test_keyword_endpoints_are_served():
    from unittest.mock import AsyncMock, patch

    from naas_abi_core.services.vector_store.adapters.primary import (
        vector_store__primary_adapter__NATS as module,
    )

    service = AsyncMock()
    adapter = VectorStorePrimaryAdapterNATS(_keyword_stub(), SECRET)
    adapter._transfer = AsyncMock()
    with patch.object(module, "add_traced_service", AsyncMock(return_value=service)):
        asyncio.run(adapter.start(AsyncMock()))

    subjects = {c.kwargs["subject"] for c in service.add_endpoint.call_args_list}
    assert {
        "abi.svc.vector_store.v1.search_text",
        "abi.svc.vector_store.v1.supports_text_search",
    } <= subjects


# ---------------------------------------------------------------------------
# The collection's embedding model: recorded at creation, read with the info,
# set while the collection is empty. The engine never embeds.
# ---------------------------------------------------------------------------


def _create(adapter, **fields):
    request = _FakeRequest(
        data=vector_store_pb2.CreateCollectionRequest(**fields).SerializeToString(),
        headers={AUTH_HEADER: _valid_token()},
        subject="abi.svc.vector_store.v1.create_collection",
    )
    asyncio.run(adapter._handle_create_collection(request))
    return vector_store_pb2.CreateCollectionResponse.FromString(request.responses[0])


def _info(adapter, name: str = "docs"):
    request = _FakeRequest(
        data=vector_store_pb2.GetCollectionInfoRequest(
            collection_name=name
        ).SerializeToString(),
        headers={AUTH_HEADER: _valid_token()},
        subject="abi.svc.vector_store.v1.get_collection_info",
    )
    asyncio.run(adapter._handle_get_collection_info(request))
    return vector_store_pb2.GetCollectionInfoResponse.FromString(request.responses[0])


def _set_model(adapter, token: str | None = None, **fields):
    request = _FakeRequest(
        data=vector_store_pb2.SetCollectionEmbeddingModelRequest(
            **fields
        ).SerializeToString(),
        headers={AUTH_HEADER: token if token is not None else _valid_token()},
        subject="abi.svc.vector_store.v1.set_collection_embedding_model",
    )
    asyncio.run(adapter._handle_set_collection_embedding_model(request))
    return vector_store_pb2.SetCollectionEmbeddingModelResponse.FromString(
        request.responses[0]
    )


def test_create_collection_records_the_model_sent():
    stub = _StubAdapter()
    adapter = VectorStorePrimaryAdapterNATS(stub, SECRET)

    with_model = _create(
        adapter, collection_name="docs", dimension=4, embedding_model="acme/embed-a"
    )
    # An older client sends no model: nothing is recorded.
    without = _create(adapter, collection_name="bare", dimension=4)

    assert not with_model.HasField("error") and not without.HasField("error")
    assert stub.models == {"docs": "acme/embed-a", "bare": None}


def test_get_collection_info_carries_the_model_and_leaves_none_unset():
    stub = _StubAdapter()
    stub.create_collection("docs", 4, embedding_model="acme/embed-a")
    stub.create_collection("bare", 4)
    adapter = VectorStorePrimaryAdapterNATS(stub, SECRET)

    recorded = _info(adapter, "docs").info
    nothing = _info(adapter, "bare").info

    assert (recorded.HasField("embedding_model"), recorded.embedding_model) == (
        True,
        "acme/embed-a",
    )
    assert not nothing.HasField("embedding_model")


def test_set_collection_embedding_model_sets_and_clears_on_an_empty_collection():
    stub = _StubAdapter()
    stub.create_collection("docs", 2)
    adapter = VectorStorePrimaryAdapterNATS(stub, SECRET)

    set_ = _set_model(adapter, collection_name="docs", embedding_model="acme/embed-a")
    assert not set_.HasField("error")
    assert stub.models["docs"] == "acme/embed-a"

    cleared = _set_model(adapter, collection_name="docs")  # unset: None
    assert not cleared.HasField("error")
    assert stub.models["docs"] is None


def test_changing_the_model_of_a_filled_collection_is_refused_on_the_wire():
    stub = _seeded_stub()
    stub.models["docs"] = "acme/embed-a"
    adapter = VectorStorePrimaryAdapterNATS(stub, SECRET)

    same = _set_model(adapter, collection_name="docs", embedding_model="acme/embed-a")
    refused = _set_model(
        adapter, collection_name="docs", embedding_model="acme/embed-b"
    )

    assert not same.HasField("error")
    assert refused.error.code == "EMBEDDING_MODEL_LOCKED"
    assert refused.error.retryable is False
    assert "docs" in refused.error.message
    assert stub.models["docs"] == "acme/embed-a"


def test_a_wrong_model_of_a_filled_collection_is_corrected_on_the_wire():
    stub = _seeded_stub()
    stub.models["docs"] = "acme/embed-a"
    adapter = VectorStorePrimaryAdapterNATS(stub, SECRET)

    corrected = _set_model(
        adapter, collection_name="docs", embedding_model="acme/embed-b", correct=True
    )

    assert not corrected.HasField("error")
    assert stub.models["docs"] == "acme/embed-b"


def test_set_collection_embedding_model_checks_its_arguments():
    adapter = VectorStorePrimaryAdapterNATS(_seeded_stub(), SECRET)

    bad_name = _set_model(adapter, collection_name="no such/name", embedding_model="m")
    bad_model = _set_model(adapter, collection_name="docs", embedding_model=" ")
    no_token = _set_model(adapter, token="", collection_name="docs")

    assert bad_name.error.code == "INVALID_ARGUMENT"
    assert bad_model.error.code == "INVALID_ARGUMENT"
    assert no_token.error.code == "UNAUTHENTICATED"


def test_set_collection_embedding_model_is_served():
    from unittest.mock import AsyncMock, patch

    from naas_abi_core.services.vector_store.adapters.primary import (
        vector_store__primary_adapter__NATS as module,
    )

    service = AsyncMock()
    adapter = VectorStorePrimaryAdapterNATS(_StubAdapter(), SECRET)
    adapter._transfer = AsyncMock()
    with patch.object(module, "add_traced_service", AsyncMock(return_value=service)):
        asyncio.run(adapter.start(AsyncMock()))

    subjects = {c.kwargs["subject"] for c in service.add_endpoint.call_args_list}
    assert "abi.svc.vector_store.v1.set_collection_embedding_model" in subjects

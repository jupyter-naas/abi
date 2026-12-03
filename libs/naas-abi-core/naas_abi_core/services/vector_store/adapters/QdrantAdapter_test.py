import os
import uuid

import numpy as np
import pytest
from qdrant_client import QdrantClient
from qdrant_client.models import PointStruct

from ..IVectorStorePort import VectorDocument
from ..IVectorStorePort_test import (
    CollectionModelContract,
    GenericVectorStoreAdapterTest,
    LegacyStore,
    TextSearchContract,
)
from .QdrantAdapter import QdrantAdapter


def legacy_store_for(adapter: QdrantAdapter) -> LegacyStore:
    """Writes a point as the adapter did before #1749: the metadata at the point's
    top level, the nested payload under its ``payload`` key."""

    def store(collection_name, vector_id, vector, metadata, payload):
        assert adapter.client is not None
        adapter.client.upsert(
            collection_name=collection_name,
            points=[
                PointStruct(
                    id=vector_id,
                    vector=vector.tolist(),
                    payload={**metadata, "payload": payload},
                )
            ],
        )

    return store


@pytest.mark.skipif(
    os.getenv("QDRANT_HOST") is None,
    reason="Qdrant integration tests require QDRANT_HOST to be set",
)
class TestQdrantAdapter(GenericVectorStoreAdapterTest):
    @pytest.fixture
    def adapter(self):
        adapter = QdrantAdapter(
            host=os.getenv("QDRANT_HOST", "localhost"),
            port=int(os.getenv("QDRANT_PORT", "6333")),
            api_key=os.getenv("QDRANT_API_KEY"),
            https=os.getenv("QDRANT_HTTPS", "false").lower() == "true",
        )

        adapter.initialize()

        try:
            adapter.delete_collection("test_collection")
        except Exception:  # noqa: BLE001,S110
            pass

        yield adapter

        try:
            adapter.delete_collection("test_collection")
        except Exception:  # noqa: BLE001,S110
            pass

        adapter.close()

    @pytest.fixture
    def legacy_store(self, adapter):
        return legacy_store_for(adapter)

    def test_distance_metric_mapping(self):
        adapter = QdrantAdapter()

        from qdrant_client.models import Distance

        assert adapter._get_distance_metric("cosine") == Distance.COSINE
        assert adapter._get_distance_metric("euclidean") == Distance.EUCLID
        assert adapter._get_distance_metric("dot") == Distance.DOT
        assert adapter._get_distance_metric("unknown") == Distance.COSINE

    def test_adapter_not_initialized_error(self):
        adapter = QdrantAdapter()

        with pytest.raises(RuntimeError, match="Adapter not initialized"):
            adapter.create_collection("test", 128)

        with pytest.raises(RuntimeError, match="Adapter not initialized"):
            adapter.list_collections()

        with pytest.raises(RuntimeError, match="Adapter not initialized"):
            adapter.store_vectors("test", [])


@pytest.mark.skipif(
    os.getenv("QDRANT_HOST") is None,
    reason="Qdrant integration tests require QDRANT_HOST to be set",
)
class TestQdrantAdapterSearchText(TextSearchContract):
    """``search_text`` against a real Qdrant: ``MatchText`` over a full-text index the
    adapter makes when missing. Its own collection, and UUID point ids."""

    @pytest.fixture
    def test_collection_name(self) -> str:
        return f"abi_test_search_text_{uuid.uuid4().hex[:12]}"

    @pytest.fixture
    def test_dimension(self) -> int:
        return 8

    @pytest.fixture
    def text_id(self):
        return lambda name: str(uuid.uuid5(uuid.NAMESPACE_URL, name))

    @pytest.fixture
    def adapter(self, test_collection_name):
        adapter = QdrantAdapter(
            host=os.getenv("QDRANT_HOST", "localhost"),
            port=int(os.getenv("QDRANT_PORT", "6333")),
            api_key=os.getenv("QDRANT_API_KEY"),
            https=os.getenv("QDRANT_HTTPS", "false").lower() == "true",
        )
        adapter.initialize()
        yield adapter
        try:
            adapter.delete_collection(test_collection_name)
        except Exception:  # noqa: BLE001,S110
            pass
        adapter.close()

    @pytest.fixture
    def legacy_store(self, adapter):
        return legacy_store_for(adapter)

    def test_a_full_text_index_is_made_once(self, adapter, text_collection):
        adapter.search_text(text_collection, "python")
        assert adapter.client is not None
        schema = adapter.client.get_collection(text_collection).payload_schema
        assert {"text", "payload.text"} <= set(schema)
        adapter.search_text(text_collection, "python")  # already there: nothing to do


class TestQdrantAdapterCollectionModel(CollectionModelContract):
    """The collection's model on ``QdrantAdapter``, over qdrant-client's local mode
    (the same calls as against a server: collection ``metadata`` on create, read in
    ``config.metadata``, merged by ``update_collection``). Point ids are UUIDs."""

    @pytest.fixture
    def test_collection_name(self) -> str:
        return "model_collection"

    @pytest.fixture
    def test_dimension(self) -> int:
        return 8

    @pytest.fixture
    def text_id(self):
        return lambda name: str(uuid.uuid5(uuid.NAMESPACE_URL, name))

    @pytest.fixture
    def adapter(self):
        adapter = QdrantAdapter()
        adapter.client = QdrantClient(location=":memory:")
        yield adapter
        adapter.close()

    def test_other_metadata_keys_are_kept(self, adapter):
        adapter.create_collection(
            "docs", 4, embedding_model="acme/embed-a", metadata={"owner": "demo"}
        )
        adapter.set_collection_embedding_model("docs", "acme/embed-b")

        assert adapter.client is not None
        assert adapter.client.get_collection("docs").config.metadata == {
            "owner": "demo",
            "embedding_model": "acme/embed-b",
        }

    def test_a_collection_without_metadata_reports_no_model(self, adapter):
        adapter.create_collection("docs", 4)
        assert adapter.client is not None
        assert adapter.client.get_collection("docs").config.metadata is None
        assert adapter.get_collection_info("docs").embedding_model is None


def test_count_vectors_is_the_exact_point_count():
    """Not ``indexed_vectors_count``: Qdrant indexes a collection only past its
    indexing threshold, so a small one counts 0 there (local mode too)."""
    adapter = QdrantAdapter()
    adapter.client = QdrantClient(location=":memory:")
    adapter.create_collection("docs", 4)
    adapter.store_vectors(
        "docs",
        [
            VectorDocument(
                id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"d{i}")),
                vector=np.array([1.0, 0.0, 0.0, float(i)]),
                metadata={},
            )
            for i in range(3)
        ],
    )
    assert adapter.client.get_collection("docs").indexed_vectors_count == 0

    assert adapter.count_vectors("docs") == 3
    adapter.close()

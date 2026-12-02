import os
import uuid

import pytest

from ..IVectorStorePort_test import GenericVectorStoreAdapterTest, TextSearchContract
from .QdrantAdapter import QdrantAdapter


@pytest.mark.skipif(
    os.getenv("QDRANT_HOST") is None,
    reason="Qdrant integration tests require QDRANT_HOST to be set"
)
class TestQdrantAdapter(GenericVectorStoreAdapterTest):
    @pytest.fixture
    def adapter(self):
        adapter = QdrantAdapter(
            host=os.getenv("QDRANT_HOST", "localhost"),
            port=int(os.getenv("QDRANT_PORT", "6333")),
            api_key=os.getenv("QDRANT_API_KEY"),
            https=os.getenv("QDRANT_HTTPS", "false").lower() == "true"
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

    def test_a_full_text_index_is_made_once(self, adapter, text_collection):
        adapter.search_text(text_collection, "python")
        assert adapter.client is not None
        schema = adapter.client.get_collection(text_collection).payload_schema
        assert {"text", "payload.text"} <= set(schema)
        adapter.search_text(text_collection, "python")  # already there: nothing to do

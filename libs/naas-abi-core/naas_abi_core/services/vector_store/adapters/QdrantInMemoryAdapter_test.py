from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest
from naas_abi_core.services.vector_store.adapters.QdrantInMemoryAdapter import (
    QdrantInMemoryAdapter,
)
from naas_abi_core.services.vector_store.IVectorStorePort import VectorDocument
from naas_abi_core.services.vector_store.IVectorStorePort_test import (
    GenericVectorStoreAdapterTest,
    LegacyStore,
)
from qdrant_client.models import PointStruct


def legacy_store_for(adapter: QdrantInMemoryAdapter) -> LegacyStore:
    """Writes a point as the adapter did before #1749: the metadata at the point's
    top level, the nested payload under its ``payload`` key."""

    def store(collection_name, vector_id, vector, metadata, payload):
        values = vector.tolist()
        adapter._require_initialized().upsert(
            collection_name=collection_name,
            points=[
                PointStruct(
                    id=adapter._point_id(vector_id),
                    vector=values,
                    payload={
                        **metadata,
                        "payload": payload,
                        "_abi_id": vector_id,
                        "_abi_vector": values,
                    },
                )
            ],
        )

    return store


class TestQdrantInMemoryAdapter(GenericVectorStoreAdapterTest):
    @pytest.fixture
    def adapter(self):
        adapter = QdrantInMemoryAdapter(storage_path=":memory:")
        adapter.initialize()
        yield adapter
        adapter.close()

    @pytest.fixture
    def legacy_store(self, adapter):
        return legacy_store_for(adapter)

    def test_persistence_across_restart(self, tmp_path):
        storage_path = str(tmp_path / "qdrant-local")

        adapter = QdrantInMemoryAdapter(storage_path=storage_path)
        adapter.initialize()
        adapter.create_collection("persist", 4)
        adapter.store_vectors(
            "persist",
            [
                VectorDocument(
                    id="doc-1",
                    vector=np.array([0.1, 0.2, 0.3, 0.4], dtype=np.float32),
                    metadata={"kind": "test", "v": 1},
                )
            ],
        )
        adapter.close()

        restarted = QdrantInMemoryAdapter(storage_path=storage_path)
        restarted.initialize()
        assert "persist" in restarted.list_collections()
        result = restarted.get_vector("persist", "doc-1")
        assert result is not None
        assert result.metadata["kind"] == "test"
        restarted.close()

    def test_concurrent_upsert_and_search(self, tmp_path):
        adapter = QdrantInMemoryAdapter(
            storage_path=str(tmp_path / "qdrant-concurrency")
        )
        adapter.initialize()
        adapter.create_collection("conc", 8)

        def _upsert(i: int) -> None:
            vector = np.ones(8, dtype=np.float32) * i
            adapter.store_vectors(
                "conc",
                [
                    VectorDocument(
                        id=f"doc-{i}",
                        vector=vector,
                        metadata={"i": i},
                    )
                ],
            )

        with ThreadPoolExecutor(max_workers=8) as executor:
            list(executor.map(_upsert, range(30)))

        query = np.ones(8, dtype=np.float32) * 29
        results = adapter.search("conc", query, k=5)
        assert len(results) > 0
        assert adapter.count_vectors("conc") == 30
        adapter.close()


def test_the_model_sits_in_the_collection_metadata_beside_other_keys():
    adapter = QdrantInMemoryAdapter(storage_path=":memory:")
    adapter.initialize()
    adapter.create_collection(
        "docs", 4, embedding_model="acme/embed-a", metadata={"owner": "demo"}
    )
    client = adapter._require_initialized()
    assert client.get_collection("docs").config.metadata == {
        "owner": "demo",
        "embedding_model": "acme/embed-a",
    }

    adapter.set_collection_embedding_model("docs", "acme/embed-b")
    adapter.set_collection_embedding_model("docs", None)

    assert client.get_collection("docs").config.metadata["owner"] == "demo"
    assert adapter.get_collection_info("docs").embedding_model is None
    adapter.close()


def test_the_model_survives_a_restart(tmp_path):
    storage_path = str(tmp_path / "qdrant-model")
    adapter = QdrantInMemoryAdapter(storage_path=storage_path)
    adapter.initialize()
    adapter.create_collection("docs", 4, embedding_model="acme/embed-a")
    adapter.close()

    restarted = QdrantInMemoryAdapter(storage_path=storage_path)
    restarted.initialize()
    assert restarted.get_collection_info("docs").embedding_model == "acme/embed-a"
    restarted.close()

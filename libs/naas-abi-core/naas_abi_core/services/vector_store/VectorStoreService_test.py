from unittest.mock import Mock

import numpy as np
import pytest

from .IVectorStorePort import (
    CollectionInfo,
    EmbeddingModelLockedError,
    InvalidEmbeddingModelError,
    IVectorStorePort,
    SearchResult,
    VectorDocument,
    VectorPage,
)
from .VectorStoreService import VectorStoreService


class TestVectorStoreService:
    @pytest.fixture
    def mock_adapter(self):
        adapter = Mock(spec=IVectorStorePort)
        adapter.initialize = Mock()
        adapter.list_collections = Mock(return_value=[])
        adapter.create_collection = Mock()
        adapter.delete_collection = Mock()
        adapter.store_vectors = Mock()
        adapter.search = Mock()
        adapter.get_vector = Mock()
        adapter.update_vector = Mock()
        adapter.delete_vectors = Mock()
        adapter.count_vectors = Mock()
        adapter.close = Mock()
        return adapter

    @pytest.fixture
    def service(self, mock_adapter):
        return VectorStoreService(mock_adapter)

    def test_initialize(self, service, mock_adapter):
        service.initialize()
        mock_adapter.initialize.assert_called_once()

        service.initialize()
        mock_adapter.initialize.assert_called_once()

    def test_ensure_collection_create_new(self, service, mock_adapter):
        mock_adapter.list_collections.return_value = []

        service.ensure_collection("test_collection", 128)

        mock_adapter.create_collection.assert_called_once_with(
            "test_collection", 128, "cosine"
        )

    def test_ensure_collection_exists_no_recreate(self, service, mock_adapter):
        mock_adapter.list_collections.return_value = ["test_collection"]

        service.ensure_collection("test_collection", 128, recreate=False)

        mock_adapter.create_collection.assert_not_called()
        mock_adapter.delete_collection.assert_not_called()

    def test_ensure_collection_recreate(self, service, mock_adapter):
        mock_adapter.list_collections.return_value = ["test_collection"]

        service.ensure_collection("test_collection", 128, recreate=True)

        mock_adapter.delete_collection.assert_called_once_with("test_collection")
        mock_adapter.create_collection.assert_called_once_with(
            "test_collection", 128, "cosine"
        )

    def test_add_documents(self, service, mock_adapter):
        ids = ["doc1", "doc2"]
        vectors = [np.random.randn(128), np.random.randn(128)]
        metadata = [{"key": "value1"}, {"key": "value2"}]

        service.add_documents("test_collection", ids, vectors, metadata)

        mock_adapter.store_vectors.assert_called_once()
        call_args = mock_adapter.store_vectors.call_args
        assert call_args[0][0] == "test_collection"
        assert len(call_args[0][1]) == 2
        assert call_args[0][1][0].id == "doc1"

    def test_add_documents_validation(self, service, mock_adapter):
        with pytest.raises(ValueError, match="IDs and vectors cannot be empty"):
            service.add_documents("test_collection", [], [])

        with pytest.raises(ValueError, match="Number of IDs must match"):
            service.add_documents(
                "test_collection",
                ["doc1"],
                [np.random.randn(128), np.random.randn(128)],
            )

    def test_search_similar(self, service, mock_adapter):
        mock_results = [
            SearchResult(id="doc1", score=0.95, metadata={"key": "value1"}),
            SearchResult(id="doc2", score=0.85, metadata={"key": "value2"}),
        ]
        mock_adapter.search.return_value = mock_results

        query_vector = np.random.randn(128)
        results = service.search_similar("test_collection", query_vector, k=5)

        assert len(results) == 2
        assert results[0].id == "doc1"
        mock_adapter.search.assert_called_once()

    def test_search_similar_with_threshold(self, service, mock_adapter):
        mock_results = [
            SearchResult(id="doc1", score=0.95),
            SearchResult(id="doc2", score=0.85),
            SearchResult(id="doc3", score=0.75),
        ]
        mock_adapter.search.return_value = mock_results

        query_vector = np.random.randn(128)
        results = service.search_similar(
            "test_collection", query_vector, k=5, score_threshold=0.8
        )

        assert len(results) == 2
        assert all(r.score >= 0.8 for r in results)

    def test_get_document(self, service, mock_adapter):
        mock_doc = VectorDocument(
            id="doc1", vector=np.random.randn(128), metadata={"key": "value"}
        )
        mock_adapter.get_vector.return_value = mock_doc

        doc = service.get_document("test_collection", "doc1")

        assert doc.id == "doc1"
        mock_adapter.get_vector.assert_called_once_with("test_collection", "doc1", True)

    def test_update_document(self, service, mock_adapter):
        new_metadata = {"key": "new_value"}

        service.update_document("test_collection", "doc1", metadata=new_metadata)

        mock_adapter.update_vector.assert_called_once_with(
            "test_collection", "doc1", None, new_metadata
        )

    def test_add_documents_with_deprecated_payloads_merges_them(
        self, service, mock_adapter
    ):
        with pytest.warns(
            DeprecationWarning, match=r"add_documents\(payloads=\.\.\.\)"
        ):
            service.add_documents(
                "test_collection",
                ["doc1", "doc2"],
                [np.random.randn(128), np.random.randn(128)],
                metadata=[{"text": "root"}, {}],
                payloads=[{"text": "nested", "n": 1}, {"n": 2}],
            )

        documents = mock_adapter.store_vectors.call_args[0][1]
        assert [d.metadata for d in documents] == [
            {"text": "root", "n": 1},
            {"n": 2},
        ]

    def test_add_documents_without_payloads_does_not_warn(
        self, service, mock_adapter, recwarn
    ):
        service.add_documents(
            "test_collection", ["doc1"], [np.random.randn(128)], [{"k": "v"}]
        )
        assert not [w for w in recwarn if issubclass(w.category, DeprecationWarning)]

    def test_update_document_with_deprecated_payload_merges_it(
        self, service, mock_adapter
    ):
        with pytest.warns(DeprecationWarning, match="update_document"):
            service.update_document(
                "test_collection",
                "doc1",
                metadata={"a": 1},
                payload={"a": 2, "b": 3},
            )

        mock_adapter.update_vector.assert_called_once_with(
            "test_collection", "doc1", None, {"a": 1, "b": 3}
        )

    def test_update_document_with_only_a_deprecated_payload(
        self, service, mock_adapter
    ):
        with pytest.warns(DeprecationWarning):
            service.update_document("test_collection", "doc1", payload={"b": 3})

        mock_adapter.update_vector.assert_called_once_with(
            "test_collection", "doc1", None, {"b": 3}
        )

    def test_update_document_validation(self, service, mock_adapter):
        with pytest.raises(ValueError, match="At least one of"):
            service.update_document("test_collection", "doc1")

    def test_delete_documents(self, service, mock_adapter):
        service.delete_documents("test_collection", ["doc1", "doc2"])

        mock_adapter.delete_vectors.assert_called_once_with(
            "test_collection", ["doc1", "doc2"]
        )

    def test_delete_documents_validation(self, service, mock_adapter):
        with pytest.raises(ValueError, match="Document IDs cannot be empty"):
            service.delete_documents("test_collection", [])

    def test_get_collection_size(self, service, mock_adapter):
        mock_adapter.count_vectors.return_value = 42

        count = service.get_collection_size("test_collection")

        assert count == 42
        mock_adapter.count_vectors.assert_called_once_with("test_collection")

    def test_list_collections(self, service, mock_adapter):
        mock_adapter.list_collections.return_value = ["coll1", "coll2"]

        collections = service.list_collections()

        assert collections == ["coll1", "coll2"]

    def test_delete_collection(self, service, mock_adapter):
        service.delete_collection("test_collection")

        mock_adapter.delete_collection.assert_called_once_with("test_collection")

    def test_close(self, service, mock_adapter):
        service.initialize()
        service.close()

        mock_adapter.close.assert_called_once()
        assert not service._initialized

    def test_list_documents_pages_through_the_adapter(self, service, mock_adapter):
        page = VectorPage(documents=[], next_cursor="next")
        mock_adapter.list_vectors.return_value = page

        result = service.list_documents(
            "docs", limit=5, cursor="start", include_vectors=True
        )

        assert result is page
        mock_adapter.list_vectors.assert_called_once_with(
            "docs", limit=5, cursor="start", include_vectors=True
        )

    def test_list_documents_validation(self, service, mock_adapter):
        with pytest.raises(ValueError):
            service.list_documents("docs", limit=0)
        with pytest.raises(ValueError):
            service.list_documents("docs", limit=10_001)
        mock_adapter.list_vectors.assert_not_called()

    def test_get_collection_info(self, service, mock_adapter):
        info = CollectionInfo("docs", 4, "cosine", 2)
        mock_adapter.get_collection_info.return_value = info

        assert service.get_collection_info("docs") is info
        mock_adapter.get_collection_info.assert_called_once_with("docs")

    # ------------------------------------------------------------------
    # The collection's embedding model: recorded and read, never used to embed.
    # ------------------------------------------------------------------

    def test_ensure_collection_records_the_model_of_a_new_collection(
        self, service, mock_adapter
    ):
        service.ensure_collection("docs", 4, embedding_model="acme/embed-a")

        mock_adapter.create_collection.assert_called_once_with(
            "docs", 4, "cosine", embedding_model="acme/embed-a"
        )

    def test_ensure_collection_leaves_an_existing_collections_model(
        self, service, mock_adapter
    ):
        mock_adapter.list_collections.return_value = ["docs"]

        service.ensure_collection("docs", 4, embedding_model="acme/embed-a")

        mock_adapter.create_collection.assert_not_called()
        mock_adapter.set_collection_embedding_model.assert_not_called()

    def test_recreating_a_collection_records_the_model_given(
        self, service, mock_adapter
    ):
        mock_adapter.list_collections.return_value = ["docs"]

        service.ensure_collection(
            "docs", 4, recreate=True, embedding_model="acme/embed-b"
        )

        mock_adapter.create_collection.assert_called_once_with(
            "docs", 4, "cosine", embedding_model="acme/embed-b"
        )

    def test_create_collection_passes_the_model(self, service, mock_adapter):
        service.create_collection("docs", 4, "dot", embedding_model="acme/embed-a")
        service.create_collection("bare", 4)

        assert mock_adapter.create_collection.call_args_list == [
            (("docs", 4, "dot"), {"embedding_model": "acme/embed-a"}),
            (("bare", 4, "cosine"), {}),
        ]

    def test_set_collection_embedding_model_goes_to_the_adapter(
        self, service, mock_adapter
    ):
        service.set_collection_embedding_model("docs", "acme/embed-a")
        service.set_collection_embedding_model("docs", None)

        service.set_collection_embedding_model("docs", "acme/embed-b", correct=True)

        assert mock_adapter.set_collection_embedding_model.call_args_list == [
            (("docs", "acme/embed-a", False), {}),
            (("docs", None, False), {}),
            (("docs", "acme/embed-b", True), {}),
        ]

    def test_a_refused_model_change_reaches_the_caller(self, service, mock_adapter):
        mock_adapter.set_collection_embedding_model.side_effect = (
            EmbeddingModelLockedError("docs", "acme/embed-a", "acme/embed-b", 2)
        )

        with pytest.raises(EmbeddingModelLockedError):
            service.set_collection_embedding_model("docs", "acme/embed-b")

    @pytest.mark.parametrize("model", ["", "  ", " acme/embed-a"])
    def test_an_invalid_model_name_never_reaches_the_adapter(
        self, service, mock_adapter, model
    ):
        with pytest.raises(InvalidEmbeddingModelError):
            service.set_collection_embedding_model("docs", model)
        with pytest.raises(InvalidEmbeddingModelError):
            service.ensure_collection("docs", 4, embedding_model=model)
        with pytest.raises(InvalidEmbeddingModelError):
            service.create_collection("docs", 4, embedding_model=model)
        mock_adapter.set_collection_embedding_model.assert_not_called()
        mock_adapter.create_collection.assert_not_called()

    def test_collection_info_carries_the_model(self, service, mock_adapter):
        info = CollectionInfo("docs", 4, "cosine", 2, embedding_model="acme/embed-a")
        mock_adapter.get_collection_info.return_value = info

        assert service.get_collection_info("docs").embedding_model == "acme/embed-a"
        assert CollectionInfo("docs", 4, "cosine", 2).embedding_model is None

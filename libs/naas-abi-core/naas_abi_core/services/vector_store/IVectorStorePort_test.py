from abc import ABC
from collections.abc import Callable
from typing import Any

import numpy as np
import pytest

from .IVectorStorePort import (
    EmbeddingModelLockedError,
    InvalidEmbeddingModelError,
    IVectorStorePort,
    SearchResult,
    VectorDocument,
    check_embedding_model,
    merge_legacy_payload,
    metadata_from_stored,
    must_write_embedding_model,
)

# Writes one point as the code before #1749 did: ``metadata`` where the adapter keeps
# it, and the separate nested ``payload`` where the adapter kept that (Qdrant: under a
# ``payload`` key of the point; sqlite-vec: its ``payload`` column). Arguments:
# collection, id, vector, metadata, payload.
LegacyStore = Callable[[str, str, np.ndarray, dict[str, Any], dict[str, Any]], None]


class TextSearchContract(ABC):
    """``search_text`` on one adapter: keyword search over the text fields (``text``
    by default) of the metadata, a legacy nested payload's included, exact filters,
    ``k``.

    A subclass gives ``adapter``, ``test_collection_name``, ``test_dimension`` and
    ``legacy_store`` (a ``LegacyStore`` writing to ``adapter``'s backend); ``text_id``
    maps a document's name to the id the backend takes (remote Qdrant only takes
    unsigned integers and UUIDs)."""

    @pytest.fixture
    def legacy_store(self, adapter) -> LegacyStore:
        raise NotImplementedError("Subclasses must provide a legacy_store fixture")

    @pytest.fixture
    def text_id(self):
        return lambda name: name

    @pytest.fixture
    def text_documents(self, test_dimension, text_id) -> list[VectorDocument]:
        rng = np.random.default_rng(7)

        def vector() -> np.ndarray:
            return rng.standard_normal(test_dimension).astype(np.float32)

        # One point per person, flat fields (as a CV collection holds them).
        return [
            VectorDocument(
                id=text_id("p1"),
                vector=vector(),
                metadata={
                    "full_name": "Ada Example",
                    "text": "Senior Python engineer at Acme",
                    "organizations": ["acme", "demo"],
                },
            ),
            VectorDocument(
                id=text_id("p2"),
                vector=vector(),
                metadata={
                    "full_name": "Bob Example",
                    "text": "Data analyst: SQL, Python",
                    "organizations": ["demo"],
                },
            ),
        ]

    @pytest.fixture
    def text_collection(
        self,
        adapter,
        test_collection_name,
        test_dimension,
        text_documents,
        legacy_store,
        text_id,
    ):
        adapter.initialize()
        adapter.create_collection(test_collection_name, test_dimension)
        adapter.store_vectors(test_collection_name, text_documents)
        # Written by older code, with part of their data in a nested payload: a
        # person's note, and a conversation's chunk with its text there.
        rng = np.random.default_rng(8)
        legacy_store(
            test_collection_name,
            text_id("p3"),
            rng.standard_normal(test_dimension).astype(np.float32),
            {"full_name": "Cy Example", "text": "Project manager"},
            {"note": "python curious"},
        )
        legacy_store(
            test_collection_name,
            text_id("c1"),
            rng.standard_normal(test_dimension).astype(np.float32),
            {"chunk_index": 0},
            {"text": "A chunk about python"},
        )
        return test_collection_name

    def _ids(self, results, text_id) -> set[str]:
        names = {text_id(name): name for name in ("p1", "p2", "p3", "c1")}
        return {names[str(result.id)] for result in results}

    def test_supports_text_search(self, adapter):
        assert adapter.supports_text_search() is True

    def test_search_text_matches_the_text_field_case_ignored(
        self, adapter, text_collection, text_id
    ):
        found = adapter.search_text(text_collection, "PYTHON", k=10)
        # ``text`` in the metadata, a legacy payload's included; p3's ``note`` is not
        # searched.
        assert self._ids(found, text_id) == {"p1", "p2", "c1"}
        assert all(result.score == 1.0 for result in found)
        (ada,) = [r for r in found if str(r.id) == text_id("p1")]
        assert ada.metadata["full_name"] == "Ada Example"
        assert ada.metadata["organizations"] == ["acme", "demo"]
        assert ada.vector is None

    def test_search_text_needs_every_word(self, adapter, text_collection, text_id):
        found = adapter.search_text(text_collection, "python engineer", k=10)
        assert self._ids(found, text_id) == {"p1"}

    def test_search_text_over_named_fields(self, adapter, text_collection, text_id):
        by_name = adapter.search_text(text_collection, "ada", fields=["full_name"])
        assert self._ids(by_name, text_id) == {"p1"}
        in_legacy = adapter.search_text(text_collection, "python", fields=["note"])
        assert self._ids(in_legacy, text_id) == {"p3"}
        (cy,) = in_legacy
        assert cy.metadata == {
            "full_name": "Cy Example",
            "text": "Project manager",
            "note": "python curious",
        }

    def test_search_text_narrowed_by_exact_filters(
        self, adapter, text_collection, text_id
    ):
        # A list holds the value when one of its elements equals it.
        found = adapter.search_text(
            text_collection, "python", k=10, filter={"organizations": "acme"}
        )
        assert self._ids(found, text_id) == {"p1"}
        nowhere = adapter.search_text(
            text_collection, "python", filter={"organizations": "nowhere"}
        )
        assert nowhere == []

    def test_search_text_returns_at_most_k(self, adapter, text_collection):
        assert len(adapter.search_text(text_collection, "python", k=2)) == 2
        assert adapter.search_text(text_collection, "nothing-like-this") == []


class CollectionModelContract(ABC):
    """A collection's embedding model on one adapter: recorded at creation, read back
    in ``get_collection_info``, ``None`` when nothing is recorded. A first model is
    declared at any time; changed or cleared only while the collection is empty (the
    same model again is a no-op).

    A subclass gives ``adapter``, ``test_collection_name`` and ``test_dimension``;
    ``text_id`` maps a document's name to an id the backend takes."""

    @pytest.fixture
    def text_id(self):
        return lambda name: name

    def _one_vector(self, adapter, collection_name, dimension, text_id) -> None:
        vector = np.random.default_rng(3).standard_normal(dimension).astype(np.float32)
        adapter.store_vectors(
            collection_name,
            [VectorDocument(id=text_id("m1"), vector=vector, metadata={"n": 1})],
        )

    def _model(self, adapter, collection_name) -> str | None:
        return adapter.get_collection_info(collection_name).embedding_model

    def test_a_collection_created_with_a_model_reports_it(
        self, adapter, test_collection_name, test_dimension
    ):
        adapter.initialize()
        adapter.create_collection(
            test_collection_name, test_dimension, embedding_model="acme/embed-small"
        )

        info = adapter.get_collection_info(test_collection_name)

        assert info.embedding_model == "acme/embed-small"
        assert info.dimension == test_dimension

    def test_a_collection_created_without_a_model_reports_none(
        self, adapter, test_collection_name, test_dimension
    ):
        adapter.initialize()
        adapter.create_collection(test_collection_name, test_dimension)

        assert self._model(adapter, test_collection_name) is None

    def test_the_model_of_an_empty_collection_is_set_changed_and_cleared(
        self, adapter, test_collection_name, test_dimension
    ):
        adapter.initialize()
        adapter.create_collection(test_collection_name, test_dimension)

        adapter.set_collection_embedding_model(test_collection_name, "acme/embed-a")
        assert self._model(adapter, test_collection_name) == "acme/embed-a"
        adapter.set_collection_embedding_model(test_collection_name, "acme/embed-b")
        assert self._model(adapter, test_collection_name) == "acme/embed-b"
        adapter.set_collection_embedding_model(test_collection_name, None)
        assert self._model(adapter, test_collection_name) is None

    def test_setting_the_same_model_on_a_filled_collection_does_nothing(
        self, adapter, test_collection_name, test_dimension, text_id
    ):
        adapter.initialize()
        adapter.create_collection(
            test_collection_name, test_dimension, embedding_model="acme/embed-a"
        )
        self._one_vector(adapter, test_collection_name, test_dimension, text_id)

        adapter.set_collection_embedding_model(test_collection_name, "acme/embed-a")

        info = adapter.get_collection_info(test_collection_name)
        assert (info.embedding_model, info.size) == ("acme/embed-a", 1)

    @pytest.mark.parametrize("wanted", ["acme/embed-b", None])
    def test_changing_the_model_of_a_filled_collection_is_refused(
        self, adapter, test_collection_name, test_dimension, text_id, wanted
    ):
        adapter.initialize()
        adapter.create_collection(
            test_collection_name, test_dimension, embedding_model="acme/embed-a"
        )
        self._one_vector(adapter, test_collection_name, test_dimension, text_id)

        with pytest.raises(EmbeddingModelLockedError) as refused:
            adapter.set_collection_embedding_model(test_collection_name, wanted)

        assert test_collection_name in str(refused.value)
        assert self._model(adapter, test_collection_name) == "acme/embed-a"

    @pytest.mark.parametrize("wanted", ["acme/embed-b", None])
    def test_a_wrong_model_of_a_filled_collection_is_corrected(
        self, adapter, test_collection_name, test_dimension, text_id, wanted
    ):
        adapter.initialize()
        adapter.create_collection(
            test_collection_name, test_dimension, embedding_model="acme/embed-a"
        )
        self._one_vector(adapter, test_collection_name, test_dimension, text_id)

        adapter.set_collection_embedding_model(
            test_collection_name, wanted, correct=True
        )

        info = adapter.get_collection_info(test_collection_name)
        # The record changes; the vectors are left as they are.
        assert (info.embedding_model, info.size) == (wanted, 1)

    def test_a_first_model_is_declared_on_a_filled_collection_without_one(
        self, adapter, test_collection_name, test_dimension, text_id
    ):
        adapter.initialize()
        adapter.create_collection(test_collection_name, test_dimension)
        self._one_vector(adapter, test_collection_name, test_dimension, text_id)

        adapter.set_collection_embedding_model(test_collection_name, "acme/embed-a")

        info = adapter.get_collection_info(test_collection_name)
        assert (info.embedding_model, info.size) == ("acme/embed-a", 1)
        # Declared, it is locked as any other: it cannot change nor be cleared.
        for wanted in ("acme/embed-b", None):
            with pytest.raises(EmbeddingModelLockedError):
                adapter.set_collection_embedding_model(test_collection_name, wanted)
        assert self._model(adapter, test_collection_name) == "acme/embed-a"

    def test_an_emptied_collection_takes_another_model(
        self, adapter, test_collection_name, test_dimension, text_id
    ):
        adapter.initialize()
        adapter.create_collection(
            test_collection_name, test_dimension, embedding_model="acme/embed-a"
        )
        self._one_vector(adapter, test_collection_name, test_dimension, text_id)
        adapter.delete_vectors(test_collection_name, [text_id("m1")])

        adapter.set_collection_embedding_model(test_collection_name, "acme/embed-b")

        assert self._model(adapter, test_collection_name) == "acme/embed-b"

    def test_the_model_goes_with_its_collection(
        self, adapter, test_collection_name, test_dimension
    ):
        adapter.initialize()
        adapter.create_collection(
            test_collection_name, test_dimension, embedding_model="acme/embed-a"
        )
        adapter.delete_collection(test_collection_name)
        adapter.create_collection(test_collection_name, test_dimension)

        assert self._model(adapter, test_collection_name) is None


class GenericVectorStoreAdapterTest(TextSearchContract, CollectionModelContract):
    @pytest.fixture
    def adapter(self) -> IVectorStorePort:
        raise NotImplementedError("Subclasses must provide an adapter fixture")

    @pytest.fixture
    def test_collection_name(self) -> str:
        return "test_collection"

    @pytest.fixture
    def test_dimension(self) -> int:
        return 128

    @pytest.fixture
    def sample_vectors(self) -> list[np.ndarray]:
        np.random.seed(42)
        return [np.random.randn(128).astype(np.float32) for _ in range(5)]

    @pytest.fixture
    def sample_documents(self, sample_vectors) -> list[VectorDocument]:
        return [
            VectorDocument(
                id=f"doc_{i}",
                vector=vector,
                metadata={"category": f"cat_{i % 2}", "index": i, "data": f"data_{i}"},
            )
            for i, vector in enumerate(sample_vectors)
        ]

    def test_initialize(self, adapter):
        adapter.initialize()
        assert True

    def test_create_and_list_collections(
        self, adapter, test_collection_name, test_dimension
    ):
        adapter.initialize()

        adapter.create_collection(
            test_collection_name, test_dimension, distance_metric="cosine"
        )

        collections = adapter.list_collections()
        assert test_collection_name in collections

    def test_store_and_retrieve_vectors(
        self, adapter, test_collection_name, test_dimension, sample_documents
    ):
        adapter.initialize()

        adapter.create_collection(test_collection_name, test_dimension)

        adapter.store_vectors(test_collection_name, sample_documents)

        retrieved = adapter.get_vector(
            test_collection_name, "doc_0", include_vector=True
        )

        assert retrieved is not None
        assert retrieved.id == "doc_0"
        assert retrieved.metadata["category"] == "cat_0"
        assert retrieved.metadata["data"] == "data_0"
        assert retrieved.vector is not None
        np.testing.assert_array_almost_equal(
            retrieved.vector, sample_documents[0].vector, decimal=5
        )

    def test_search_vectors(
        self, adapter, test_collection_name, test_dimension, sample_documents
    ):
        adapter.initialize()

        adapter.create_collection(test_collection_name, test_dimension)
        adapter.store_vectors(test_collection_name, sample_documents)

        query_vector = sample_documents[0].vector
        results = adapter.search(
            test_collection_name, query_vector, k=3, include_metadata=True
        )

        assert len(results) <= 3
        assert results[0].id == "doc_0"
        assert results[0].score >= 0.99

    def test_search_with_filter(
        self, adapter, test_collection_name, test_dimension, sample_documents
    ):
        adapter.initialize()

        adapter.create_collection(test_collection_name, test_dimension)
        adapter.store_vectors(test_collection_name, sample_documents)

        query_vector = sample_documents[0].vector
        results = adapter.search(
            test_collection_name,
            query_vector,
            k=10,
            filter={"category": "cat_0"},
            include_metadata=True,
        )

        for result in results:
            assert result.metadata["category"] == "cat_0"

    def test_update_vector(
        self, adapter, test_collection_name, test_dimension, sample_documents
    ):
        adapter.initialize()

        adapter.create_collection(test_collection_name, test_dimension)
        adapter.store_vectors(test_collection_name, [sample_documents[0]])

        new_metadata = {"category": "updated", "new_field": "value"}
        adapter.update_vector(test_collection_name, "doc_0", metadata=new_metadata)

        retrieved = adapter.get_vector(test_collection_name, "doc_0")
        assert retrieved.metadata["category"] == "updated"
        assert retrieved.metadata["new_field"] == "value"

    def test_delete_vectors(
        self, adapter, test_collection_name, test_dimension, sample_documents
    ):
        adapter.initialize()

        adapter.create_collection(test_collection_name, test_dimension)
        adapter.store_vectors(test_collection_name, sample_documents)

        initial_count = adapter.count_vectors(test_collection_name)
        assert initial_count == len(sample_documents)

        adapter.delete_vectors(test_collection_name, ["doc_0", "doc_1"])

        final_count = adapter.count_vectors(test_collection_name)
        assert final_count == initial_count - 2

        deleted_doc = adapter.get_vector(test_collection_name, "doc_0")
        assert deleted_doc is None

    def test_count_vectors(
        self, adapter, test_collection_name, test_dimension, sample_documents
    ):
        adapter.initialize()

        adapter.create_collection(test_collection_name, test_dimension)

        count_empty = adapter.count_vectors(test_collection_name)
        assert count_empty == 0

        adapter.store_vectors(test_collection_name, sample_documents)

        count_filled = adapter.count_vectors(test_collection_name)
        assert count_filled == len(sample_documents)

    def test_delete_collection(self, adapter, test_collection_name, test_dimension):
        adapter.initialize()

        adapter.create_collection(test_collection_name, test_dimension)

        collections_before = adapter.list_collections()
        assert test_collection_name in collections_before

        adapter.delete_collection(test_collection_name)

        collections_after = adapter.list_collections()
        assert test_collection_name not in collections_after

    def test_close(self, adapter):
        adapter.initialize()
        adapter.close()
        assert True

    # ------------------------------------------------------------------
    # Paging through a collection and describing it (admin browsing).
    # ------------------------------------------------------------------

    def _walk(self, adapter, collection_name, limit, include_vectors=False):
        ids, cursor = [], None
        for _ in range(100):
            page = adapter.list_vectors(
                collection_name,
                limit=limit,
                cursor=cursor,
                include_vectors=include_vectors,
            )
            assert len(page.documents) <= limit
            ids += [document.id for document in page.documents]
            cursor = page.next_cursor
            if cursor is None:
                return ids
        raise AssertionError("list_vectors never ended")

    def test_list_vectors_pages_through_every_document_once(
        self, adapter, test_collection_name, test_dimension, sample_documents
    ):
        adapter.initialize()
        adapter.create_collection(test_collection_name, test_dimension)
        adapter.store_vectors(test_collection_name, sample_documents)

        ids = self._walk(adapter, test_collection_name, limit=2)

        assert sorted(ids) == sorted(d.id for d in sample_documents)
        assert len(ids) == len(set(ids))
        # Stable order: walking again, with another page size, gives the same ids.
        assert self._walk(adapter, test_collection_name, limit=3) == ids
        assert self._walk(adapter, test_collection_name, limit=100) == ids

    def test_list_vectors_carries_metadata_and_vectors_only_on_request(
        self, adapter, test_collection_name, test_dimension, sample_documents
    ):
        adapter.initialize()
        adapter.create_collection(test_collection_name, test_dimension)
        adapter.store_vectors(test_collection_name, sample_documents)

        light = {d.id: d for d in adapter.list_vectors(test_collection_name).documents}
        full = {
            d.id: d
            for d in adapter.list_vectors(
                test_collection_name, include_vectors=True
            ).documents
        }

        assert light["doc_1"].metadata == {
            "category": "cat_1",
            "index": 1,
            "data": "data_1",
        }
        assert light["doc_1"].vector.size == 0
        np.testing.assert_array_almost_equal(
            full["doc_1"].vector, sample_documents[1].vector, decimal=5
        )

    def test_list_vectors_of_an_empty_collection(
        self, adapter, test_collection_name, test_dimension
    ):
        adapter.initialize()
        adapter.create_collection(test_collection_name, test_dimension)

        page = adapter.list_vectors(test_collection_name)

        assert page.documents == []
        assert page.next_cursor is None

    def test_collection_info_reports_dimension_metric_and_size(
        self, adapter, test_collection_name, test_dimension, sample_documents
    ):
        adapter.initialize()
        adapter.create_collection(
            test_collection_name, test_dimension, distance_metric="euclidean"
        )
        adapter.store_vectors(test_collection_name, sample_documents)

        info = adapter.get_collection_info(test_collection_name)

        assert info.name == test_collection_name
        assert info.dimension == test_dimension
        assert info.distance_metric == "euclidean"
        assert info.size == len(sample_documents)

    # ------------------------------------------------------------------
    # Streaming a whole collection (list_vectors_stream).
    # ------------------------------------------------------------------

    def _store_many(self, adapter, collection_name, dimension, count=1_100):
        rng = np.random.default_rng(7)
        documents = [
            VectorDocument(
                id=f"many_{i:05d}",
                vector=rng.standard_normal(dimension).astype(np.float32),
                metadata={"index": i, "text": f"row {i}"},
            )
            for i in range(count)
        ]
        for start in range(0, count, 250):  # small requests, whatever the adapter
            adapter.store_vectors(collection_name, documents[start : start + 250])
        return documents

    def test_list_vectors_stream_reads_every_document_in_list_order(
        self, adapter, test_collection_name, test_dimension
    ):
        adapter.initialize()
        adapter.create_collection(test_collection_name, test_dimension)
        documents = self._store_many(adapter, test_collection_name, test_dimension)

        with adapter.list_vectors_stream(
            test_collection_name, include_vectors=True
        ) as stream:
            streamed = list(stream)

        assert [d.id for d in streamed] == self._walk(
            adapter, test_collection_name, limit=100
        )
        assert len(streamed) == len(documents)
        by_id = {d.id: d for d in streamed}
        np.testing.assert_array_almost_equal(
            by_id["many_00042"].vector, documents[42].vector, decimal=5
        )
        assert by_id["many_00042"].metadata == {"index": 42, "text": "row 42"}

    def test_list_vectors_stream_carries_vectors_only_on_request(
        self, adapter, test_collection_name, test_dimension, sample_documents
    ):
        adapter.initialize()
        adapter.create_collection(test_collection_name, test_dimension)
        adapter.store_vectors(test_collection_name, sample_documents)

        with adapter.list_vectors_stream(test_collection_name) as stream:
            light = list(stream)

        assert sorted(d.id for d in light) == sorted(d.id for d in sample_documents)
        assert all(d.vector.size == 0 for d in light)

    def test_list_vectors_stream_of_an_empty_collection(
        self, adapter, test_collection_name, test_dimension
    ):
        adapter.initialize()
        adapter.create_collection(test_collection_name, test_dimension)

        with adapter.list_vectors_stream(test_collection_name) as stream:
            assert list(stream) == []

    def test_leaving_a_list_vectors_stream_early_releases_it(
        self, adapter, test_collection_name, test_dimension
    ):
        adapter.initialize()
        adapter.create_collection(test_collection_name, test_dimension)
        self._store_many(adapter, test_collection_name, test_dimension)

        with adapter.list_vectors_stream(test_collection_name) as stream:
            first = [next(stream) for _ in range(3)]

        assert len({d.id for d in first}) == 3
        with adapter.list_vectors_stream(test_collection_name) as stream:
            assert sum(1 for _ in stream) == 1_100

    def test_integers_in_metadata_keep_their_type_and_value(
        self, adapter, test_collection_name, test_dimension, sample_vectors
    ):
        # JSON values, exact on every adapter and over NATS (no doubles).
        big = 2**60 + 1
        metadata = {
            "index": 3,
            "big": big,
            "nested": {"n": 42, "items": [1, 2.5]},
            "flag": True,
            "none": None,
        }
        adapter.initialize()
        adapter.create_collection(test_collection_name, test_dimension)
        adapter.store_vectors(
            test_collection_name,
            [
                VectorDocument(id="exact", vector=sample_vectors[0], metadata=metadata),
                VectorDocument(
                    id="other", vector=sample_vectors[1], metadata={"index": 4}
                ),
            ],
        )

        def exact(found_metadata):
            assert found_metadata == metadata
            assert type(found_metadata["index"]) is int
            assert type(found_metadata["big"]) is int
            assert type(found_metadata["nested"]["n"]) is int

        exact(adapter.get_vector(test_collection_name, "exact").metadata)
        page = adapter.list_vectors(test_collection_name, limit=10)
        listed = {d.id: d for d in page.documents}
        exact(listed["exact"].metadata)
        with adapter.list_vectors_stream(test_collection_name) as stream:
            streamed = {d.id: d for d in stream}
        exact(streamed["exact"].metadata)

        (hit,) = adapter.search(
            test_collection_name,
            sample_vectors[0],
            k=5,
            filter={"index": 3},
            include_metadata=True,
        )
        assert hit.id == "exact"
        exact(hit.metadata)

        adapter.update_vector(
            test_collection_name, "other", metadata={"index": 5, "big": big}
        )
        updated = adapter.get_vector(test_collection_name, "other")
        assert updated.metadata == {"index": 5, "big": big}
        assert type(updated.metadata["big"]) is int

    # ------------------------------------------------------------------
    # One ``metadata``: no nested payload is written; one written by older code
    # reads back merged into the metadata (#1749).
    # ------------------------------------------------------------------

    def _every_read(self, adapter, collection_name, vector_id, query_vector):
        """The metadata of ``vector_id`` as each read gives it."""
        got = adapter.get_vector(collection_name, vector_id)
        listed = {d.id: d for d in adapter.list_vectors(collection_name).documents}
        with adapter.list_vectors_stream(collection_name) as stream:
            streamed = {d.id: d for d in stream}
        hits = {
            r.id: r
            for r in adapter.search(
                collection_name, query_vector, k=10, include_metadata=True
            )
        }
        return {
            "get_vector": got.metadata,
            "list_vectors": listed[vector_id].metadata,
            "list_vectors_stream": streamed[vector_id].metadata,
            "search": hits[vector_id].metadata,
        }

    def test_metadata_round_trips_as_one_dict(
        self, adapter, test_collection_name, test_dimension, sample_vectors
    ):
        metadata = {"text": "Senior engineer", "source": "cv", "tags": ["a", "b"]}
        adapter.initialize()
        adapter.create_collection(test_collection_name, test_dimension)
        adapter.store_vectors(
            test_collection_name,
            [VectorDocument(id="doc", vector=sample_vectors[0], metadata=metadata)],
        )

        reads = self._every_read(
            adapter, test_collection_name, "doc", sample_vectors[0]
        )

        assert reads == {key: metadata for key in reads}

    def test_a_legacy_nested_payload_reads_back_as_metadata(
        self,
        adapter,
        test_collection_name,
        test_dimension,
        sample_vectors,
        legacy_store,
    ):
        # A point written by older code: its nested payload's keys join the metadata,
        # the root keys winning a clash, and the ``payload`` key itself is gone.
        adapter.initialize()
        adapter.create_collection(test_collection_name, test_dimension)
        legacy_store(
            test_collection_name,
            "old",
            sample_vectors[0],
            {"text": "root text", "category": "cat_0"},
            {"text": "nested text", "body": "chunk body", "count": 7},
        )
        expected = {
            "text": "root text",
            "category": "cat_0",
            "body": "chunk body",
            "count": 7,
        }

        reads = self._every_read(
            adapter, test_collection_name, "old", sample_vectors[0]
        )

        assert reads == {key: expected for key in reads}
        assert type(reads["get_vector"]["count"]) is int
        # A filter finds a key of the nested payload too.
        found = adapter.search(
            test_collection_name, sample_vectors[0], k=10, filter={"body": "chunk body"}
        )
        assert [r.id for r in found] == ["old"]

    def test_an_update_of_a_legacy_point_wins_over_its_nested_payload(
        self,
        adapter,
        test_collection_name,
        test_dimension,
        sample_vectors,
        legacy_store,
    ):
        adapter.initialize()
        adapter.create_collection(test_collection_name, test_dimension)
        legacy_store(
            test_collection_name,
            "old",
            sample_vectors[0],
            {"category": "cat_0"},
            {"text": "nested text"},
        )

        adapter.update_vector(
            test_collection_name, "old", metadata={"category": "cat_0", "text": "new"}
        )

        updated = adapter.get_vector(test_collection_name, "old").metadata
        assert updated == {"category": "cat_0", "text": "new"}

    def test_a_document_made_with_the_deprecated_payload_stores_it_as_metadata(
        self, adapter, test_collection_name, test_dimension, sample_vectors
    ):
        with pytest.warns(DeprecationWarning, match="payload"):
            document = VectorDocument(
                id="doc",
                vector=sample_vectors[0],
                metadata={"text": "root", "a": 1},
                payload={"text": "nested", "b": 2},
            )
        adapter.initialize()
        adapter.create_collection(test_collection_name, test_dimension)
        adapter.store_vectors(test_collection_name, [document])

        reads = self._every_read(
            adapter, test_collection_name, "doc", sample_vectors[0]
        )

        assert reads == {key: {"text": "root", "a": 1, "b": 2} for key in reads}


# ----------------------------------------------------------------------
# The port's merge of a legacy nested payload, and its deprecation path.
# ----------------------------------------------------------------------


def test_merge_legacy_payload_lets_metadata_keys_win():
    assert merge_legacy_payload({"a": 1}, {"a": 2, "b": 3}) == {"a": 1, "b": 3}
    assert merge_legacy_payload(None, {"b": 3}) == {"b": 3}
    assert merge_legacy_payload({"a": 1}, None) == {"a": 1}
    # Not a dict: no legacy payload, but a metadata value of that name.
    assert merge_legacy_payload({}, "raw") == {"payload": "raw"}


def test_metadata_from_stored_flattens_the_nested_payload_and_hides_keys():
    stored = {"text": "root", "_abi_id": "x", "payload": {"text": "old", "n": 1}}
    assert metadata_from_stored(stored, frozenset({"_abi_id"})) == {
        "text": "root",
        "n": 1,
    }
    assert metadata_from_stored(None) == {}
    assert metadata_from_stored({"payload": None, "a": 1}) == {"a": 1}


def test_vector_document_payload_warns_and_merges_into_metadata():
    with pytest.warns(DeprecationWarning, match=r"VectorDocument\(payload=\.\.\.\)"):
        document = VectorDocument(
            id="d", vector=np.zeros(2), metadata={"a": 1}, payload={"a": 2, "b": 3}
        )
    assert document.metadata == {"a": 1, "b": 3}
    assert "payload" not in repr(document)


def test_search_result_payload_warns_and_merges_into_metadata():
    with pytest.warns(DeprecationWarning, match=r"SearchResult\(payload=\.\.\.\)"):
        result = SearchResult(id="r", score=1.0, payload={"b": 3})
    assert result.metadata == {"b": 3}


def test_no_payload_no_warning(recwarn):
    VectorDocument(id="d", vector=np.zeros(2), metadata={"a": 1})
    SearchResult(id="r", score=1.0)
    assert not [w for w in recwarn if issubclass(w.category, DeprecationWarning)]


# ----------------------------------------------------------------------
# The rule every adapter applies when a collection's embedding model is set.
# ----------------------------------------------------------------------


def test_a_model_is_written_when_it_changes_on_an_empty_collection():
    assert must_write_embedding_model("docs", None, "acme/embed-a", size=0) is True
    assert must_write_embedding_model("docs", "acme/embed-a", None, size=0) is True
    assert must_write_embedding_model("docs", "a", "b", size=0) is True


def test_the_same_model_is_never_written_again():
    assert must_write_embedding_model("docs", "a", "a", size=0) is False
    assert must_write_embedding_model("docs", "a", "a", size=12) is False
    assert must_write_embedding_model("docs", None, None, size=12) is False


def test_a_first_model_is_declared_on_a_filled_collection():
    # It says what the vectors already are: nothing changes for them.
    assert must_write_embedding_model("docs", None, "acme/embed-a", size=3) is True


@pytest.mark.parametrize(("current", "wanted"), [("a", "b"), ("a", None)])
def test_a_filled_collection_keeps_its_model(current, wanted):
    with pytest.raises(EmbeddingModelLockedError) as refused:
        must_write_embedding_model("docs", current, wanted, size=3)
    error = refused.value
    assert (error.collection_name, error.current, error.requested) == (
        "docs",
        current,
        wanted,
    )
    assert "docs" in str(error) and "3" in str(error)


@pytest.mark.parametrize("model", ["acme/embed-a", None])
def test_a_model_name_is_none_or_a_non_empty_string(model):
    assert check_embedding_model(model) == model


@pytest.mark.parametrize("model", ["", "   ", 3, " acme ", "a" * 256])
def test_an_invalid_model_name_is_refused(model):
    with pytest.raises(InvalidEmbeddingModelError):
        check_embedding_model(model)

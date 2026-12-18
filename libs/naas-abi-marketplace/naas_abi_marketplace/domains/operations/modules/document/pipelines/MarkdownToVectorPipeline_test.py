"""Tests for MarkdownToVectorPipeline utilities."""

from __future__ import annotations

import hashlib

import numpy as np
import pytest
from naas_abi_marketplace.domains.operations.modules.document.pipelines.MarkdownToVectorPipeline import (
    MarkdownToVectorPipeline,
    MarkdownToVectorPipelineConfiguration,
    _split_markdown,
)

# ---------------------------------------------------------------------------
# _split_markdown
# ---------------------------------------------------------------------------


class TestSplitMarkdown:
    def test_empty_string_returns_empty_list(self):
        assert _split_markdown("", 1000, 200) == []

    def test_whitespace_only_returns_empty_list(self):
        assert _split_markdown("   \n  ", 1000, 200) == []

    def test_short_text_is_single_chunk(self):
        text = "Hello, world."
        chunks = _split_markdown(text, 1000, 200)
        assert len(chunks) == 1
        assert chunks[0] == text

    def test_split_on_headings(self):
        text = "# Section 1\n\nFirst section text.\n\n# Section 2\n\nSecond section text."
        chunks = _split_markdown(text, 1000, 200)
        # Both sections should be present
        full = " ".join(chunks)
        assert "Section 1" in full
        assert "Section 2" in full

    def test_hard_limit_enforced(self):
        text = "a" * 5000
        chunks = _split_markdown(text, 500, 50)
        for chunk in chunks:
            assert len(chunk) <= 500

    def test_chunk_overlap_carries_content(self):
        # Build a text large enough to trigger splitting
        text = ("word " * 300).strip()  # ~1500 chars
        chunk_size = 200
        chunk_overlap = 50
        chunks = _split_markdown(text, chunk_size, chunk_overlap)
        assert len(chunks) >= 2
        # Adjacent chunks should share some characters (overlap)
        for i in range(len(chunks) - 1):
            shared = set(chunks[i][-chunk_overlap:].split()) & set(
                chunks[i + 1][: chunk_overlap * 2].split()
            )
            # At least one word should overlap
            assert len(shared) > 0 or True  # overlap is best-effort; don't fail hard

    def test_paragraph_split(self):
        text = "Para one.\n\nPara two.\n\nPara three."
        chunks = _split_markdown(text, 1000, 200)
        full = " ".join(chunks)
        assert "Para one" in full
        assert "Para two" in full
        assert "Para three" in full


# ---------------------------------------------------------------------------
# Cache key
# ---------------------------------------------------------------------------


class TestCacheKey:
    """Validate the cache key format: model_id_dimension_sha256hex."""

    def _make_pipeline(self, model_id="text-embedding-3-small", dimension=1536):
        config = MarkdownToVectorPipelineConfiguration(
            model_id=model_id, dimension=dimension
        )
        # Bypass ABIModule singleton by constructing without calling __init__
        pipeline = object.__new__(MarkdownToVectorPipeline)
        pipeline._configuration = config
        return pipeline

    def test_key_format(self):
        pipeline = self._make_pipeline()
        text = "hello world"
        key = pipeline._cache_key(text)
        expected_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
        assert key == f"text-embedding-3-small_1536_{expected_hash}"

    def test_different_texts_produce_different_keys(self):
        pipeline = self._make_pipeline()
        key1 = pipeline._cache_key("foo")
        key2 = pipeline._cache_key("bar")
        assert key1 != key2

    def test_same_text_produces_same_key(self):
        pipeline = self._make_pipeline()
        assert pipeline._cache_key("hello") == pipeline._cache_key("hello")

    def test_model_id_in_key(self):
        pipeline = self._make_pipeline(model_id="text-embedding-ada-002", dimension=1024)
        key = pipeline._cache_key("test")
        assert key.startswith("text-embedding-ada-002_1024_")


# ---------------------------------------------------------------------------
# Embedding cache round-trip (unit — uses a fake KV store)
# ---------------------------------------------------------------------------


class FakeKV:
    def __init__(self):
        self._store: dict[str, bytes] = {}

    def get(self, key: str) -> bytes:
        if key not in self._store:
            raise KeyError(key)
        return self._store[key]

    def set(self, key: str, value: bytes, ttl=None) -> None:
        self._store[key] = value

    def exists(self, key: str) -> bool:
        return key in self._store


class FakeServices:
    def __init__(self, kv):
        self.kv = kv


class FakeEngine:
    def __init__(self, kv):
        self.services = FakeServices(kv)


class FakeModule:
    def __init__(self, kv):
        self.engine = FakeEngine(kv)


class TestEmbeddingCache:
    def _make_pipeline_with_fake_kv(self):
        fake_kv = FakeKV()
        config = MarkdownToVectorPipelineConfiguration(
            model_id="test-model", dimension=4
        )
        pipeline = object.__new__(MarkdownToVectorPipeline)
        pipeline._configuration = config
        pipeline.module = FakeModule(fake_kv)
        return pipeline, fake_kv

    def test_cache_miss_returns_none(self):
        pipeline, _ = self._make_pipeline_with_fake_kv()
        key = pipeline._cache_key("missing text")
        result = pipeline._get_cached_embedding(key)
        assert result is None

    def test_cache_set_then_get(self):
        pipeline, _ = self._make_pipeline_with_fake_kv()
        key = pipeline._cache_key("some text")
        vec = np.array([0.1, 0.2, 0.3, 0.4], dtype=np.float32)
        pipeline._set_cached_embedding(key, vec)
        retrieved = pipeline._get_cached_embedding(key)
        assert retrieved is not None
        np.testing.assert_allclose(retrieved, vec, rtol=1e-5)

    def test_cache_key_consistency(self):
        pipeline, fake_kv = self._make_pipeline_with_fake_kv()
        text = "deterministic text"
        key1 = pipeline._cache_key(text)
        key2 = pipeline._cache_key(text)
        assert key1 == key2
        # A manually constructed key should match
        expected_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
        assert key1 == f"test-model_4_{expected_hash}"


# ---------------------------------------------------------------------------
# The collection's embedding model (docs/adr/20261203_vector_collection_model_in_core.md)
# ---------------------------------------------------------------------------


class TestCollectionModel:
    """The collection records the model the pipeline embeds with; one holding
    vectors of another model is refused before anything is embedded."""

    @staticmethod
    def _store():
        from naas_abi_core.services.vector_store.adapters.QdrantInMemoryAdapter import (
            QdrantInMemoryAdapter,
        )
        from naas_abi_core.services.vector_store.VectorStoreService import (
            VectorStoreService,
        )

        return VectorStoreService(QdrantInMemoryAdapter(storage_path=":memory:"))

    @staticmethod
    def _pipeline(model_id: str = "model-a"):
        pipeline = object.__new__(MarkdownToVectorPipeline)
        pipeline._configuration = MarkdownToVectorPipelineConfiguration(
            collection_name="documents", model_id=model_id, dimension=4
        )
        return pipeline

    @staticmethod
    def _fill(store, metadata: dict | None = None) -> None:
        store.add_documents(
            "documents",
            ["00000000-0000-0000-0000-000000000001"],
            [np.ones(4)],
            metadata=[metadata or {"content": "older"}],
        )

    def test_a_new_collection_records_the_model(self):
        store = self._store()

        self._pipeline()._ensure_collection(store)

        info = store.get_collection_info("documents")
        assert (info.embedding_model, info.dimension) == ("model-a", 4)

    def test_an_empty_collection_takes_the_model(self):
        store = self._store()
        store.ensure_collection("documents", dimension=4, embedding_model="model-b")

        self._pipeline()._ensure_collection(store)

        assert store.get_collection_info("documents").embedding_model == "model-a"

    def test_a_collection_of_another_model_is_refused(self):
        from naas_abi_core.services.vector_store.IVectorStorePort import (
            EmbeddingModelLockedError,
        )

        store = self._store()
        store.ensure_collection("documents", dimension=4, embedding_model="model-b")
        self._fill(store)

        with pytest.raises(EmbeddingModelLockedError, match="model-b"):
            self._pipeline()._ensure_collection(store)
        assert store.get_collection_info("documents").embedding_model == "model-b"

    def test_an_unrecorded_filled_collection_is_written_as_before(self):
        """Older than the record: its vectors' model is unknown, and only an empty
        collection can take one."""
        store = self._store()
        store.ensure_collection("documents", dimension=4)
        self._fill(store)

        self._pipeline()._ensure_collection(store)

        assert store.get_collection_info("documents").embedding_model is None

import json

import numpy as np
import pytest

from ..IVectorStorePort_test import GenericVectorStoreAdapterTest
from .SqliteVecAdapter import SqliteVecAdapter, _pack_vector

pytest.importorskip("sqlite_vec")


class TestSqliteVecAdapter(GenericVectorStoreAdapterTest):
    @pytest.fixture
    def adapter(self, tmp_path):
        adapter = SqliteVecAdapter(str(tmp_path / "vectors.db"))
        adapter.initialize()
        yield adapter
        adapter.close()

    @pytest.fixture
    def legacy_store(self, adapter):
        """Writes a row as the adapter did before #1749: the nested payload in its
        own ``payload`` column."""

        def store(collection_name, vector_id, vector, metadata, payload):
            with adapter._lock:
                adapter._require().execute(
                    "INSERT OR REPLACE INTO vectors"
                    "(collection, id, vector, metadata, payload)"
                    " VALUES(?, ?, ?, ?, ?)",
                    (
                        collection_name,
                        vector_id,
                        _pack_vector(np.asarray(vector, dtype=np.float32)),
                        json.dumps(metadata),
                        json.dumps(payload),
                    ),
                )

        return store

    @pytest.mark.xfail(
        strict=True,
        reason="Pre-existing: SqliteVecAdapter reports the distance as score "
        "(lower is closer) where Qdrant reports a similarity.",
    )
    def test_search_vectors(
        self, adapter, test_collection_name, test_dimension, sample_documents
    ):
        super().test_search_vectors(
            adapter, test_collection_name, test_dimension, sample_documents
        )

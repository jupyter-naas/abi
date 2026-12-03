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


def test_the_model_is_kept_in_its_own_table_and_survives_a_reopen(tmp_path):
    path = str(tmp_path / "vectors.db")
    adapter = SqliteVecAdapter(path)
    adapter.initialize()
    adapter.create_collection("docs", 4, embedding_model="acme/embed-a")
    rows = adapter._require().execute("SELECT * FROM collection_models").fetchall()
    assert [tuple(row) for row in rows] == [("docs", "acme/embed-a")]
    adapter.close()

    reopened = SqliteVecAdapter(path)
    reopened.initialize()
    assert reopened.get_collection_info("docs").embedding_model == "acme/embed-a"
    reopened.delete_collection("docs")
    rows = reopened._require().execute("SELECT * FROM collection_models").fetchall()
    assert rows == []
    reopened.close()


def test_a_store_made_before_collection_models_reads_none(tmp_path):
    import sqlite3

    path = str(tmp_path / "old.db")
    with sqlite3.connect(path) as conn:
        conn.executescript(
            "CREATE TABLE collections (name TEXT PRIMARY KEY, dimension INTEGER"
            " NOT NULL, distance_metric TEXT NOT NULL DEFAULT 'cosine');"
            "INSERT INTO collections VALUES ('docs', 4, 'cosine');"
        )
    adapter = SqliteVecAdapter(path)
    adapter.initialize()
    assert adapter.get_collection_info("docs").embedding_model is None
    adapter.close()

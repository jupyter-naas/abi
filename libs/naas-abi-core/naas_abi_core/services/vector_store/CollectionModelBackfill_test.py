import logging
from typing import Any

import numpy as np
import pytest

from naas_abi_core.engine.call_context import (
    current_call_context,
    use_call_context,
    user,
)
from naas_abi_core.services.vector_store.adapters.QdrantInMemoryAdapter import (
    QdrantInMemoryAdapter,
)
from naas_abi_core.services.vector_store.CollectionModelBackfill import (
    backfill_collection_models,
    start_collection_model_backfill,
)
from naas_abi_core.services.vector_store.IVectorStorePort import CollectionInfo
from naas_abi_core.services.vector_store.VectorStoreService import VectorStoreService

DIMENSION = 4


@pytest.fixture
def store():
    service = VectorStoreService(QdrantInMemoryAdapter())
    yield service
    service.close()


def _fill(
    store: VectorStoreService,
    name: str,
    metadata: list[dict[str, Any]],
    *,
    dimension: int = DIMENSION,
    embedding_model: str | None = None,
) -> None:
    store.create_collection(name, dimension, embedding_model=embedding_model)
    if not metadata:
        return
    rng = np.random.default_rng(1)
    store.add_documents(
        name,
        [f"{name}-{i}" for i in range(len(metadata))],
        [rng.standard_normal(dimension).astype(np.float32) for _ in metadata],
        metadata,
    )


def _model(store: VectorStoreService, name: str) -> str | None:
    return store.get_collection_info(name).embedding_model


def test_records_the_model_the_first_vector_records(store, caplog):
    _fill(
        store,
        "docs",
        [{"embedding_model": "acme/embed-a", "embedding_dimension": DIMENSION}] * 3,
    )

    with caplog.at_level(logging.INFO):
        report = backfill_collection_models(store)

    assert _model(store, "docs") == "acme/embed-a"
    assert report.recorded == {"docs": "acme/embed-a"}
    assert report.skipped == {} and report.failed == {}
    assert "docs" in caplog.text and "acme/embed-a" in caplog.text


def test_a_vector_without_its_dimension_is_enough(store):
    _fill(store, "docs", [{"embedding_model": "acme/embed-a"}])

    backfill_collection_models(store)

    assert _model(store, "docs") == "acme/embed-a"


def test_a_collection_that_records_a_model_keeps_it(store):
    _fill(
        store,
        "docs",
        [{"embedding_model": "acme/embed-b"}],
        embedding_model="acme/embed-a",
    )

    report = backfill_collection_models(store)

    assert _model(store, "docs") == "acme/embed-a"
    assert report.kept == ["docs"]
    assert report.recorded == {}


def test_a_dimension_other_than_the_collections_is_skipped_and_reported(store, caplog):
    _fill(
        store, "docs", [{"embedding_model": "acme/embed-a", "embedding_dimension": 8}]
    )

    with caplog.at_level(logging.INFO):
        report = backfill_collection_models(store)

    assert _model(store, "docs") is None
    assert "dimension" in report.skipped["docs"]
    assert "docs" in caplog.text and "dimension" in caplog.text


def test_a_first_vector_without_a_model_is_skipped_and_reported(store, caplog):
    _fill(store, "docs", [{"text": "no model here"}])

    with caplog.at_level(logging.INFO):
        report = backfill_collection_models(store)

    assert _model(store, "docs") is None
    assert "no embedding model" in report.skipped["docs"]
    assert "docs" in caplog.text


def test_sampled_vectors_that_disagree_are_skipped(store, caplog):
    _fill(
        store,
        "mixed",
        [{"embedding_model": "acme/embed-a"}, {"embedding_model": "acme/embed-b"}],
    )
    _fill(
        store,
        "partly",
        [{"embedding_model": "acme/embed-a"}, {"text": "no model here"}],
    )

    with caplog.at_level(logging.INFO):
        report = backfill_collection_models(store)

    assert _model(store, "mixed") is None and _model(store, "partly") is None
    assert "acme/embed-b" in report.skipped["mixed"]
    assert set(report.skipped) == {"mixed", "partly"}
    assert "mixed" in caplog.text


def test_an_empty_collection_is_left_as_it_is(store):
    _fill(store, "empty", [])

    report = backfill_collection_models(store)

    assert _model(store, "empty") is None
    assert report.empty == ["empty"]
    assert report.recorded == {} and report.skipped == {}


def test_an_empty_store_has_nothing_to_do(store):
    report = backfill_collection_models(store)

    assert (report.recorded, report.skipped, report.failed) == ({}, {}, {})
    assert report.kept == [] and report.empty == []


def test_running_it_again_changes_nothing(store):
    _fill(store, "docs", [{"embedding_model": "acme/embed-a"}])
    _fill(store, "bare", [{"text": "no model here"}])
    first = backfill_collection_models(store)

    again = backfill_collection_models(store)

    assert first.recorded == {"docs": "acme/embed-a"}
    assert again.recorded == {}
    assert again.kept == ["docs"]
    assert set(again.skipped) == {"bare"}
    assert _model(store, "docs") == "acme/embed-a"


def test_a_failing_collection_does_not_stop_the_others(store, caplog):
    _fill(store, "broken", [{"embedding_model": "acme/embed-a"}])
    _fill(store, "docs", [{"embedding_model": "acme/embed-a"}])
    real = store.get_collection_info

    def get_collection_info(name: str) -> CollectionInfo:
        if name == "broken":
            raise RuntimeError("backend down")
        return real(name)

    store.get_collection_info = get_collection_info  # type: ignore[method-assign]

    with caplog.at_level(logging.INFO):
        report = backfill_collection_models(store)

    assert "backend down" in report.failed["broken"]
    assert report.recorded == {"docs": "acme/embed-a"}
    assert "broken" in caplog.text


def test_it_runs_as_the_engine_not_as_its_caller(store):
    _fill(store, "docs", [{"embedding_model": "acme/embed-a"}])
    seen = []
    real = store.set_collection_embedding_model

    def set_model(name: str, model: str | None) -> None:
        seen.append(current_call_context().principal)
        real(name, model)

    store.set_collection_embedding_model = set_model  # type: ignore[method-assign]

    with use_call_context(current_call_context().__class__(principal=user("u1"))):
        backfill_collection_models(store)

    assert [(p.kind, p.name) for p in seen] == [("service_account", "engine")]


def test_started_in_the_background_as_the_engine(store):
    _fill(store, "docs", [{"embedding_model": "acme/embed-a"}])

    with use_call_context(current_call_context().__class__(principal=user("u1"))):
        thread = start_collection_model_backfill(store)

    assert thread is not None
    thread.join(timeout=30)
    assert not thread.is_alive()
    assert _model(store, "docs") == "acme/embed-a"


def test_not_started_where_the_store_is_another_engines():
    from naas_abi_core.services.vector_store.adapters.secondary.VectorStoreSecondaryAdapterNATSClient import (
        VectorStoreSecondaryAdapterNATSClient,
    )

    adapter = VectorStoreSecondaryAdapterNATSClient.__new__(
        VectorStoreSecondaryAdapterNATSClient
    )

    assert start_collection_model_backfill(VectorStoreService(adapter)) is None

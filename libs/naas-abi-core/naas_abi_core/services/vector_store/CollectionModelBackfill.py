"""Backfill of the collections' embedding model from their vectors (#1770).

Collections made before the model became an attribute of the collection record none,
while their vectors record it, by convention, in ``metadata.embedding_model`` (and
``metadata.embedding_dimension``). This records it on the collection through the
normal setter: declaring a first model on a filled collection is allowed
(``must_write_embedding_model``).

Per collection without a model, it reads a first page of vectors (``SAMPLE_SIZE``):
the first one gives the model; it is recorded when every sampled vector records the
same one and no recorded dimension differs from the collection's. Otherwise the
collection is skipped and logged, and keeps no model: a wrong model searches wrong
without any error, none only leaves the choice to someone who knows.

It runs as the engine's service account, whoever calls it. The engine that owns the
store starts it in the background when it boots (``start_collection_model_backfill``):
idempotent, a collection that records a model is never touched again, and an empty
store has nothing to do (docs/adr/20261203_vector_collection_model_in_core.md).
"""

from __future__ import annotations

import logging
import sys
import threading
from dataclasses import dataclass, field
from typing import Any

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.enforcement import ENGINE
from naas_abi_core.services.vector_store.IVectorStorePort import (
    EMBEDDING_MODEL_KEY,
)
from naas_abi_core.services.vector_store.VectorStoreService import VectorStoreService

logger = logging.getLogger(__name__)

# The vectors read per collection: the first page, enough to see a mix of models
# written in turns, never a scan of the collection.
SAMPLE_SIZE = 100
EMBEDDING_DIMENSION_KEY = "embedding_dimension"


@dataclass
class BackfillReport:
    """What a run did, per collection: ``recorded`` (the model it recorded),
    ``kept`` (it already recorded one), ``empty`` (no vector to read), ``skipped``
    and ``failed`` (why)."""

    recorded: dict[str, str] = field(default_factory=dict)
    kept: list[str] = field(default_factory=list)
    empty: list[str] = field(default_factory=list)
    skipped: dict[str, str] = field(default_factory=dict)
    failed: dict[str, str] = field(default_factory=dict)


def _model_of(metadata: dict[str, Any] | None) -> str | None:
    model = (metadata or {}).get(EMBEDDING_MODEL_KEY)
    return model.strip() if isinstance(model, str) and model.strip() else None


def _model_from(
    metadatas: list[dict[str, Any]], dimension: int | None
) -> tuple[str | None, str | None]:
    """The model the sampled vectors record, else why there is none to record."""
    model = _model_of(metadatas[0])
    if model is None:
        return None, "no embedding model on the first vector"
    models = {_model_of(metadata) for metadata in metadatas}
    if len(models) > 1:
        named = sorted(m for m in models if m is not None)
        unnamed = " and vectors without one" if None in models else ""
        return None, (
            f"the first {len(metadatas)} vectors disagree: {', '.join(named)}{unnamed}"
        )
    for metadata in metadatas:
        recorded = (metadata or {}).get(EMBEDDING_DIMENSION_KEY)
        if recorded is None or dimension is None:
            continue
        if isinstance(recorded, bool) or recorded != dimension:
            return None, (
                f"a vector records dimension {recorded!r}, the collection "
                f"has {dimension}"
            )
    return model, None


def _backfill_one(
    store: VectorStoreService, name: str, sample: int, report: BackfillReport
) -> None:
    info = store.get_collection_info(name)
    if info.embedding_model is not None:
        report.kept.append(name)
        return
    page = store.list_vectors(name, limit=sample)
    if not page.documents:
        report.empty.append(name)
        logger.debug(f"Embedding model backfill: {name} is empty, nothing to read")
        return
    model, reason = _model_from(
        [document.metadata or {} for document in page.documents], info.dimension
    )
    if model is None:
        report.skipped[name] = reason or "no model"
        logger.info(f"Embedding model backfill: skipped {name}: {reason}")
        return
    store.set_collection_embedding_model(name, model)
    report.recorded[name] = model
    logger.info(f"Embedding model backfill: {name} records {model!r}")


def backfill_collection_models(
    store: VectorStoreService, *, sample: int = SAMPLE_SIZE
) -> BackfillReport:
    """Record on each collection without a model the one its vectors record, as the
    engine's service account. A collection that fails is reported, the others go on."""
    report = BackfillReport()
    with as_service_account(ENGINE):
        for name in store.list_collections():
            try:
                _backfill_one(store, name, sample, report)
            except Exception as exc:  # noqa: BLE001 - one collection, not the run
                report.failed[name] = f"{type(exc).__name__}: {exc}"
                logger.warning(f"Embedding model backfill: {name} failed: {exc!r}")
    if report.recorded or report.skipped or report.failed:
        logger.info(
            f"Embedding model backfill: {len(report.recorded)} recorded, "
            f"{len(report.kept)} already recorded, {len(report.empty)} empty, "
            f"{len(report.skipped)} skipped, {len(report.failed)} failed"
        )
    return report


# The NATS client adapter's module. Never imported here: an engine without NATS must
# not load it, and an adapter of that class exists only once its module is loaded.
_NATS_CLIENT_MODULE = (
    "naas_abi_core.services.vector_store.adapters.secondary."
    "VectorStoreSecondaryAdapterNATSClient"
)


def _owned_here(store: VectorStoreService) -> bool:
    """Whether ``store`` reaches its backend itself, not through another engine."""
    module = sys.modules.get(_NATS_CLIENT_MODULE)
    client = getattr(module, "VectorStoreSecondaryAdapterNATSClient", None)
    return client is None or not isinstance(store.adapter, client)


def start_collection_model_backfill(
    store: VectorStoreService,
) -> threading.Thread | None:
    """Run ``backfill_collection_models`` in a daemon thread, so that boot never
    waits on the store nor fails with it; None when ``store`` is another engine's
    (a NATS client: that engine backfills its own)."""
    if not _owned_here(store):
        return None

    def run() -> None:
        try:
            backfill_collection_models(store)
        except Exception as exc:  # noqa: BLE001 - never more than a log line
            logger.warning(f"Embedding model backfill did not run: {exc!r}")

    thread = threading.Thread(
        target=run, name="vector-store-model-backfill", daemon=True
    )
    thread.start()
    return thread

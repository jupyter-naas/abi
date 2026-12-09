"""DocumentService's domain events (#1868), mirroring the vector store's: a
change publishes its event once it succeeded, a refusal nothing, a store
failure ``DocumentStoreError``. Never a document's data. The core's own
namespaces (the activity log's, the engine's agent memory) publish nothing:
the activity log stores through this service, and recording its writes would
turn every logged request into a second record."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from naas_abi_core.services.activity_log.adapters.secondary.ActivityLogDocumentAdapter import (
    NAMESPACE as ACTIVITY_LOG_NAMESPACE,
)
from naas_abi_core.services.agent.DocumentCheckpointSaver import (
    ENGINE_MEMORY_NAMESPACE,
)
from naas_abi_core.services.document.DocumentPort import (
    CollectionSpec,
    Document,
    DocumentStorageError,
    DocumentWrite,
    IDocumentAdapter,
    VersionConflict,
)
from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_core.services.document.ontologies.modules.DocumentEventOntology import (
    CollectionDropped,
    CollectionEnsured,
    DocumentsDeleted,
    DocumentsPut,
    DocumentStoreError,
)
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError


class _Events:
    def __init__(self) -> None:
        self.published: list = []

    def emit(self, event) -> None:
        self.published.append(event)


def _wired(namespace: str = "my.module") -> tuple[DocumentService, Mock, _Events]:
    adapter = Mock(spec=IDocumentAdapter)
    adapter.put.return_value = Mock(spec=Document)
    adapter.put_batch.side_effect = lambda namespace, writes: [1] * len(writes)
    service = DocumentService(adapter, namespace=namespace)
    events = _Events()
    service.set_services(SimpleNamespace(events_available=lambda: True, events=events))  # type: ignore[arg-type]
    return service, adapter, events


def _refusing(service: DocumentService) -> None:
    guard = Mock(wraps=service._guard)
    for method in ("require", "require_all", "create"):
        getattr(guard, method).side_effect = PermissionDeniedError("document:X", "x")
    service._guard = guard


def test_ensure_collection_publishes_collection_ensured() -> None:
    service, _, events = _wired()

    service.ensure_collection(CollectionSpec(name="records"))

    (event,) = events.published
    assert isinstance(event, CollectionEnsured)
    assert (event.namespace, event.collection_name) == ("my.module", "records")


def test_drop_collection_publishes_collection_dropped() -> None:
    service, _, events = _wired()

    service.drop_collection("records")

    (event,) = events.published
    assert isinstance(event, CollectionDropped)
    assert (event.namespace, event.collection_name) == ("my.module", "records")


def test_put_publishes_documents_put_without_the_data() -> None:
    service, _, events = _wired()

    service.put("records", "r1", {"secret": "do not record"})

    (event,) = events.published
    assert isinstance(event, DocumentsPut)
    assert (event.namespace, event.collection_name) == ("my.module", "records")
    assert (event.document_count, event.document_id) == (1, "r1")
    assert "do not record" not in str(event.model_dump())


def test_put_batch_publishes_one_documents_put_per_collection() -> None:
    service, _, events = _wired()

    service.put_batch(
        [
            DocumentWrite("a", "1", {"n": 1}),
            DocumentWrite("b", "2", {"n": 2}),
            DocumentWrite("a", "3", {"n": 3}),
        ]
    )

    assert all(isinstance(e, DocumentsPut) for e in events.published)
    assert [
        (e.collection_name, e.document_count, e.document_id) for e in events.published
    ] == [("a", 2, None), ("b", 1, "2")]


def test_delete_publishes_documents_deleted() -> None:
    service, _, events = _wired()

    service.delete("records", "r1")

    (event,) = events.published
    assert isinstance(event, DocumentsDeleted)
    assert (event.collection_name, event.document_count, event.document_id) == (
        "records",
        1,
        "r1",
    )


@pytest.mark.parametrize(
    "call",
    [
        lambda s: s.ensure_collection(CollectionSpec(name="records")),
        lambda s: s.drop_collection("records"),
        lambda s: s.put("records", "r1", {"n": 1}),
        lambda s: s.put_batch([DocumentWrite("records", "r1", {"n": 1})]),
        lambda s: s.delete("records", "r1"),
    ],
)
def test_refused_change_publishes_nothing(call) -> None:
    service, _, events = _wired()
    _refusing(service)

    with pytest.raises(PermissionDeniedError):
        call(service)

    assert events.published == []


@pytest.mark.parametrize(
    ("operation", "call"),
    [
        (
            "ensure_collection",
            lambda s: s.ensure_collection(CollectionSpec(name="records")),
        ),
        ("drop_collection", lambda s: s.drop_collection("records")),
        ("put", lambda s: s.put("records", "r1", {"n": 1})),
        ("put_batch", lambda s: s.put_batch([DocumentWrite("records", "r1", {})])),
        ("delete", lambda s: s.delete("records", "r1")),
    ],
)
def test_store_failure_publishes_document_store_error_and_reraises(
    operation: str, call
) -> None:
    service, adapter, events = _wired()
    adapter.put_batch.side_effect = None
    getattr(adapter, operation).side_effect = DocumentStorageError("disk full: n=1")

    with pytest.raises(DocumentStorageError):
        call(service)

    (event,) = events.published
    assert isinstance(event, DocumentStoreError)
    assert (event.namespace, event.collection_name) == ("my.module", "records")
    assert event.operation == operation
    assert event.error_type == "DocumentStorageError"
    # The message may quote document data: it is never recorded.
    assert "disk full" not in str(event.model_dump())


def test_a_conditional_write_that_does_not_hold_is_no_store_error() -> None:
    """A compare-and-swap that loses is an answer, not a failure of the store."""
    service, adapter, events = _wired()
    adapter.put.side_effect = VersionConflict("stale")

    with pytest.raises(VersionConflict):
        service.put("records", "r1", {"n": 1}, if_version=3)

    assert events.published == []


@pytest.mark.parametrize("namespace", [ACTIVITY_LOG_NAMESPACE, ENGINE_MEMORY_NAMESPACE])
def test_the_cores_own_namespaces_publish_nothing(namespace: str) -> None:
    """The loop guard: the activity log (and the engine's agent memory) store
    through this service; their writes are never events."""
    service, adapter, events = _wired(namespace)

    service.ensure_collection(CollectionSpec(name="events"))
    service.put("events", "e1", {"n": 1})
    service.put_batch([DocumentWrite("events", "e2", {"n": 2})])
    service.delete("events", "e1")
    service.drop_collection("events")
    adapter.put.side_effect = DocumentStorageError("down")
    with pytest.raises(DocumentStorageError):
        service.put("events", "e3", {"n": 3})

    assert events.published == []

    other, _, other_events = _wired("my.module")
    other.put("events", "e1", {"n": 1})
    assert len(other_events.published) == 1


def test_engine_root_views_publish_through_the_engines_services() -> None:
    adapter = Mock(spec=IDocumentAdapter)
    root = DocumentService._for_engine(adapter)
    events = _Events()
    root.set_services(SimpleNamespace(events_available=lambda: True, events=events))  # type: ignore[arg-type]

    root.for_namespace("my.module").put("records", "r1", {"n": 1})
    root.for_namespace(ACTIVITY_LOG_NAMESPACE).put("events", "e1", {"n": 1})

    assert [(e.namespace, e.collection_name) for e in events.published] == [
        ("my.module", "records")
    ]


def test_publication_failure_never_fails_the_change() -> None:
    adapter = Mock(spec=IDocumentAdapter)
    service = DocumentService(adapter, namespace="my.module")
    events = Mock()
    events.emit.side_effect = RuntimeError("event store down")
    service.set_services(SimpleNamespace(events_available=lambda: True, events=events))  # type: ignore[arg-type]

    service.put("records", "r1", {"n": 1})
    service.delete("records", "r1")
    adapter.delete.assert_called_once()


def test_unwired_or_without_event_log_publishes_nothing() -> None:
    adapter = Mock(spec=IDocumentAdapter)
    DocumentService(adapter, namespace="my.module").put("records", "r1", {"n": 1})

    service = DocumentService(adapter, namespace="my.module")
    events = Mock()
    service.set_services(SimpleNamespace(events_available=lambda: False, events=events))  # type: ignore[arg-type]
    service.put("records", "r1", {"n": 1})
    events.emit.assert_not_called()

"""DatasetService's domain events (#1868): a change publishes its event once it
succeeded, a refusal publishes nothing, an adapter failure ``DatasetError``.
Metadata only: never the rows."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from naas_abi_core.services.dataset.DatasetPort import (
    ColumnSpec,
    DatasetInfo,
    DatasetSpec,
    IDatasetPort,
    QueryResult,
)
from naas_abi_core.services.dataset.DatasetService import DatasetService
from naas_abi_core.services.dataset.ontologies.classes.ontology_naas_ai.abi.dataset.DatasetCreated import (
    DatasetCreated,
)
from naas_abi_core.services.dataset.ontologies.classes.ontology_naas_ai.abi.dataset.DatasetDropped import (
    DatasetDropped,
)
from naas_abi_core.services.dataset.ontologies.classes.ontology_naas_ai.abi.dataset.DatasetError import (
    DatasetError,
)
from naas_abi_core.services.dataset.ontologies.classes.ontology_naas_ai.abi.dataset.DatasetMaintained import (
    DatasetMaintained,
)
from naas_abi_core.services.dataset.ontologies.classes.ontology_naas_ai.abi.dataset.DatasetWritten import (
    DatasetWritten,
)
from naas_abi_core.services.event.adapters.secondary.EventSQLiteAdapter import (
    EventSQLiteAdapter,
)
from naas_abi_core.services.event.EventService import EventService
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError

COLUMNS = (ColumnSpec(name="id", type="integer"),)


def _info(snapshot_id: int = 7) -> DatasetInfo:
    return DatasetInfo(
        name="orders",
        namespace="sales",
        columns=COLUMNS,
        partitions=(),
        primary_key=(),
        snapshot_id=snapshot_id,
        location="memory",
    )


class _Events:
    def __init__(self) -> None:
        self.published: list = []

    def emit(self, event) -> None:
        self.published.append(event)


def _wired() -> tuple[DatasetService, Mock, _Events]:
    adapter = Mock(spec=IDatasetPort)
    adapter.create.return_value = _info(1)
    adapter.write.return_value = _info(7)
    adapter.flush.return_value = QueryResult(columns=[], rows=[])
    adapter.compact.return_value = QueryResult(columns=[], rows=[])
    service = DatasetService(adapter)
    events = _Events()
    service.set_services(SimpleNamespace(events_available=lambda: True, events=events))  # type: ignore[arg-type]
    return service, adapter, events


def _refusing(service: DatasetService) -> None:
    guard = Mock(wraps=service._guard)
    guard.require.side_effect = PermissionDeniedError("dataset:Write", "x")
    guard.create.side_effect = PermissionDeniedError("dataset:Create", "x")
    service._guard = guard


def test_create_publishes_dataset_created_after_commit() -> None:
    service, _, events = _wired()

    service.create(DatasetSpec(name="orders", namespace="sales", columns=COLUMNS))

    (event,) = events.published
    assert isinstance(event, DatasetCreated)
    assert (event.dataset_name, event.namespace, event.snapshot_id) == (
        "orders",
        "sales",
        1,
    )


def test_create_lost_placement_race_publishes_nothing() -> None:
    service, adapter, events = _wired()
    guard = Mock(wraps=service._guard)

    def losing_commit(*args, **kwargs):
        def commit() -> None:
            raise PermissionDeniedError("dataset:Create", "x")

        return commit

    guard.create.side_effect = losing_commit
    service._guard = guard

    with pytest.raises(PermissionDeniedError):
        service.create(DatasetSpec(name="orders", namespace="sales", columns=COLUMNS))

    adapter.drop.assert_called_once()
    assert events.published == []


def test_write_publishes_dataset_written_with_count_mode_and_snapshot() -> None:
    service, _, events = _wired()

    service.write("orders", [{"id": 1}, {"id": 2}], namespace="sales", mode="replace")

    (event,) = events.published
    assert isinstance(event, DatasetWritten)
    assert event.dataset_name == "orders"
    assert event.namespace == "sales"
    assert event.write_mode == "replace"
    assert event.row_count == 2
    assert event.snapshot_id == 7
    assert event.streamed is False
    # Metadata only: no row value travels in the event.
    assert "id" not in event.model_dump(exclude_none=True).values()


def test_write_stream_counts_the_rows_it_streams() -> None:
    service, adapter, events = _wired()

    def consume(name, rows, **kwargs):
        assert [row["id"] for row in rows] == [1, 2, 3]
        return _info(9)

    adapter.write_stream.side_effect = consume

    service.write_stream(
        "orders", iter([{"id": 1}, {"id": 2}, {"id": 3}]), namespace="sales"
    )

    (event,) = events.published
    assert isinstance(event, DatasetWritten)
    assert (event.row_count, event.snapshot_id, event.streamed) == (3, 9, True)
    assert event.write_mode == "append"


@pytest.mark.parametrize("operation", ["flush", "compact"])
def test_maintenance_publishes_dataset_maintained(operation: str) -> None:
    service, _, events = _wired()

    getattr(service, operation)("orders", namespace="sales")

    (event,) = events.published
    assert isinstance(event, DatasetMaintained)
    assert (event.dataset_name, event.namespace, event.operation) == (
        "orders",
        "sales",
        operation,
    )


def test_drop_publishes_dataset_dropped() -> None:
    service, _, events = _wired()

    service.drop("orders", namespace="sales")

    (event,) = events.published
    assert isinstance(event, DatasetDropped)
    assert (event.dataset_name, event.namespace) == ("orders", "sales")


@pytest.mark.parametrize(
    "call",
    [
        lambda s: s.create(
            DatasetSpec(name="orders", namespace="sales", columns=COLUMNS)
        ),
        lambda s: s.write("orders", [{"id": 1}], namespace="sales"),
        lambda s: s.write_stream("orders", iter([{"id": 1}]), namespace="sales"),
        lambda s: s.flush("orders", namespace="sales"),
        lambda s: s.compact("orders", namespace="sales"),
        lambda s: s.drop("orders", namespace="sales"),
    ],
)
def test_refused_change_publishes_nothing(call) -> None:
    service, adapter, events = _wired()
    _refusing(service)

    with pytest.raises(PermissionDeniedError):
        call(service)

    assert events.published == []
    adapter.write.assert_not_called()
    adapter.drop.assert_not_called()


@pytest.mark.parametrize(
    ("operation", "call"),
    [
        (
            "create",
            lambda s: s.create(
                DatasetSpec(name="orders", namespace="sales", columns=COLUMNS)
            ),
        ),
        ("write", lambda s: s.write("orders", [{"id": 1}], namespace="sales")),
        (
            "write_stream",
            lambda s: s.write_stream("orders", iter([{"id": 1}]), namespace="sales"),
        ),
        ("flush", lambda s: s.flush("orders", namespace="sales")),
        ("compact", lambda s: s.compact("orders", namespace="sales")),
        ("drop", lambda s: s.drop("orders", namespace="sales")),
    ],
)
def test_adapter_failure_publishes_dataset_error_and_reraises(
    operation: str, call
) -> None:
    service, adapter, events = _wired()
    getattr(adapter, operation).side_effect = OSError("secret row value 42")

    with pytest.raises(OSError):
        call(service)

    (event,) = events.published
    assert isinstance(event, DatasetError)
    assert (event.dataset_name, event.namespace) == ("orders", "sales")
    assert event.operation == operation
    assert event.error_type == "OSError"
    # The message may quote row values: it is never recorded.
    assert "secret row value" not in str(event.model_dump())


def test_publication_failure_never_fails_the_change() -> None:
    service, _, _ = _wired()
    events = Mock()
    events.emit.side_effect = RuntimeError("event store down")
    service.set_services(SimpleNamespace(events_available=lambda: True, events=events))  # type: ignore[arg-type]

    assert service.write("orders", [{"id": 1}], namespace="sales").snapshot_id == 7
    service.drop("orders", namespace="sales")


def test_unwired_or_without_event_log_publishes_nothing() -> None:
    adapter = Mock(spec=IDatasetPort)
    adapter.write.return_value = _info()
    DatasetService(adapter).write("orders", [{"id": 1}], namespace="sales")

    service = DatasetService(adapter)
    events = Mock()
    service.set_services(SimpleNamespace(events_available=lambda: False, events=events))  # type: ignore[arg-type]
    service.write("orders", [{"id": 1}], namespace="sales")
    events.emit.assert_not_called()


def test_events_persist_and_roundtrip(tmp_path) -> None:
    adapter = Mock(spec=IDatasetPort)
    adapter.write.return_value = _info(11)
    service = DatasetService(adapter)
    events = EventService(EventSQLiteAdapter(str(tmp_path / "events.sqlite")))
    service.set_services(SimpleNamespace(events_available=lambda: True, events=events))  # type: ignore[arg-type]

    service.write("orders", [{"id": 1}], namespace="sales", mode="upsert")
    service.drop("orders", namespace="sales")

    (written,) = events.query(DatasetWritten)
    assert (written.row_count, written.snapshot_id, written.write_mode) == (
        1,
        11,
        "upsert",
    )
    (dropped,) = events.query(DatasetDropped)
    assert dropped.dataset_name == "orders"

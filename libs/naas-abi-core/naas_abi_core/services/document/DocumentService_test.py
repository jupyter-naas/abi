from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import Mock

import pytest
from naas_abi_core.services.document.DocumentPort import (
    CollectionNotFound,
    CollectionSpec,
    Document,
    DocumentNotFound,
    IDocumentAdapter,
    Page,
    VersionConflict,
)
from naas_abi_core.services.document.DocumentService import DocumentService


@pytest.fixture
def adapter():
    return Mock(spec=IDocumentAdapter)


@pytest.fixture
def service(adapter):
    return DocumentService(adapter, namespace="my.module")


def test_namespace_is_bound_for_collection_and_document_operations(service, adapter):
    spec = CollectionSpec(name="records")
    service.ensure_collection(spec)
    adapter.ensure_collection.assert_called_once_with("my.module", spec)
    service.put("records", "id", {"n": 1}, if_version=4)
    adapter.put.assert_called_once_with("my.module", "records", "id", {"n": 1}, 4)
    service.get("records", "id")
    adapter.get.assert_called_once_with("my.module", "records", "id")
    service.delete("records", "id", if_version=5)
    adapter.delete.assert_called_once_with("my.module", "records", "id", 5)
    service.drop_collection("records")
    adapter.drop_collection.assert_called_once_with("my.module", "records")
    adapter.collections.return_value = ["records"]
    assert service.collections() == ["records"]
    adapter.collections.assert_called_once_with("my.module")


@pytest.mark.parametrize(
    "value",
    [
        datetime(2026, 1, 1),  # exercise rejection of naive datetimes
        {"a": [datetime(2026, 1, 1)]},  # exercise nested validation
        Decimal("1.2"),
        float("nan"),
        float("inf"),
        2**63,
        "\x00",
        {1: True},
        object(),
    ],
)
def test_invalid_values_fail_before_calling_adapter(service, adapter, value):
    with pytest.raises(ValueError):
        service.put("records", "id", {"value": value})
    adapter.put.assert_not_called()


@pytest.mark.parametrize(
    "options",
    [
        {"limit": 0},
        {"limit": True},
        {"order_by": ("x", "bad")},
        {"where": [("x", "raw_sql", "1=1")]},
        {"where": [("x", "exists", 1)]},
        {"where": [("x", "in", "text")]},
        {"where": [("x", "gt", {})]},
    ],
)
def test_invalid_queries_fail_before_calling_adapter(service, adapter, options):
    with pytest.raises(ValueError):
        service.find("records", **options)
    adapter.find.assert_not_called()


def test_exists_only_catches_document_not_found(service, adapter):
    adapter.get.side_effect = DocumentNotFound
    assert service.exists("records", "id") is False
    adapter.get.side_effect = CollectionNotFound
    with pytest.raises(CollectionNotFound):
        service.exists("records", "id")


def test_find_one_and_iteration_follow_opaque_cursors(service, adapter):
    now = datetime.now(UTC)
    one = Document("one", {}, now, now, 1)
    two = Document("two", {}, now, now, 2)
    adapter.find.side_effect = [Page([one], "opaque"), Page([two], None)]
    assert list(service.iterate("records", where=[("x", "exists", True)], batch=1)) == [
        one,
        two,
    ]
    assert adapter.find.call_args_list[1].args == (
        "my.module",
        "records",
        (("x", "exists", True),),
        None,
        1,
        "opaque",
    )
    adapter.find.side_effect = [Page([], None), Page([one], None)]
    assert service.find_one("records", ()) is None
    assert service.find_one("records", ()) == one


def test_bulk_delete_uses_versions_and_surfaces_concurrent_changes(service, adapter):
    now = datetime.now(UTC)
    adapter.find.return_value = Page([Document("id", {}, now, now, 7)], None)
    assert service.delete_many("records", ()) == 1
    adapter.delete.assert_called_once_with("my.module", "records", "id", 7)
    adapter.delete.side_effect = VersionConflict
    with pytest.raises(VersionConflict):
        service.delete_many("records", ())


def test_put_many_is_per_document_and_stops_on_failure(service, adapter):
    adapter.put.side_effect = ["first", VersionConflict]
    with pytest.raises(VersionConflict):
        service.put_many("records", {"a": {}, "b": {}, "c": {}})
    assert adapter.put.call_count == 2


def test_engine_root_cannot_use_an_implicit_storage_namespace(adapter):
    root = DocumentService._for_engine(adapter)
    with pytest.raises(PermissionError, match="only binds namespaces"):
        root.put("records", "id", {})
    adapter.put.assert_not_called()


def test_engine_root_lists_namespaces_and_binds_them_publicly(adapter):
    adapter.namespaces.return_value = ["a.module", "b.module"]
    root = DocumentService._for_engine(adapter)

    assert root.namespaces() == ["a.module", "b.module"]
    scoped = root.for_namespace("a.module")
    adapter.collections.return_value = []
    assert scoped.collections() == []
    adapter.collections.assert_called_once_with("a.module")
    assert root._for_namespace("b.module").namespace == "b.module"


def test_a_bound_service_cannot_list_or_switch_namespaces(service, adapter):
    with pytest.raises(PermissionError):
        service.namespaces()
    with pytest.raises(PermissionError):
        service.for_namespace("other.module")
    adapter.namespaces.assert_not_called()


def test_iterate_validates_the_query_once_not_once_per_page(
    service, adapter, monkeypatch
):
    now = datetime.now(UTC)
    adapter.find.side_effect = [
        Page([Document("one", {}, now, now, 1)], "opaque"),
        Page([Document("two", {}, now, now, 1)], None),
    ]
    calls = []
    from naas_abi_core.services.document import DocumentService as module

    original = module.validate_query

    def counting_validate_query(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(module, "validate_query", counting_validate_query)
    items = list(service.iterate("records", where=[("x", "eq", 1)], batch=1))
    assert [d.id for d in items] == ["one", "two"]
    assert len(calls) == 1


def test_failed_filter_iteration_does_not_start_bulk_deletion(service, adapter):
    def predicates():
        yield ("x", "eq", 1)
        raise ValueError("filter construction failed")

    with pytest.raises(ValueError, match="filter construction failed"):
        service.delete_many("records", predicates())
    adapter.find.assert_not_called()
    adapter.delete.assert_not_called()


def test_an_adapter_written_before_max_bytes_keeps_working(adapter):
    # 2.x custom adapters: find() without the max_bytes keyword.
    now = datetime.now(UTC)
    one = Document("one", {}, now, now, 1)

    class OldAdapter:
        def find(self, namespace, collection, where, order_by, limit, cursor):
            return Page([one], None)

    old = DocumentService(OldAdapter(), namespace="my.module")  # type: ignore[arg-type]
    assert old.find("records").items == [one]
    assert list(old.iterate("records")) == [one]
    service = DocumentService(adapter, namespace="my.module")
    adapter.find.return_value = Page([], None)
    service.find("records", max_bytes=10)
    assert adapter.find.call_args.kwargs == {"max_bytes": 10}


# --- put_batch (#1847) ---------------------------------------------------------


def test_a_batch_is_one_adapter_call_in_the_bound_namespace(service, adapter):
    from naas_abi_core.services.document.DocumentPort import DocumentWrite

    writes = [
        DocumentWrite("events", "a#1", {"n": 1}, 0),
        DocumentWrite("actors", "a", {"newest": 1}, 3),
    ]
    adapter.put_batch.return_value = [1, 4]

    assert service.put_batch(writes) == [1, 4]
    adapter.put_batch.assert_called_once_with("my.module", writes)
    assert not adapter.put.called

    assert service.put_batch([]) == []
    assert adapter.put_batch.call_count == 1


@pytest.mark.parametrize(
    "write",
    [
        {"collection": "c", "id": "x", "data": {"v": float("nan")}},
        {"collection": "c", "id": "x\x00", "data": {}},
        {"collection": "", "id": "x", "data": {}},
        {"collection": "c", "id": "x", "data": {}, "if_version": -1},
    ],
)
def test_an_invalid_write_fails_the_batch_before_calling_adapter(
    service, adapter, write
):
    from naas_abi_core.services.document.DocumentPort import DocumentWrite

    with pytest.raises(ValueError):
        service.put_batch([DocumentWrite("c", "ok", {}), DocumentWrite(**write)])
    assert not adapter.put_batch.called


def test_a_batch_over_the_limit_fails_before_calling_adapter(service, adapter):
    from naas_abi_core.services.document.DocumentPort import (
        MAX_BATCH_WRITES,
        DocumentWrite,
    )

    with pytest.raises(ValueError, match="at most"):
        service.put_batch(
            [DocumentWrite("c", str(n), {}) for n in range(MAX_BATCH_WRITES + 1)]
        )
    assert not adapter.put_batch.called

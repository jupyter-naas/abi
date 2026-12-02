from datetime import UTC, datetime
from decimal import Decimal

import pytest
from naas_abi_core.services.document.DocumentPort import (
    MAX_IN_VALUES,
    CollectionSpec,
    FieldSpec,
    validate_data,
    validate_name,
    validate_query,
    validate_value,
    validate_version,
)


@pytest.mark.parametrize("name", ["", "a\x00b", "\ud800", None, 1])
def test_names_reject_invalid_database_text(name):
    with pytest.raises(ValueError):
        validate_name(name)


@pytest.mark.parametrize(
    "value",
    [
        -(2**63),
        2**63 - 1,
        datetime(2026, 1, 1, tzinfo=UTC),
        {"": [None, b"\x00", True, 1.5]},
    ],
)
def test_portable_values_accept_boundary_and_nested_types(value):
    validate_value(value)


@pytest.mark.parametrize(
    "value",
    [
        -(2**63) - 1,
        2**63,
        float("inf"),
        {"nested": [Decimal(1)]},
        {1: "value"},
        "\x00",
        "\ud800",
    ],
)
def test_portable_values_reject_invalid_nested_values(value):
    with pytest.raises(ValueError):
        validate_value(value)


def test_declared_integer_does_not_accept_boolean_but_allows_missing_and_null():
    spec = CollectionSpec(name="records", fields=(FieldSpec(name="n", type="int"),))
    for data in ({}, {"n": None}, {"n": 1}, {"extra": [True]}):
        validate_data(data, spec)
    with pytest.raises(ValueError, match="must have type int"):
        validate_data({"n": True}, spec)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"fields": (FieldSpec(name="x", type="int"), FieldSpec(name="x", type="int"))},
        {"unique_together": ((),)},
        {"unique_together": (("x", "x"),)},
    ],
)
def test_collection_rejects_ambiguous_declarations(kwargs):
    with pytest.raises(ValueError):
        CollectionSpec(name="records", **kwargs)


@pytest.mark.parametrize("version", [True, -1, 1.0, "1"])
def test_version_rejects_coercible_nonintegers(version):
    with pytest.raises(ValueError):
        validate_version(version)


@pytest.mark.parametrize(
    "where",
    [
        [("x", "exists", 1)],
        [("x", "in", "value")],
        [("x", "gt", None)],
        [("x", "contains")],
    ],
)
def test_query_rejects_invalid_operator_arguments(where):
    with pytest.raises(ValueError):
        validate_query(where)


@pytest.mark.parametrize("limit", [1001, 5_000_000])
def test_query_rejects_oversized_pages(limit):
    with pytest.raises(ValueError, match="1000"):
        validate_query((), limit=limit)


@pytest.mark.parametrize("operator", ["in", "nin"])
def test_query_rejects_oversized_in_lists(operator):
    with pytest.raises(ValueError, match=str(MAX_IN_VALUES)):
        validate_query([("x", operator, list(range(MAX_IN_VALUES + 1)))])


@pytest.mark.parametrize("operator", ["in", "nin"])
def test_query_accepts_in_list_at_the_size_limit(operator):
    validate_query([("x", operator, list(range(MAX_IN_VALUES)))])


def test_outbox_routes_are_one_safe_segment_and_one_to_one():
    from naas_abi_core.services.document.DocumentPort import outbox_route

    topic, key = outbox_route("naas_abi_core.services.agent", "proj 1/é.~*>#")
    assert topic == "abi.document.outbox.naas_abi_core~2Eservices~2Eagent"
    assert key == "proj~201~2F~C3~A9~2E~7E~2A~3E~23"
    assert outbox_route("module", "a", "enqueue") == (
        "abi.document.outbox_queue.module",
        "a",
    )
    long_topic, long_key = outbox_route("module", "p" * 1024)
    assert long_topic == "abi.document.outbox.module"
    assert long_key.startswith("~~") and len(long_key) == 66
    keys = {outbox_route("m", value)[1] for value in ("a.b", "a~2Eb", "a_b", "a-b")}
    assert len(keys) == 4
    for value in ("a.b", "x" * 300, "é"):
        assert all(c not in outbox_route("m", value)[1] for c in ".*># ")


def test_an_outbox_envelope_round_trips_with_tagged_values():
    from datetime import UTC, datetime

    from naas_abi_core.services.document.DocumentPort import OutboxEvent

    event = OutboxEvent(
        namespace="module",
        partition="a",
        seq=7,
        type="task.moved",
        payload={"id": "t1", "at": datetime(2026, 1, 1, tzinfo=UTC), "raw": b"\x00"},
        delivery="enqueue",
        created_at=datetime(2026, 1, 2, tzinfo=UTC),
    )
    assert OutboxEvent.from_envelope(event.envelope()) == event


def test_a_partition_key_field_must_be_a_string():
    import pytest
    from naas_abi_core.services.document.DocumentPort import (
        CollectionSpec,
        FieldSpec,
        spec_json,
    )

    with pytest.raises(ValueError):
        CollectionSpec(
            name="c", partition_key="p", fields=(FieldSpec(name="p", type="int"),)
        )
    # A collection without a partition key keeps its catalog form.
    assert spec_json(CollectionSpec(name="c")) == (
        '{"name":"c","fields":[],"unique_together":[]}'
    )


@pytest.mark.parametrize(
    "declaration",
    [
        {"equal": (), "sort": "rank"},
        {"equal": ("a", "b", "c", "d", "e", "f", "g"), "sort": "rank"},
        {"equal": ("stage", "stage"), "sort": "rank"},
        {"equal": ("stage",), "sort": "stage"},
        {"equal": ("",), "sort": "rank"},
        {"equal": ("stage",), "sort": "a\x00b"},
        {"equal": ("stage",)},
        {"equal": ("stage",), "sort": "rank", "unique": True},
    ],
)
def test_an_index_needs_one_to_six_distinct_equality_fields_and_another_sort_field(
    declaration,
):
    from naas_abi_core.services.document.DocumentPort import IndexSpec

    with pytest.raises(ValueError):
        IndexSpec.model_validate(declaration)


def test_an_index_holds_at_most_seven_fields_in_its_declared_order():
    from naas_abi_core.services.document.DocumentPort import IndexSpec

    index = IndexSpec(equal=("a", "b", "c", "d", "e", "f"), sort="rank")
    assert index.fields == ("a", "b", "c", "d", "e", "f", "rank")
    assert IndexSpec(equal=("stage", "project"), sort="rank") != IndexSpec(
        equal=("project", "stage"), sort="rank"
    )


def test_the_partition_key_can_be_an_equality_field_but_not_the_sort_field():
    from naas_abi_core.services.document.DocumentPort import IndexSpec

    CollectionSpec(
        name="cards",
        partition_key="project",
        indexes=(IndexSpec(equal=("project", "stage"), sort="rank"),),
    )
    with pytest.raises(ValueError, match="partition key"):
        CollectionSpec(
            name="cards",
            partition_key="project",
            indexes=(IndexSpec(equal=("stage",), sort="project"),),
        )


@pytest.mark.parametrize(
    "fields",
    [
        (),  # undeclared
        (FieldSpec(name="stage", type="string"),),  # rank undeclared
        (
            FieldSpec(name="stage", type="string"),
            FieldSpec(name="rank", type="bytes"),
        ),
        (
            FieldSpec(name="stage", type="json"),
            FieldSpec(name="rank", type="int"),
        ),
    ],
)
def test_index_fields_need_a_declared_scalar_type(fields):
    from naas_abi_core.services.document.DocumentPort import (
        IndexSpec,
        validate_indexes,
    )

    spec = CollectionSpec(
        name="cards",
        fields=fields,
        indexes=(IndexSpec(equal=("stage",), sort="rank"),),
    )
    with pytest.raises(ValueError, match="declared type"):
        validate_indexes(spec)
    for kind in ("string", "int", "float", "bool", "datetime"):
        validate_indexes(
            spec.model_copy(
                update={
                    "fields": (
                        FieldSpec(name="stage", type=kind),
                        FieldSpec(name="rank", type=kind),
                    )
                }
            )
        )


def test_the_catalog_form_names_indexes_only_when_there_are_some():
    from naas_abi_core.services.document.DocumentPort import IndexSpec, spec_json

    plain = CollectionSpec(name="c", partition_key="p")
    assert spec_json(plain) == (
        '{"name":"c","fields":[],"unique_together":[],"partition_key":"p"}'
    )
    indexed = CollectionSpec(
        name="c",
        partition_key="p",
        fields=(
            FieldSpec(name="p", type="string"),
            FieldSpec(name="rank", type="float"),
        ),
        indexes=(IndexSpec(equal=("p",), sort="rank"),),
    )
    assert spec_json(indexed).endswith(
        '"partition_key":"p","indexes":[{"equal":["p"],"sort":"rank"}]}'
    )
    assert CollectionSpec.model_validate_json(spec_json(indexed)) == indexed

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from naas_abi_core.services.document.DocumentPort import (
    MAX_AGGREGATE_IN_VALUES,
    MAX_DOCUMENT_BYTES,
    MAX_ID_LENGTH,
    MAX_IN_VALUES,
    MAX_INDEXED_STRING_UNITS,
    CollectionSpec,
    Delete,
    Event,
    FieldSpec,
    Put,
    document_size,
    utf16_units,
    validate_batch,
    validate_data,
    validate_document,
    validate_name,
    validate_portable_id,
    validate_portable_query,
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


def test_an_aggregate_names_more_values_than_a_page():
    named = [("x", "in", list(range(MAX_AGGREGATE_IN_VALUES)))]
    validate_query(named, max_in_values=MAX_AGGREGATE_IN_VALUES)
    with pytest.raises(ValueError, match=str(MAX_AGGREGATE_IN_VALUES)):
        validate_query(
            [("x", "in", [*named[0][2], -1])], max_in_values=MAX_AGGREGATE_IN_VALUES
        )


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


def test_an_undeclared_partition_key_counts_as_a_string_equality_field():
    from naas_abi_core.services.document.DocumentPort import (
        IndexSpec,
        validate_indexes,
    )

    validate_indexes(
        CollectionSpec(
            name="cards",
            partition_key="project",
            fields=(FieldSpec(name="rank", type="float"),),
            indexes=(IndexSpec(equal=("project",), sort="rank"),),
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


# --- Portable values (collections with a partition key, and batches) -----------

PARTITIONED = CollectionSpec(
    name="c",
    partition_key="p",
    fields=(
        FieldSpec(name="label", type="string", indexed=True),
        FieldSpec(name="code", type="string", unique=True),
        FieldSpec(name="n", type="int"),
        FieldSpec(name="score", type="float"),
        FieldSpec(name="done", type="bool"),
        FieldSpec(name="at", type="datetime"),
        FieldSpec(name="raw", type="bytes"),
        FieldSpec(name="meta", type="json"),
    ),
    unique_together=(("left", "right"),),
)
UNPARTITIONED = PARTITIONED.model_copy(update={"partition_key": None})


@pytest.mark.parametrize("value", [2**53 - 1, -(2**53 - 1), True, 1e300, 2.0**60])
def test_integers_within_2_53_minus_1_are_portable(value):
    validate_data({"k": value, "deep": [{"x": value}]}, PARTITIONED)


@pytest.mark.parametrize("value", [2**53, -(2**53), 2**63 - 1])
@pytest.mark.parametrize("where", ["top", "list", "dict"])
def test_integers_beyond_2_53_minus_1_are_refused_at_any_depth(value, where):
    data = {
        "top": {"k": value},
        "list": {"k": [0, [value]]},
        "dict": {"k": {"a": value}},
    }
    with pytest.raises(ValueError, match="'k' holds the integer"):
        validate_data(data[where], PARTITIONED)
    # Without a partition key, signed 64 bits stay valid.
    validate_data(data[where], UNPARTITIONED)


def test_ids_of_1_to_255_printable_ascii_characters_are_portable():
    validate_portable_id("a" * MAX_ID_LENGTH)
    validate_portable_id("a")
    validate_portable_id(
        "".join(chr(c) for c in range(0x21, 0x7F) if chr(c) not in "/\\?#%")
    )


@pytest.mark.parametrize(
    "id_",
    [
        "",
        "a" * (MAX_ID_LENGTH + 1),
        "a/b",
        "a\\b",
        "a?b",
        "a#b",
        "a%b",
        "a b",
        "ab ",
        "a\tb",
        "a\x01b",
        "a\x7fb",
        "café",
        "\U0001f600",
    ],
)
def test_ids_that_are_not_portable_are_refused(id_):
    with pytest.raises(ValueError, match="Document id"):
        validate_portable_id(id_)
    with pytest.raises(ValueError, match="Document id"):
        validate_document(id_, {"p": "a"}, PARTITIONED)
    validate_document(id_ or "x", {"p": "a"}, UNPARTITIONED)


@pytest.mark.parametrize("field", ["label", "code", "left", "right"])
def test_indexed_and_unique_strings_hold_at_most_800_utf16_code_units(field):
    assert MAX_INDEXED_STRING_UNITS == 800
    for text in ("x" * 800, "\U0001f600" * 400, "\U0001f600" * 399 + "xx"):
        assert utf16_units(text) == 800
        validate_data({field: text}, PARTITIONED)
    for text in ("x" * 801, "\U0001f600" * 400 + "x", "x" * 799 + "\U0001f600"):
        assert utf16_units(text) == 801
        with pytest.raises(ValueError, match=f"Field '{field}' is indexed or unique"):
            validate_data({field: text}, PARTITIONED)
        validate_data({field: text}, UNPARTITIONED)
    # A field that no index holds has no length limit.
    validate_data({"title": "x" * 10_000}, PARTITIONED)


def test_a_document_holds_at_most_2_000_000_bytes_of_json():
    assert MAX_DOCUMENT_BYTES == 2_000_000
    # The id plus the UTF-8 JSON of the data, tagged values included.
    assert document_size("d", {"p": "a", "x": "é"}) == 1 + len(
        '{"p":"a","x":"é"}'.encode()
    )
    assert document_size("d", {"b": b"\x00"}) == 1 + len(
        '{"b":{"$t":"bytes","$v":"AA=="}}'
    )
    empty = document_size("d", {"p": "a", "x": ""})
    at_limit = {"p": "a", "x": "x" * (MAX_DOCUMENT_BYTES - empty)}
    assert document_size("d", at_limit) == MAX_DOCUMENT_BYTES
    validate_document("d", at_limit, PARTITIONED)
    above = {"p": "a", "x": at_limit["x"] + "x"}
    with pytest.raises(ValueError, match="'d' has 2000001 bytes"):
        validate_document("d", above, PARTITIONED)
    validate_document("d", above, UNPARTITIONED)


@pytest.mark.parametrize(
    ("where", "order_by"),
    [
        ((), ("undeclared", "asc")),
        ((), ("meta", "asc")),
        ((), ("raw", "desc")),
        ((("undeclared", "gt", 1),), None),
        ((("meta", "gt", 1),), None),
        ((("raw", "gt", b"\x01"),), None),
        ((("label", "gt", b"\x01"),), None),
        ((("label", "gt", 1),), None),
        ((("n", "gt", "1"),), None),
        ((("n", "gt", True),), None),
        ((("score", "lt", False),), None),
        ((("done", "gt", 0),), None),
        ((("at", "gt", "2026-01-01T00:00:00+00:00"),), None),
        ((("n", "eq", 2**53),), None),
        ((("n", "ne", -(2**53)),), None),
        ((("n", "in", [1, 2**53]),), None),
        ((("n", "nin", [2**53]),), None),
        ((("meta", "contains", {"a": 2**53}),), None),
        ((("n", "gte", 2**53),), None),
    ],
)
def test_queries_that_are_not_portable_are_refused(where, order_by):
    with pytest.raises(ValueError):
        validate_portable_query(where, order_by, PARTITIONED)
    validate_portable_query(where, order_by, UNPARTITIONED)


def test_sorts_and_ranges_on_declared_scalar_fields_are_portable():
    at = datetime(2026, 1, 1, tzinfo=UTC)
    for field, value in [
        ("label", "a"),
        ("n", 1),
        ("n", 1.5),
        ("score", 1),
        ("done", True),
        ("at", at),
        # The partition field always holds a string: no declaration needed.
        ("p", "a"),
    ]:
        for operator in ("lt", "lte", "gt", "gte"):
            validate_portable_query(
                ((field, operator, value),), (field, "asc"), PARTITIONED
            )
    validate_portable_query((("meta", "eq", {"a": 2**53 - 1}),), None, PARTITIONED)


def test_a_batch_refuses_unportable_puts_and_events_before_any_io():
    with pytest.raises(ValueError, match="Batch operation 1: Document id 'a/b'"):
        validate_batch("p", [Put("c", "ok", {}), Put("c", "a/b", {})])
    with pytest.raises(ValueError, match="Batch operation 0: Field 'n'"):
        validate_batch("p", [Put("c", "ok", {"n": [2**53]})])
    with pytest.raises(ValueError, match="Batch operation 0: Document 'ok' has"):
        validate_batch("p", [Put("c", "ok", {"x": "x" * MAX_DOCUMENT_BYTES})])
    with pytest.raises(ValueError, match="Batch event 1: Event payload field 'n'"):
        validate_batch(
            "p",
            [Put("c", "ok", {})],
            [Event("e", {}), Event("e", {"n": {"deep": -(2**53)}})],
        )
    # A delete of an id that no put takes is not refused: it finds nothing.
    validate_batch("p", [Delete("c", "a/b")])


def test_a_portable_read_turns_integers_beyond_2_53_minus_1_into_floats():
    from naas_abi_core.services.document.adapters.secondary.document_codec import (
        decode,
    )

    # PostgreSQL JSONB writes the float 1e18 as 1000000000000000000.
    stored = {"x": 10**18, "y": [2**53], "z": {"w": 2**53 - 1}}
    assert decode(stored, True) == {
        "x": 1e18,
        "y": [float(2**53)],
        "z": {"w": 2**53 - 1},
    }
    assert type(decode(stored, True)["x"]) is float
    assert type(decode(stored, True)["z"]["w"]) is int
    # Without a partition key, integers in signed 64 bits stay integers.
    assert type(decode(stored)["x"]) is int

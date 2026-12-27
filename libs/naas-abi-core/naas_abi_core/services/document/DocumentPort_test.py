from datetime import UTC, datetime
from decimal import Decimal

import pytest
from naas_abi_core.services.document.DocumentPort import (
    MAX_AGGREGATE_IN_VALUES,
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


def test_an_aggregate_names_more_values_than_a_page():
    named = [("x", "in", list(range(MAX_AGGREGATE_IN_VALUES)))]
    validate_query(named, max_in_values=MAX_AGGREGATE_IN_VALUES)
    with pytest.raises(ValueError, match=str(MAX_AGGREGATE_IN_VALUES)):
        validate_query(
            [("x", "in", [*named[0][2], -1])], max_in_values=MAX_AGGREGATE_IN_VALUES
        )

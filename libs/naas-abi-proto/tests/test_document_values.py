"""Portable document values, to protobuf and back."""

import math
from datetime import datetime, timedelta, timezone

import pytest

from naas_abi_proto.document.v1 import document_pb2 as pb
from naas_abi_proto.document.values import (
    decode_data,
    decode_value,
    encode_data,
    encode_value,
)

NINE = datetime(2026, 12, 1, 9, 0, 0, 123456, tzinfo=timezone.utc)
VALUES = [
    None,
    True,
    False,
    0,
    -(2**63),
    2**63 - 1,
    0.0,
    1.5,
    "",
    "é",
    b"",
    b"\x00\xff",
    NINE,
    [],
    {},
    [None, 1, "a", [], {"b": []}],
    {"a": {"b": [1, {"c": None}]}, "": 1},
]


@pytest.mark.parametrize("value", VALUES, ids=repr)
def test_a_value_comes_back_as_it_was_also_over_the_wire(value):
    read = decode_value(pb.Value.FromString(encode_value(value).SerializeToString()))

    assert read == value and type(read) is type(value)


def test_data_comes_back_as_it_was():
    data = {f"field {n}": value for n, value in enumerate(VALUES)}

    assert (
        decode_data(pb.Data.FromString(encode_data(data).SerializeToString())) == data
    )


def test_a_time_of_another_zone_is_read_in_utc():
    there = NINE.astimezone(timezone(timedelta(hours=2)))

    assert decode_value(encode_value(there)).isoformat() == NINE.isoformat()


@pytest.mark.parametrize(
    "value",
    [
        math.nan,
        math.inf,
        "a\x00b",
        datetime(2026, 12, 1),
        (1, 2),
        {1: "a"},
        {"a\x00": 1},
        {"a": [object()]},
        2**63,
    ],
    ids=repr,
)
def test_a_value_no_document_can_hold_is_refused(value):
    with pytest.raises(ValueError):
        encode_value(value)
    with pytest.raises(ValueError):
        encode_data({"field": value})


def test_data_must_be_a_dictionary():
    with pytest.raises(ValueError):
        encode_data([])  # type: ignore[arg-type]

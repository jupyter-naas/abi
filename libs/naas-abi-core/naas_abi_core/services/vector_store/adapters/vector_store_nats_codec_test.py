from datetime import UTC, datetime

import numpy as np
import pytest
from naas_abi_core.proto.vector_store.v1 import vector_store_pb2
from naas_abi_core.services.vector_store.adapters.vector_store_nats_codec import (
    document_to_pb,
    object_to_pb,
    pb_to_document,
    pb_to_metadata,
    pb_to_search_result,
    search_result_to_pb,
)
from naas_abi_core.services.vector_store.IVectorStorePort import (
    SearchResult,
    VectorDocument,
)
from naas_abi_proto.vector_store.values import encode_object

METADATA = {
    "beyond_int64": 2**64 + 1,  # JSON keeps any integer exact
    "above_double_precision": 2**53 + 1,
    "ratio": 0.1,
    "flag": True,
    "nothing": None,
    "nested": {"tags": ["a", {"b": [1, None]}], "empty": {}},
}


def _over_the_wire(message):
    return type(message).FromString(message.SerializeToString())


def test_a_document_round_trips_with_exact_integers_and_nested_values():
    vector = np.array([0.5, -1.25, 3.0], dtype=np.float32)
    document = VectorDocument("doc-1", vector, METADATA)

    message = document_to_pb(document)
    decoded = pb_to_document(_over_the_wire(message))

    assert not message.HasField("payload")  # the deprecated field is never written
    assert decoded.id == "doc-1"
    assert decoded.vector.dtype == np.float32
    assert np.array_equal(decoded.vector, vector)
    assert decoded.metadata == METADATA
    assert type(decoded.metadata["above_double_precision"]) is int
    assert type(decoded.metadata["flag"]) is bool


def test_a_document_without_metadata_reads_back_with_empty_metadata():
    vector = np.array([1.0], dtype=np.float32)

    decoded = pb_to_document(
        _over_the_wire(document_to_pb(VectorDocument("a", vector, {})))
    )

    assert decoded.metadata == {}


def test_an_older_peers_payload_is_read_merged_into_the_metadata():
    # An older peer still sends the nested payload in its own field: its keys join
    # the metadata, and the metadata's own keys win a clash.
    message = vector_store_pb2.VectorDocument(
        id="old",
        metadata=encode_object({"text": "root", "n": 1}),
        payload=encode_object({"text": "nested", "body": {"n": 2**62}}),
    )

    decoded = pb_to_document(_over_the_wire(message))

    assert decoded.metadata == {"text": "root", "n": 1, "body": {"n": 2**62}}
    assert decoded.vector.size == 0


def test_a_search_result_round_trips_and_keeps_its_absent_fields_absent():
    full = SearchResult(
        "doc-1", 0.875, np.array([0.25, 2.0], dtype=np.float32), METADATA
    )
    bare = SearchResult("doc-2", 0.5)

    full_message = search_result_to_pb(full)
    decoded_full = pb_to_search_result(_over_the_wire(full_message))
    decoded_bare = pb_to_search_result(_over_the_wire(search_result_to_pb(bare)))

    assert not full_message.HasField("payload")
    assert decoded_full.score == 0.875
    assert np.array_equal(decoded_full.vector, full.vector)
    assert decoded_full.metadata == METADATA
    assert decoded_bare == SearchResult("doc-2", 0.5)
    assert decoded_bare.metadata is None


def test_an_older_peers_search_result_payload_is_read_as_metadata():
    with_both = vector_store_pb2.SearchResult(
        id="a",
        score=1.0,
        metadata=encode_object({"k": "root"}),
        payload=encode_object({"k": "nested", "extra": [1]}),
    )
    payload_only = vector_store_pb2.SearchResult(
        id="b", score=1.0, payload=encode_object({"extra": [1]})
    )

    assert pb_to_search_result(with_both).metadata == {"k": "root", "extra": [1]}
    assert pb_to_search_result(payload_only).metadata == {"extra": [1]}


def test_pb_to_metadata_reads_an_update_request():
    def update(**fields):
        return vector_store_pb2.UpdateVectorRequest(
            collection_name="c", vector_id="v", **fields
        )

    assert pb_to_metadata(update()) is None
    assert pb_to_metadata(update(metadata=encode_object({}))) == {}
    assert pb_to_metadata(
        update(
            metadata=encode_object({"a": 1}), payload=encode_object({"a": 2, "b": 3})
        )
    ) == {"a": 1, "b": 3}
    assert pb_to_metadata(update(payload=encode_object({"b": 3}))) == {"b": 3}


def test_values_without_a_json_form_take_a_portable_one():
    at = datetime(2026, 10, 6, 9, 30, tzinfo=UTC)
    metadata = {"raw": b"\x00\xff", "at": at, "count": np.int64(2**62)}

    decoded = pb_to_document(
        _over_the_wire(
            document_to_pb(VectorDocument("d", np.array([1.0], np.float32), metadata))
        )
    )

    assert decoded.metadata == {
        "raw": "AP8=",  # base64
        "at": "2026-10-06T09:30:00+00:00",
        "count": 2**62,
    }


def test_nan_has_no_json_form_and_is_refused():
    with pytest.raises(ValueError):
        object_to_pb({"x": float("nan")})

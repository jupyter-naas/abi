import json
from datetime import date

import pytest

from naas_abi_proto.vector_store.v1 import vector_store_pb2
from naas_abi_proto.vector_store.values import (
    DEPRECATED_FIELDS,
    JSON_OBJECT_FIELDS,
    decode_object,
    encode_object,
    merge_into_metadata,
)

BIG = 2**60 + 1


def test_objects_are_strict_json_with_exact_integers():
    value = {"n": 42, "big": BIG, "f": 1.5, "nested": {"items": [1, 2.5]}, "x": None}

    data = encode_object(value)

    assert json.loads(data) == value  # any JSON reader
    decoded = decode_object(data)
    assert decoded == value and type(decoded["big"]) is int


def test_empty_bytes_are_an_empty_object():
    assert decode_object(b"") == {}
    assert decode_object(encode_object({})) == {}


class _Scalar:
    """Stands in for a numpy scalar (the package does not depend on numpy)."""

    def __init__(self, value):
        self.value = value

    def item(self):
        return self.value


def test_values_without_a_json_form_take_a_portable_one():
    value = {"i": _Scalar(3), "f": _Scalar(0.5), "d": date(2026, 10, 4), "b": b"\x00\xff"}

    assert decode_object(encode_object(value)) == {
        "i": 3,
        "f": 0.5,
        "d": "2026-10-04",
        "b": "AP8=",
    }


def test_non_finite_numbers_and_non_objects_are_refused():
    with pytest.raises(ValueError):
        encode_object({"x": float("nan")})
    with pytest.raises(ValueError):
        decode_object(b"[1, 2]")


def test_the_registry_names_every_json_object_field_of_the_contract():
    from naas_abi_proto.agent_session.v1 import agent_session_pb2
    from naas_abi_proto.work.v1 import work_pb2

    named = set()
    for message in vector_store_pb2.DESCRIPTOR.message_types_by_name.values():
        for field in message.fields:
            if field.type == field.TYPE_BYTES and field.name in ("metadata", "payload", "filter"):
                named.add((message.full_name, field.name))
    # Agent sessions: an event's data, a question's answer.
    for message in agent_session_pb2.DESCRIPTOR.message_types_by_name.values():
        for field in message.fields:
            if field.type == field.TYPE_BYTES:
                named.add((message.full_name, field.name))
    # Work: a workflow's definition (a file's bytes travel on the transfer stream).
    for message in work_pb2.DESCRIPTOR.message_types_by_name.values():
        for field in message.fields:
            if field.type == field.TYPE_BYTES:
                named.add((message.full_name, field.name))
    assert named == {
        (message, field) for message, fields in JSON_OBJECT_FIELDS.items() for field in fields
    }


def test_a_deprecated_payload_merges_into_the_metadata_whose_keys_win():
    assert merge_into_metadata({"a": 1}, {"a": 2, "b": 3}) == {"a": 1, "b": 3}
    assert merge_into_metadata(None, {"b": 3}) == {"b": 3}
    assert merge_into_metadata({"a": 1}, None) == {"a": 1}
    assert merge_into_metadata(None, None) is None
    for message, fields in DEPRECATED_FIELDS.items():
        assert set(fields) <= set(JSON_OBJECT_FIELDS[message])


def test_keyword_search_is_on_the_contract():
    # search_text: the port's arguments, the filter one JSON object like search's.
    request = vector_store_pb2.SearchTextRequest(
        collection_name="docs",
        query="python engineer",
        fields=["text", "title"],
        k=3,
        filter=encode_object({"n": BIG}),
        include_vectors=True,
    )
    decoded = vector_store_pb2.SearchTextRequest.FromString(request.SerializeToString())
    assert list(decoded.fields) == ["text", "title"]
    assert decode_object(decoded.filter) == {"n": BIG}
    assert not vector_store_pb2.SearchTextRequest().HasField("filter")  # no filter
    results = vector_store_pb2.SearchTextResponse(
        results=vector_store_pb2.SearchResultList(
            results=[vector_store_pb2.SearchResult(id="a", score=1.0)]
        )
    )
    assert results.WhichOneof("result") == "results"

    # supports_text_search: the engine's store answers; unset means it did not.
    answered = vector_store_pb2.SupportsTextSearchResponse(supported=False)
    decoded_answer = vector_store_pb2.SupportsTextSearchResponse.FromString(
        answered.SerializeToString()
    )
    assert decoded_answer.WhichOneof("result") == "supported"
    assert decoded_answer.supported is False
    assert vector_store_pb2.SupportsTextSearchResponse().WhichOneof("result") is None


def test_a_collections_embedding_model_is_on_the_contract():
    # Recorded at creation; unset is None (nothing recorded), as an older peer sends.
    create = vector_store_pb2.CreateCollectionRequest(
        collection_name="docs", dimension=4, embedding_model="acme/embed-a"
    )
    decoded = vector_store_pb2.CreateCollectionRequest.FromString(
        create.SerializeToString()
    )
    assert decoded.embedding_model == "acme/embed-a"
    assert not vector_store_pb2.CreateCollectionRequest().HasField("embedding_model")

    # Read back with the collection's info.
    info = vector_store_pb2.CollectionInfo(name="docs", embedding_model="acme/embed-a")
    assert vector_store_pb2.CollectionInfo.FromString(
        info.SerializeToString()
    ).HasField("embedding_model")
    assert not vector_store_pb2.CollectionInfo(name="docs").HasField("embedding_model")

    # Set later: unset clears it.
    set_model = vector_store_pb2.SetCollectionEmbeddingModelRequest(
        collection_name="docs", embedding_model="acme/embed-b"
    )
    decoded_set = vector_store_pb2.SetCollectionEmbeddingModelRequest.FromString(
        set_model.SerializeToString()
    )
    assert (decoded_set.collection_name, decoded_set.embedding_model) == (
        "docs",
        "acme/embed-b",
    )
    cleared = vector_store_pb2.SetCollectionEmbeddingModelRequest(
        collection_name="docs"
    )
    assert not cleared.HasField("embedding_model")
    assert (
        vector_store_pb2.SetCollectionEmbeddingModelResponse().HasField("error")
        is False
    )

    # The field numbers an older peer will never reuse.
    numbers = {
        f.name: f.number for f in vector_store_pb2.CollectionInfo.DESCRIPTOR.fields
    }
    assert numbers["embedding_model"] == 5
    numbers = {
        f.name: f.number
        for f in vector_store_pb2.CreateCollectionRequest.DESCRIPTOR.fields
    }
    assert numbers["embedding_model"] == 5

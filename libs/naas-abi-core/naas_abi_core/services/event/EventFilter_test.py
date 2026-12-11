"""The in-memory matcher (live subscriptions) reads a filter as the stores do."""

from __future__ import annotations

import json

import pytest

from naas_abi_core.services.event.adapters.secondary.EventSQLiteAdapter import (
    EventSQLiteAdapter,
)
from naas_abi_core.services.event.EventFilter import FilterError, matches

NS = "http://ontology.example/abi/"
EVENTS = [
    (NS + "bus/BusError", {"actor_user_id": "u1", "n": 3}),
    (NS + "keyvalue/KeyValueSet", {"user_id": "u1"}),
    (NS + "keyvalue/KeyValueSet", {"actor_user_id": "u2", "user_id": "u1"}),
    (NS + "Thing", {"user_id": "u2", "n": 9}),
    (NS + "KEYVALUE/Shout", {}),
]

FILTERS = [
    {
        "$or": [
            {"actor_user_id": "u1"},
            {"actor_user_id": {"exists": False}, "user_id": "u1"},
        ]
    },
    {"$or": []},
    {
        "$and": [
            {"$or": [{"user_id": "u1"}, {"n": {"gte": 3, "lte": 3}}]},
            {"$or": [{"n": {"exists": True}}, {"actor_user_id": "u2"}]},
        ]
    },
    {"$and": []},
    {"$or": [{}, {"user_id": "u2"}]},
    {"$not": {"user_id": "u1"}},
    {"$not": {"n": {"gte": 5}}},
    {"$not": {"$or": [{"user_id": "u1"}, {"user_id": "u2"}]}},
    {"$type": {"prefix": NS + "keyvalue/"}},
    {"$type": [NS + "Thing", NS + "bus/BusError"]},
    {"$type": {"ne": NS + "Thing", "suffix": "Error"}},
    {"$or": [{"$type": {"prefix": NS + "bus/"}}, {"user_id": "u2"}]},
    {"$not": {"$type": {"contains": "/keyvalue/"}}, "user_id": {"exists": True}},
]


@pytest.fixture
def store(tmp_path):
    adapter = EventSQLiteAdapter(str(tmp_path / "events.sqlite"))
    for i, (event_type, payload) in enumerate(EVENTS):
        adapter.append(
            f"urn:x{i}",
            event_type,
            f"2026-01-01T00:00:0{i}",
            json.dumps(payload).encode(),
        )
    yield adapter
    adapter.close()


@pytest.mark.parametrize("json_filter", FILTERS)
def test_the_matcher_keeps_what_the_store_reads(store, json_filter):
    stored = [r.id for r in store.query(json_filter=json_filter)]
    matched = [
        f"urn:x{i}"
        for i, (event_type, payload) in enumerate(EVENTS)
        if matches(payload, json_filter, event_type=event_type)
    ]
    assert matched == stored


def test_type_reads_the_payloads_class_without_an_event_type():
    payload = {"_class_uri": NS + "Thing"}
    assert matches(payload, {"$type": NS + "Thing"})
    assert not matches(payload, {"$type": {"prefix": NS + "bus/"}})


@pytest.mark.parametrize(
    "malformed",
    [
        {"$or": "x"},
        {"$or": ["x"]},
        {"$not": ["x"]},
        {"$type": {"gte": 1}},
        {"$nope": 1},
    ],
)
def test_a_malformed_filter_raises_filter_error(malformed):
    with pytest.raises(FilterError):
        matches({"user_id": "u1"}, malformed, event_type=NS + "Thing")

"""The read model hears the triple store's graph writes (#2023): each insert, delete,
clear, create and drop event names a graph, and that graph is counted again."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.adapters.primary.triple_store_events import (  # noqa: E501
    GRAPH_WRITE_EVENTS,
    listen_to_triple_store,
)
from naas_abi_core.services.triple_store.ontologies.modules.TripleStoreEventOntology import (
    GraphDropped,
    TriplesInserted,
    TriplesRemoved,
)

G1 = "http://example.org/graph/sales"


class Events:
    """The engine's event service, as far as the listener uses it."""

    def __init__(self) -> None:
        self.listeners: dict[type, Any] = {}

    def subscribe(self, event_class: type, callback: Any) -> str:
        self.listeners[event_class] = callback
        return f"listener of {event_class.__name__}"

    def emit(self, event: Any) -> None:
        self.listeners[type(event)](event)


def test_every_graph_write_of_the_store_is_listened_to():
    events = Events()
    listeners = listen_to_triple_store(events, MagicMock())

    assert set(events.listeners) == set(GRAPH_WRITE_EVENTS)
    assert len(listeners) == len(GRAPH_WRITE_EVENTS)


def test_an_insert_a_delete_or_a_drop_counts_the_graph_it_names():
    events, projector = Events(), MagicMock()
    listen_to_triple_store(events, projector)

    events.emit(TriplesInserted(graph_name=G1, triple_count=3))
    events.emit(TriplesRemoved(graph_name=G1, triple_count=1))
    events.emit(GraphDropped(graph_name=G1))

    assert [call.args for call in projector.store_changed.call_args_list] == [(G1,)] * 3


def test_an_event_naming_no_graph_counts_nothing():
    events, projector = Events(), MagicMock()
    listen_to_triple_store(events, projector)

    events.emit(TriplesInserted(triple_count=3))

    projector.store_changed.assert_not_called()

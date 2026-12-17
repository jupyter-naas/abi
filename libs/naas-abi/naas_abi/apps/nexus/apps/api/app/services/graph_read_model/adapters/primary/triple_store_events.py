"""The triple store's writes, as the read model hears them (#2023).

``TripleStoreService`` emits an event for every write it makes, in any process: an
insert, a delete, a graph cleared, created or dropped, each naming its graph. Each of
them counts that graph again (``IGraphProjector.store_changed``, debounced: an
import of many batches is counted once, after it). Nothing recounts a graph by age.
"""

from __future__ import annotations

import logging
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.port import IGraphProjector
from naas_abi_core.services.triple_store.ontologies.modules.TripleStoreEventOntology import (
    GraphCleared,
    GraphCreated,
    GraphDropped,
    TriplesInserted,
    TriplesRemoved,
)

logger = logging.getLogger(__name__)

GRAPH_WRITE_EVENTS = (TriplesInserted, TriplesRemoved, GraphCreated, GraphCleared, GraphDropped)


def listen_to_triple_store(events: Any, projector: IGraphProjector) -> list[Any]:
    """Subscribe ``projector`` to the store's graph writes on ``events`` (the engine's
    ``EventService``): one listener per event type, as returned by ``subscribe``."""

    def changed(event: Any) -> None:
        graph = getattr(event, "graph_name", None)
        if graph:
            projector.store_changed(str(graph))

    return [events.subscribe(event_type, changed) for event_type in GRAPH_WRITE_EVENTS]


__all__ = ["GRAPH_WRITE_EVENTS", "listen_to_triple_store"]

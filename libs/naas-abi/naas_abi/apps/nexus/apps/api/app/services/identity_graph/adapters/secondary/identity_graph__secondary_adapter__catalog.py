from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Sequence
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.port import IGraphProjector
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.iris import NEXUS
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.port import (
    PlatformGraph,
    PlatformGraphCatalogPort,
)
from naas_abi.apps.nexus.graph_policy_config import NEXUS_GRAPH, is_platform_graph
from naas_abi.ontologies.modules.NexusPlatformOntology import KnowledgeGraph, KnowledgeGraphRole
from rdflib import RDF, RDFS, Graph, URIRef

logger = logging.getLogger(__name__)

# As the role a person gives a graph they make: what the pages group the graphs by.
ROLE = KnowledgeGraphRole(_uri=str(NEXUS["knowledge-graph-role/platform"]), label="platform")
_RECORDED = (RDF.type, RDFS.label, NEXUS.description, NEXUS.hasKnowledgeGraphRole)


class PlatformGraphCatalogSecondaryAdapterTripleStore(PlatformGraphCatalogPort):
    """The platform's graphs in Nexus's catalog (``graph/nexus``): one
    ``nexus:KnowledgeGraph`` record each, as any graph's, told to the read model. Written
    only when it changes."""

    def __init__(
        self,
        triple_store_getter: Callable[[], Any],
        projector: IGraphProjector | None = None,
        changed: Callable[[str], None] | None = None,
    ) -> None:
        self._store = triple_store_getter
        self._projector = projector
        # Told of each graph whose record or content changed (the graph service's cache).
        self._changed = changed

    async def record(self, graphs: Sequence[PlatformGraph], rewritten: Sequence[str] = ()) -> None:
        written, removed = await asyncio.to_thread(self._write, graphs)
        # The read model hears of a rewritten graph from the store itself.
        for iri in dict.fromkeys((*written, *removed, *rewritten)):
            if self._changed is not None:
                self._changed(iri)
        if self._projector is None:
            return
        try:
            for iri in written:
                await self._projector.graph_written(iri)
            for iri in removed:
                await self._projector.graph_removed(iri)
        except Exception:  # noqa: BLE001 - derived: its reconciliation finds what it missed
            logger.warning("Read model: the platform's graphs were not told", exc_info=True)

    def _write(self, graphs: Sequence[PlatformGraph]) -> tuple[list[str], list[str]]:
        store = self._store()
        catalog = URIRef(NEXUS_GRAPH)
        rows = store.query(
            f"SELECT ?g ?p ?o WHERE {{ GRAPH <{NEXUS_GRAPH}> {{ "
            f"?g a <{KnowledgeGraph._class_uri}> ; ?p ?o . "
            f"FILTER(isIRI(?g)) }} }}"
        )
        current = {
            (row[0], row[1], row[2])
            for row in rows
            if is_platform_graph(str(row[0])) and row[1] in _RECORDED
        }
        # Only what a record says: not the role's own description, nor a date.
        wanted = {
            triple
            for graph in graphs
            for triple in KnowledgeGraph(
                _uri=str(graph.uri),
                label=graph.label,
                description=graph.description,
                has_knowledge_graph_role=[ROLE],
            ).rdf()
            if triple[0] == graph.uri and triple[1] in _RECORDED
        }
        added, stale = wanted - current, current - wanted
        if stale:
            store.remove(_graph(stale), graph_name=catalog)
        if added:
            store.insert(_graph(added) + ROLE.rdf(), graph_name=catalog)
        listed = {graph.uri for graph in graphs}
        changed = {triple[0] for triple in added | stale}
        return sorted(map(str, changed & listed)), sorted(map(str, changed - listed))


def _graph(triples: set[Any]) -> Graph:
    graph = Graph()
    for triple in triples:
        graph.add(triple)
    return graph

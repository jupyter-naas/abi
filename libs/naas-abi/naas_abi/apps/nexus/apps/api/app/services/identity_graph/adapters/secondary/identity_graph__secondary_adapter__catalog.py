from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.port import IGraphProjector
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.port import (
    PlatformGraph,
    PlatformGraphCatalogPort,
)
from naas_abi.apps.nexus.graph_policy_config import NEXUS_GRAPH, is_platform_graph
from naas_abi.ontologies.modules.NexusPlatformOntology import KnowledgeGraph, KnowledgeGraphRole
from rdflib import RDF, RDFS, Graph, URIRef

NEXUS = "http://ontology.naas.ai/nexus/"
# As the role a person gives a graph they make: what the pages group the graphs by.
ROLE = KnowledgeGraphRole(_uri=f"{NEXUS}knowledge-graph-role/platform", label="platform")
DESCRIPTION = URIRef(f"{NEXUS}description")
HAS_ROLE = URIRef(f"{NEXUS}hasKnowledgeGraphRole")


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
        if self._projector is not None:
            for iri in written:
                await self._projector.graph_written(iri)
            for iri in removed:
                await self._projector.graph_removed(iri)

    def _write(self, graphs: Sequence[PlatformGraph]) -> tuple[list[str], list[str]]:
        store = self._store()
        catalog = URIRef(NEXUS_GRAPH)
        found: dict[URIRef, Graph] = {}
        for row in store.query(
            f"SELECT ?g ?p ?o WHERE {{ GRAPH <{NEXUS_GRAPH}> {{ "
            f"?g a <{KnowledgeGraph._class_uri}> ; ?p ?o . "
            f"FILTER(isIRI(?g)) }} }}"
        ):
            if is_platform_graph(str(row[0])) and row[1] in (
                RDF.type,
                RDFS.label,
                DESCRIPTION,
                HAS_ROLE,
            ):
                found.setdefault(URIRef(str(row[0])), Graph()).add((row[0], row[1], row[2]))
        added, stale = Graph(), Graph()
        written = []
        for graph in graphs:
            record = KnowledgeGraph(
                _uri=str(graph.uri),
                label=graph.label,
                description=graph.description,
                has_knowledge_graph_role=[ROLE],
            ).rdf()
            # Only what a record says: not the role's own description, nor a date.
            wanted = {
                (s, p, o)
                for s, p, o in record
                if s == graph.uri and p in (RDF.type, RDFS.label, DESCRIPTION, HAS_ROLE)
            }
            current = set(found.pop(graph.uri, Graph()))
            if current == wanted:
                continue
            for triple in wanted - current:
                added.add(triple)
            for triple in current - wanted:
                stale.add(triple)
            written.append(str(graph.uri))
        for record in found.values():
            stale += record
        if len(stale):
            store.remove(stale, graph_name=catalog)
        if len(added):
            store.insert(added + ROLE.rdf(), graph_name=catalog)
        return written, [str(uri) for uri in found]

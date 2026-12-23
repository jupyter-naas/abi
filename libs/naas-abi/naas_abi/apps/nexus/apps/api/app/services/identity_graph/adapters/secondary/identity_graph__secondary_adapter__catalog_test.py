from __future__ import annotations

import pytest
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.adapters.secondary.identity_graph__secondary_adapter__catalog import (  # noqa: E501
    PlatformGraphCatalogSecondaryAdapterTripleStore,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.port import PlatformGraph
from rdflib import RDF, RDFS, Dataset, Graph, Literal, Namespace, URIRef

NEXUS = Namespace("http://ontology.naas.ai/nexus/")
CATALOG = URIRef("http://ontology.naas.ai/graph/nexus")
PLATFORM = URIRef("http://ontology.naas.ai/graph/platform")
ACME = URIRef(f"{PLATFORM}/organization/org-acme")
SALES = URIRef("http://ontology.naas.ai/graph/sales")


class _Store:
    def __init__(self) -> None:
        self.dataset = Dataset()
        self.writes = 0

    @property
    def records(self) -> Graph:
        return self.dataset.graph(CATALOG)

    def query(self, sparql: str):
        return self.dataset.query(sparql)

    def insert(self, triples: Graph, graph_name: URIRef) -> None:
        self.writes += 1
        for triple in triples:
            self.dataset.graph(graph_name).add(triple)

    def remove(self, triples: Graph, graph_name: URIRef) -> None:
        self.writes += 1
        for triple in triples:
            self.dataset.graph(graph_name).remove(triple)


class _Projector:
    def __init__(self) -> None:
        self.told: list[tuple[str, str]] = []

    async def graph_written(self, iri: str) -> None:
        self.told.append(("written", iri))

    async def graph_removed(self, iri: str) -> None:
        self.told.append(("removed", iri))


def _graph(uri: URIRef, label: str) -> PlatformGraph:
    return PlatformGraph(uri=uri, label=label, description=f"What {label} is made of.")


@pytest.mark.asyncio
async def test_the_graphs_are_listed_under_their_names_and_only_when_that_changes() -> None:
    store, projector = _Store(), _Projector()
    # As the boot's catalog lists a graph it finds: labelled by its IRI, role unknown.
    for triple in (
        (ACME, RDF.type, NEXUS.KnowledgeGraph),
        (ACME, RDFS.label, Literal("org-acme")),
        (ACME, NEXUS.hasKnowledgeGraphRole, NEXUS["role-unknown"]),
        (SALES, RDF.type, NEXUS.KnowledgeGraph),
        (SALES, RDFS.label, Literal("Sales")),
    ):
        store.records.add(triple)
    sales = set(store.records.triples((SALES, None, None)))
    changed: list[str] = []
    catalog = PlatformGraphCatalogSecondaryAdapterTripleStore(
        lambda: store, projector, changed.append
    )

    await catalog.record([_graph(PLATFORM, "Platform"), _graph(ACME, "Acme")])

    assert set(store.records.objects(ACME, RDFS.label)) == {Literal("Acme")}
    [role] = store.records.objects(ACME, NEXUS.hasKnowledgeGraphRole)
    assert store.records.value(role, RDFS.label) == Literal("platform")
    assert set(projector.told) == {("written", str(PLATFORM)), ("written", str(ACME))}

    projector.told, store.writes = [], 0
    await catalog.record([_graph(PLATFORM, "Platform"), _graph(ACME, "Acme")])
    assert (projector.told, store.writes) == ([], 0)

    # Its content alone changed: the pages drop what they kept of it.
    changed.clear()
    await catalog.record([_graph(PLATFORM, "Platform"), _graph(ACME, "Acme")], [str(ACME)])
    assert (changed, projector.told, store.writes) == ([str(ACME)], [], 0)

    await catalog.record([_graph(PLATFORM, "Platform")])
    assert not list(store.records.triples((ACME, None, None)))
    assert projector.told == [("removed", str(ACME))]
    assert set(store.records.triples((SALES, None, None))) == sales

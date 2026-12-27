from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from naas_abi import ABIModule
from naas_abi.pipelines.NexusPlatformPipeline import (
    NexusPlatformPipeline,
    NexusPlatformPipelineConfiguration,
    NexusPlatformPipelineParameters,
)
from rdflib import Dataset, Graph, Literal, URIRef
from rdflib.namespace import OWL, RDF, RDFS

NEXUS = 'http://ontology.naas.ai/nexus/'
CATALOG = URIRef('http://ontology.naas.ai/graph/nexus')


class CatalogStore:
    def __init__(self):
        self.dataset = Dataset()

    def query(self, query):
        return self.dataset.query(query)

    def list_graphs(self):
        return [graph.identifier for graph in self.dataset.graphs() if len(graph)]

    def remove(self, graph, graph_name):
        for triple in graph:
            self.dataset.graph(graph_name).remove(triple)

    def insert(self, graph, graph_name):
        for triple in graph:
            self.dataset.graph(graph_name).add(triple)


@pytest.mark.parametrize('fails', [False, True])
def test_rebuild_keeps_ownership_labels_roles_and_ontologies_even_on_failure(monkeypatch, fails):
    store = CatalogStore()
    catalog = store.dataset.graph(CATALOG)
    graph = URIRef('http://example.org/daily-observation-graph')
    role = URIRef('http://example.org/personal-role')
    old_agent = URIRef('http://example.org/removed-agent')
    # An ontology of a workspace (#1718, #2199): its registry entry is a durable record.
    ontology = URIRef('https://example.org/zoo')
    durable = [
        (ontology, RDF.type, URIRef(NEXUS + 'Ontology')),
        (ontology, URIRef(NEXUS + 'workspace_id'), Literal('workspace-a')),
        (ontology, RDFS.label, Literal('Zoo')),
        (graph, RDF.type, URIRef(NEXUS + 'KnowledgeGraph')),
        (graph, URIRef(NEXUS + 'graphWorkspaceId'), Literal('workspace-a')),
        (graph, RDFS.label, Literal('My dated graph')),
        (graph, URIRef(NEXUS + 'hasKnowledgeGraphRole'), role),
        (role, RDFS.label, Literal('Research')),
    ]
    for triple in durable:
        catalog.add(triple)
    catalog.add((old_agent, RDF.type, URIRef(NEXUS + 'Agent')))
    pipeline = NexusPlatformPipeline(NexusPlatformPipelineConfiguration(
        triple_store=store, object_storage=MagicMock(), force_update=True))
    monkeypatch.setattr(pipeline, '_compute_signature', lambda: 'changed')
    monkeypatch.setattr(pipeline, '_write_signature', lambda _: None)
    monkeypatch.setattr(pipeline, 'initialize_nexus_graphs', lambda: Graph())

    def agents():
        if fails:
            raise RuntimeError('Simulated later bootstrap failure')
        return Graph()

    monkeypatch.setattr(pipeline, 'initialize_nexus_agents', agents)
    if fails:
        with pytest.raises(RuntimeError, match='later bootstrap'):
            pipeline.run(NexusPlatformPipelineParameters())
    else:
        pipeline.run(NexusPlatformPipelineParameters())
    assert all(triple in catalog for triple in durable)
    assert not list(catalog.triples((old_agent, None, None)))


def test_a_workspace_ontology_is_an_ontology_not_a_knowledge_graph():
    """Its graph is not registered as a knowledge graph, and what an earlier rebuild
    registered is taken back: one label, the ontology's (#1718, #2199)."""
    store = CatalogStore()
    catalog = store.dataset.graph(CATALOG)
    kg = URIRef(NEXUS + 'KnowledgeGraph')
    has_role = URIRef(NEXUS + 'hasKnowledgeGraphRole')
    zoo = URIRef('https://example.org/zoo')
    sales = URIRef('https://example.org/Sales_pipeline')
    other = URIRef('http://example.org/daily-observation-graph')
    placed = URIRef('https://example.org/Placed')
    for named in (zoo, sales, other, placed):
        store.dataset.graph(named).add((named, RDFS.label, Literal('content')))
    for ontology, label in ((zoo, 'Zoo'), (sales, 'Our sales'), (placed, 'Placed')):
        catalog.add((ontology, RDF.type, URIRef(NEXUS + 'Ontology')))
        catalog.add((ontology, RDFS.label, Literal(label)))
    # An earlier rebuild took the Sales ontology's graph for a knowledge graph.
    role = URIRef('http://example.org/unknown-role')
    for triple in (
        (sales, RDF.type, kg),
        (sales, RDF.type, OWL.NamedIndividual),
        (sales, has_role, role),
        (sales, RDFS.label, Literal('Sales Pipeline')),
        # One a workspace owns as a graph: a durable record, left as it is.
        (placed, RDF.type, kg),
        (placed, URIRef(NEXUS + 'graphWorkspaceId'), Literal('workspace-a')),
        (placed, has_role, role),
    ):
        catalog.add(triple)
    pipeline = NexusPlatformPipeline(NexusPlatformPipelineConfiguration(
        triple_store=store, object_storage=MagicMock(), force_update=True))
    pipeline.initialize_nexus_graphs()
    for ontology in (zoo, sales):
        assert (ontology, RDF.type, kg) not in catalog
        assert not list(catalog.objects(ontology, has_role))
    assert set(catalog.objects(sales, RDFS.label)) == {Literal('Our sales')}
    assert set(catalog.objects(sales, RDF.type)) == {URIRef(NEXUS + 'Ontology')}
    assert set(catalog.objects(zoo, RDFS.label)) == {Literal('Zoo')}
    assert (other, RDF.type, kg) in catalog
    assert (placed, RDF.type, kg) in catalog and (placed, has_role, role) in catalog


def test_the_platforms_graphs_are_the_identity_graph_syncs_to_list(monkeypatch):
    """One more organization is one more graph (#2235): no reason to rebuild the catalog
    at the next start, nor to list the graph a second way."""
    engine = SimpleNamespace(engine=SimpleNamespace(modules={}))
    monkeypatch.setattr(ABIModule, 'get_instance', lambda: engine)
    store = CatalogStore()
    pipeline = NexusPlatformPipeline(NexusPlatformPipelineConfiguration(
        triple_store=store, object_storage=MagicMock(), force_update=True))
    before = pipeline._compute_signature()
    acme = URIRef('http://ontology.naas.ai/graph/platform/organization/org-acme')
    store.dataset.graph(acme).add((acme, RDFS.label, Literal('content')))

    assert before != 'unavailable'
    assert pipeline._compute_signature() == before
    pipeline.initialize_nexus_graphs()
    assert (acme, RDF.type, URIRef(NEXUS + 'KnowledgeGraph')) not in store.dataset.graph(CATALOG)

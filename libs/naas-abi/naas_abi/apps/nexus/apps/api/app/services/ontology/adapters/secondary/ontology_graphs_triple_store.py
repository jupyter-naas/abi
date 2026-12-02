"""The content of created ontologies in the engine's triple store (#1718): a named graph
at each one's IRI, headed by an ``owl:Ontology`` (``rdfs:label``,
``dcterms:description``, ``dcterms:creator``, ``dcterms:created``), the classes and
properties added later in the same graph.

Every read and write here is Nexus's own (``api``): who may read an ontology is decided
before (the workspace's offer names it, ``ontology_access``), who may change it too (the
creating workspace's writers). The kernel never places these graphs in a workspace, so
the Knowledge graph pages do not list them as graphs.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.graph.query.sparql_safe import sparql_iri
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology__schema import (
    CreatedOntologyData,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.port import OntologyGraphs
from naas_abi_core.engine.call_context import as_service_account
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import DCTERMS, OWL, RDF, RDFS, XSD


def date_literal(when: datetime) -> Literal:
    return Literal(when.replace(microsecond=0).isoformat(), datatype=XSD.dateTime)


class TripleStoreOntologyGraphs(OntologyGraphs):
    """Named graphs of the engine's triple store (``getter``)."""

    def __init__(self, getter: Callable[[], Any]) -> None:
        self._getter = getter

    def has_content(self, iri: str) -> bool:
        with as_service_account("api"):
            answer = self._getter().query(f"ASK {{ GRAPH {sparql_iri(iri)} {{ ?s ?p ?o }} }}")
        return bool(answer.askAnswer)

    def graph(self, iri: str) -> Graph:
        query = f"CONSTRUCT {{ ?s ?p ?o }} WHERE {{ GRAPH {sparql_iri(iri)} {{ ?s ?p ?o }} }}"
        graph = Graph()
        with as_service_account("api"):
            for triple in self._getter().query(query):
                graph.add(triple)  # type: ignore[arg-type]
        graph.bind("owl", OWL)
        graph.bind("rdfs", RDFS)
        graph.bind("dcterms", DCTERMS)
        graph.bind(iri.rstrip("/").rsplit("/", 1)[-1].lower(), iri.rstrip("/") + "/")
        return graph

    def write_header(self, entry: CreatedOntologyData) -> None:
        subject = URIRef(entry.iri)
        header = Graph()
        header.add((subject, RDF.type, OWL.Ontology))
        header.add((subject, RDFS.label, Literal(entry.label)))
        if entry.description:
            header.add((subject, DCTERMS.description, Literal(entry.description)))
        header.add((subject, DCTERMS.creator, Literal(entry.creator)))
        header.add((subject, DCTERMS.created, date_literal(entry.created)))
        with as_service_account("api"):
            self._getter().insert(header, graph_name=subject)

    def add(self, iri: str, triples: Graph, when: datetime) -> None:
        subject = URIRef(iri)
        with as_service_account("api"):
            store = self._getter()
            store.insert(triples, graph_name=subject)
            stale = Graph()
            for row in store.query(
                f"SELECT ?m WHERE {{ GRAPH {sparql_iri(iri)} "
                f"{{ {sparql_iri(iri)} {sparql_iri(str(DCTERMS.modified))} ?m }} }}"
            ):
                stale.add((subject, DCTERMS.modified, row[0]))  # type: ignore[arg-type]
            if len(stale):
                store.remove(stale, graph_name=subject)
            modified = Graph()
            modified.add((subject, DCTERMS.modified, date_literal(when)))
            store.insert(modified, graph_name=subject)

    def drop(self, iri: str) -> None:
        with as_service_account("api"):
            self._getter().drop_graph(URIRef(iri))


__all__ = ["TripleStoreOntologyGraphs", "date_literal"]

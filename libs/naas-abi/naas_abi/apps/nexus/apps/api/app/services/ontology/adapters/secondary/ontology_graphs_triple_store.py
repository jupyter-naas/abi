"""The content of created ontologies in the engine's triple store (#1718): a named graph
at each one's IRI, headed by an ``owl:Ontology`` (``rdfs:label``,
``dcterms:description``, ``dcterms:creator``, ``dcterms:created``), the classes and
properties added later in the same graph.

Every read and write here is Nexus's own (``api``): who may read an ontology is decided
before (the workspace's offer names it, ``ontology_access``), who may change it too (the
creating workspace's writers). The kernel never places these graphs in a workspace, so
the Knowledge graph pages do not list them as graphs.

Blank nodes (an imported ontology's restrictions, unions, lists, axiom annotations) are
stored skolemized (RDF 1.1, section 3.5): each is the IRI ``<SKOLEM_BASE><id>`` in the
store, which every adapter keeps and can remove (the Oxigraph and Jena adapters drop
blank nodes), and a blank node again, ``id`` its label, in what ``graph`` gives. A blank
node ``graph`` gave is the same IRI when ``change`` removes it.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.graph.query.sparql_safe import sparql_iri
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology__schema import (
    CreatedOntologyData,
    ontology_entry_name,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology_edit import date_literal
from naas_abi.apps.nexus.apps.api.app.services.ontology.port import OntologyGraphs
from naas_abi_core.engine.call_context import as_service_account
from rdflib import BNode, Graph, Literal, URIRef
from rdflib.namespace import DCTERMS, OWL, RDF, RDFS
from rdflib.term import Node

# Where a stored blank node's IRI starts (``/.well-known/genid/``, RDF 1.1 skolem IRIs).
SKOLEM_BASE = "https://ontology.naas.ai/.well-known/genid/nexus/"
# A prefix the store's Turtle may bind for the ontology's own namespace.
_PREFIX = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")


def _date(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value)) if value is not None else None
    except ValueError:
        return None


def _stored(node: Node) -> Node:
    return URIRef(SKOLEM_BASE + str(node)) if isinstance(node, BNode) else node


def _read(node: Node) -> Node:
    if isinstance(node, URIRef) and str(node).startswith(SKOLEM_BASE):
        return BNode(str(node)[len(SKOLEM_BASE) :])
    return node


def skolemized(graph: Graph) -> Graph:
    """``graph`` with each blank node as its skolem IRI, as the store keeps it."""
    out = Graph()
    for s, p, o in graph:
        out.add((_stored(s), p, _stored(o)))
    return out


def unskolemized(graph: Graph) -> Graph:
    """``graph`` with each skolem IRI a blank node again, its label the IRI's ``id``."""
    out = Graph()
    for s, p, o in graph:
        out.add((_read(s), p, _read(o)))
    return out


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
            for s, p, o in self._getter().query(query):  # type: ignore[misc]
                graph.add((_read(s), p, _read(o)))
        graph.bind("owl", OWL)
        graph.bind("rdfs", RDFS)
        graph.bind("dcterms", DCTERMS)
        prefix = iri.rstrip("/").rsplit("/", 1)[-1].lower()
        if _PREFIX.match(prefix):
            graph.bind(prefix, iri.rstrip("/") + "/")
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

    def change(self, iri: str, removed: Graph, added: Graph) -> None:
        subject = URIRef(iri)
        with as_service_account("api"):
            store = self._getter()
            if len(removed):
                store.remove(skolemized(removed), graph_name=subject)
            if len(added):
                store.insert(skolemized(added), graph_name=subject)

    def nexus_headers(self) -> list[CreatedOntologyData]:
        query = f"""SELECT ?g ?label ?description ?creator ?created ?modified WHERE {{
            GRAPH ?g {{
                ?g a {sparql_iri(str(OWL.Ontology))} ;
                   {sparql_iri(str(DCTERMS.creator))} ?creator ;
                   {sparql_iri(str(DCTERMS.created))} ?created .
                OPTIONAL {{ ?g {sparql_iri(str(RDFS.label))} ?label }}
                OPTIONAL {{ ?g {sparql_iri(str(DCTERMS.description))} ?description }}
                OPTIONAL {{ ?g {sparql_iri(str(DCTERMS.modified))} ?modified }}
            }}
        }}"""
        with as_service_account("api"):
            found = list(self._getter().query(query))
        entries: dict[str, CreatedOntologyData] = {}
        for g, label, description, creator, created, modified in found:  # type: ignore[misc]
            iri = str(g)
            if iri in entries:
                continue
            entries[iri] = CreatedOntologyData(
                iri=iri,
                name=ontology_entry_name(iri),
                label=str(label) if label is not None else ontology_entry_name(iri),
                workspace_id="",
                creator=str(creator),
                created=_date(created) or datetime.fromtimestamp(0),
                description=str(description) if description is not None else None,
                updated=_date(modified),
            )
        return [entries[iri] for iri in sorted(entries)]

    def drop(self, iri: str) -> None:
        with as_service_account("api"):
            self._getter().drop_graph(URIRef(iri))


__all__ = ["SKOLEM_BASE", "TripleStoreOntologyGraphs", "skolemized", "unskolemized"]

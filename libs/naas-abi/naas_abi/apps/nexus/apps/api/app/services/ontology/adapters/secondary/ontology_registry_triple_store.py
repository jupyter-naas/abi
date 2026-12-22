"""The created ontologies' registry in the Nexus graph of the triple store (#1718).

One ``nexus:Ontology`` per ontology of a workspace, subject its IRI: ``rdfs:label``,
``dcterms:description``, ``nexus:workspace_id`` (the workspace that made or imported
it), ``dcterms:creator``, ``dcterms:created``, ``dcterms:modified``, and for an imported
one ``dcterms:source`` (the file's name). Read and written by
Nexus (``api``). One adapter of ``OntologyRegistry``: the routes and the service never
depend on where the registry is kept.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.graph.query.sparql_safe import sparql_iri
from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.secondary.ontology_graphs_triple_store import (  # noqa: E501
    date_literal,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology__schema import (
    CreatedOntologyData,
    ontology_entry_name,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.port import OntologyRegistry
from naas_abi.apps.nexus.graph_policy_config import NEXUS_GRAPH
from naas_abi_core.engine.call_context import as_service_account
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import DCTERMS, RDF, RDFS

NEXUS = "http://ontology.naas.ai/nexus/"
# The entry's class: the platform ontology's ``nexus:Ontology``.
ONTOLOGY_ENTRY = URIRef(NEXUS + "Ontology")
# The workspace that made it (the platform ontology's ``workspace_id``).
WORKSPACE_ID = URIRef(NEXUS + "workspace_id")
_GRAPH = URIRef(NEXUS_GRAPH)
_EPOCH = datetime.fromtimestamp(0)


def _date(value: Any) -> datetime | None:
    if value is None:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


class TripleStoreOntologyRegistry(OntologyRegistry):
    """The registry as entries of the Nexus graph of the store ``getter`` gives."""

    def __init__(self, getter: Callable[[], Any]) -> None:
        self._getter = getter

    def _query(self, query: str) -> Any:
        with as_service_account("api"):
            return self._getter().query(query)

    def _entries(self, subject: str | None = None) -> list[CreatedOntologyData]:
        values = f"VALUES ?o {{ {sparql_iri(subject)} }}" if subject else ""
        rows = self._query(f"""
            SELECT ?o ?label ?description ?workspace ?creator ?created ?modified ?source
            WHERE {{
                {values}
                GRAPH {sparql_iri(NEXUS_GRAPH)} {{
                    ?o a {sparql_iri(str(ONTOLOGY_ENTRY))} ;
                       {sparql_iri(str(WORKSPACE_ID))} ?workspace .
                    OPTIONAL {{ ?o {sparql_iri(str(RDFS.label))} ?label }}
                    OPTIONAL {{ ?o {sparql_iri(str(DCTERMS.description))} ?description }}
                    OPTIONAL {{ ?o {sparql_iri(str(DCTERMS.creator))} ?creator }}
                    OPTIONAL {{ ?o {sparql_iri(str(DCTERMS.created))} ?created }}
                    OPTIONAL {{ ?o {sparql_iri(str(DCTERMS.modified))} ?modified }}
                    OPTIONAL {{ ?o {sparql_iri(str(DCTERMS.source))} ?source }}
                }}
            }}
        """)
        found: dict[str, CreatedOntologyData] = {}
        for row in rows:
            iri = str(row[0])
            if iri in found:
                continue
            found[iri] = CreatedOntologyData(
                iri=iri,
                name=ontology_entry_name(iri),
                label=str(row[1]) if row[1] is not None else ontology_entry_name(iri),
                description=str(row[2]) if row[2] is not None else None,
                workspace_id=str(row[3]),
                creator=str(row[4]) if row[4] is not None else "",
                created=_date(row[5]) or _EPOCH,
                updated=_date(row[6]),
                source_file=str(row[7]) if row[7] is not None else None,
            )
        return [found[iri] for iri in sorted(found)]

    def list(self) -> list[CreatedOntologyData]:
        return self._entries()

    def get(self, iri: str) -> CreatedOntologyData | None:
        found = self._entries(iri)
        return found[0] if found else None

    def get_by_name(self, name: str) -> CreatedOntologyData | None:
        return next((e for e in self._entries() if e.name == name), None)

    def exists(self, iri: str) -> bool:
        answer = self._query(
            f"ASK {{ GRAPH {sparql_iri(NEXUS_GRAPH)} {{ {sparql_iri(iri)} ?p ?o }} }}"
        )
        return bool(answer.askAnswer)

    def add(self, entry: CreatedOntologyData) -> None:
        subject = URIRef(entry.iri)
        triples = Graph()
        triples.add((subject, RDF.type, ONTOLOGY_ENTRY))
        triples.add((subject, RDFS.label, Literal(entry.label)))
        if entry.description:
            triples.add((subject, DCTERMS.description, Literal(entry.description)))
        triples.add((subject, WORKSPACE_ID, Literal(entry.workspace_id)))
        triples.add((subject, DCTERMS.creator, Literal(entry.creator)))
        triples.add((subject, DCTERMS.created, date_literal(entry.created)))
        if entry.source_file:
            triples.add((subject, DCTERMS.source, Literal(entry.source_file)))
        with as_service_account("api"):
            self._getter().insert(triples, graph_name=_GRAPH)

    def _remove(self, iri: str, predicate: URIRef | None = None) -> None:
        subject = URIRef(iri)
        filter_ = sparql_iri(str(predicate)) if predicate is not None else "?p"
        stale = Graph()
        for row in self._query(
            f"SELECT ?p ?o WHERE {{ GRAPH {sparql_iri(NEXUS_GRAPH)} "
            f"{{ {sparql_iri(iri)} ?p ?o . FILTER(?p = {filter_}) }} }}"
        ):
            stale.add((subject, row[0], row[1]))  # type: ignore[arg-type]
        if len(stale):
            with as_service_account("api"):
                self._getter().remove(stale, graph_name=_GRAPH)

    def touch(self, iri: str, when: datetime) -> None:
        self._remove(iri, DCTERMS.modified)
        modified = Graph()
        modified.add((URIRef(iri), DCTERMS.modified, date_literal(when)))
        with as_service_account("api"):
            self._getter().insert(modified, graph_name=_GRAPH)

    def update(self, entry: CreatedOntologyData) -> None:
        self._remove(entry.iri, RDFS.label)
        self._remove(entry.iri, DCTERMS.description)
        subject = URIRef(entry.iri)
        triples = Graph()
        triples.add((subject, RDFS.label, Literal(entry.label)))
        if entry.description:
            triples.add((subject, DCTERMS.description, Literal(entry.description)))
        with as_service_account("api"):
            self._getter().insert(triples, graph_name=_GRAPH)

    def remove(self, iri: str) -> None:
        self._remove(iri)


__all__ = ["ONTOLOGY_ENTRY", "WORKSPACE_ID", "TripleStoreOntologyRegistry"]

"""What the terms of a platform graph mean, written in the graph itself (#2235).

A page names a class, and says which of BFO's seven buckets it falls in, from the schema
graph. That graph holds every ontology of the deployment, one organization's among them,
so an organization's admin does not read it: their graph defines the terms it uses, and
no others, from the platform ontology (#2234) and what it is built on."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import naas_abi
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.inputs import digest_of_files
from rdflib import OWL, RDF, RDFS, SKOS, Graph, URIRef

_ONTOLOGIES = Path(naas_abi.__file__).parent / "ontologies"
_FILES = (
    "modules/ABIOntology.ttl",
    "modules/PersonOntology.ttl",
    "modules/OrganizationOntology.ttl",
    "modules/NexusPlatformOntology.ttl",
    "modules/PlatformOntology.ttl",
    # What a person is, above ABI's own class (Common Core Ontologies, then BFO).
    "imports/mid-level/AgentOntology.ttl",
    "imports/top-level/bfo-core.ttl",
)
# What is said of a term, and how one leads to the next (as ``explorer`` climbs them).
_SAID = (RDF.type, RDFS.label, SKOS.definition)
_ABOVE = (RDFS.subClassOf, OWL.equivalentClass)


@lru_cache(maxsize=1)
def platform_ontologies() -> Graph:
    """The definitions the platform's graphs draw on. Shared: read it, never change it."""
    kept = Graph()
    for name in _FILES:
        for triple in Graph().parse(_ONTOLOGIES / name):
            if isinstance(triple[0], URIRef) and triple[1] in (*_SAID, *_ABOVE):
                kept.add(triple)
    return kept


@lru_cache(maxsize=1)
def ontologies_digest() -> str:
    """What the definitions are, for the graphs built from them."""
    return digest_of_files(_ONTOLOGIES / name for name in _FILES)


def terms_of(graph: Graph, ontologies: Graph) -> Graph:
    """The classes and properties ``graph`` uses, and the classes above them, as
    ``ontologies`` define them: a label, a definition, a place in the hierarchy."""
    found = Graph()
    todo = {*graph.objects(None, RDF.type), *graph.predicates()}
    todo |= set(graph.objects(None, RDFS.subClassOf))
    seen: set[URIRef] = set()
    while todo:
        term = todo.pop()
        if term in seen or not isinstance(term, URIRef):
            continue
        seen.add(term)
        for prop in _SAID:
            for value in ontologies.objects(term, prop):
                found.add((term, prop, value))
        for prop in _ABOVE:
            for above in ontologies.objects(term, prop):
                if isinstance(above, URIRef):
                    found.add((term, prop, above))
                    todo.add(above)
        # `abi:Process owl:equivalentClass bfo:...` is said on one side only.
        for same in ontologies.subjects(OWL.equivalentClass, term):
            if isinstance(same, URIRef):
                found.add((same, OWL.equivalentClass, term))
                todo.add(same)
    return found

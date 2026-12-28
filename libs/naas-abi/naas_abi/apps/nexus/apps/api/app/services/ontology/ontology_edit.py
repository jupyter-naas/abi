"""Changes to one ontology's graph, worked out before they are written (#2199).

Each function reads an ontology's graph (rdflib, blank nodes as the store gives them) and
fills two graphs, the triples to remove and the ones to add, so that a change touches what
it names and nothing else:

- a text (a label, a definition, an ontology's title or description) changes the value
  the dictionary shows (English or untagged first, then by text), keeping its language;
  the term's other values stay;
- links (parents, domain, range) are the named values (IRIs) of one predicate; anonymous
  ones (a restriction as a superclass, a union as a range) stay;
- deleting a term removes every axiom that names it, as an ontology editor does: its own
  triples, the triples naming it, and each anonymous structure (blank nodes) holding it,
  whole, from the triple of the named term that holds the structure.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import datetime

from naas_abi.apps.nexus.apps.api.app.services.graph.explorer import local_name
from rdflib import BNode, Graph, Literal, URIRef
from rdflib.namespace import DC, DCTERMS, OWL, RDF, RDFS, SKOS, XSD
from rdflib.term import Node

# The kinds of term an ontology declares, as the dictionary names them.
TERM_KINDS: dict[URIRef, str] = {
    OWL.Class: "entity",
    RDFS.Class: "entity",
    OWL.ObjectProperty: "relationship",
    OWL.DatatypeProperty: "attribute",
    OWL.AnnotationProperty: "annotation",
    OWL.NamedIndividual: "individual",
}
PROPERTY_KINDS = frozenset({"relationship", "attribute", "annotation"})

# Where each text is, in the order the catalog and the dictionary read them; a new one
# goes to the first predicate of a term's (``rdfs:label``, ``skos:definition``), to the
# last of an ontology's (its header's ``rdfs:label``, ``dcterms:description``).
LABEL = (RDFS.label,)
DEFINITION = (SKOS.definition, RDFS.comment)
ONTOLOGY_LABEL = (DCTERMS.title, DC.title, RDFS.label)
ONTOLOGY_DESCRIPTION = (DCTERMS.description, DC.description, RDFS.comment)


def term_kind(graph: Graph, iri: URIRef) -> str | None:
    """The kind of term ``graph`` declares ``iri`` to be, else None. A punned term (a
    class that is also an individual) is its class or property kind first, in the order
    of ``TERM_KINDS``."""
    declared = set(graph.objects(iri, RDF.type))
    return next((kind for rdf_type, kind in TERM_KINDS.items() if rdf_type in declared), None)


def date_literal(when: datetime) -> Literal:
    """``when`` as an ``xsd:dateTime``, to the second (a header's or an entry's date)."""
    return Literal(when.replace(microsecond=0).isoformat(), datatype=XSD.dateTime)


def shown_order(value: Literal) -> tuple[bool, str]:
    """The order a term's values are shown in, the dictionary's: English or untagged
    first, then by text. The value shown is the one a change replaces."""
    return (value.language not in ("en", None), str(value))


def shown_literal(graph: Graph, subject: Node, predicate: URIRef) -> Literal | None:
    """The value of ``predicate`` the dictionary shows."""
    values = [v for v in graph.objects(subject, predicate) if isinstance(v, Literal)]
    return min(values, key=shown_order) if values else None


def shown_text(graph: Graph, subject: Node, predicates: Iterable[URIRef]) -> str | None:
    """The text shown of the first of ``predicates`` that has one, else None."""
    for predicate in predicates:
        shown = shown_literal(graph, subject, predicate)
        if shown is not None and str(shown).strip():
            return str(shown).strip()
    return None


def term_label(graph: Graph, iri: Node) -> str:
    shown = shown_literal(graph, iri, RDFS.label)
    return str(shown) if shown is not None else local_name(str(iri))


def set_text(
    graph: Graph,
    subject: URIRef,
    predicates: tuple[URIRef, ...],
    value: str | None,
    removed: Graph,
    added: Graph,
    *,
    new_on: URIRef | None = None,
) -> None:
    """Make the shown value of ``subject``'s text ``value`` (empty: remove it). The first
    of ``predicates`` holding a value is the one shown; with none, a new value goes to
    ``new_on`` (the first predicate by default)."""
    shown: Literal | None = None
    predicate = new_on or predicates[0]
    for candidate in predicates:
        found = shown_literal(graph, subject, candidate)
        if found is not None:
            shown, predicate = found, candidate
            break
    text = (value or "").strip()
    if shown is not None and str(shown) == text:
        return
    if shown is not None:
        removed.add((subject, predicate, shown))
    if text:
        if shown is not None and shown.language:
            literal = Literal(text, lang=shown.language)
        elif shown is not None and shown.datatype:
            literal = Literal(text, datatype=shown.datatype)
        else:
            literal = Literal(text)
        added.add((subject, predicate, literal))


def set_links(
    graph: Graph,
    subject: URIRef,
    predicate: URIRef,
    iris: Iterable[str],
    removed: Graph,
    added: Graph,
) -> None:
    """Make ``subject``'s named values of ``predicate`` exactly ``iris``."""
    current = {o for o in graph.objects(subject, predicate) if isinstance(o, URIRef)}
    wanted = {URIRef(iri) for iri in iris}
    for value in current - wanted:
        removed.add((subject, predicate, value))
    for value in wanted - current:
        added.add((subject, predicate, value))


def _structure(graph: Graph, node: BNode, out: Graph, seen: set[Node]) -> None:
    """Every triple under the blank node ``node``, nested ones too."""
    if node in seen:
        return
    seen.add(node)
    for triple in graph.triples((node, None, None)):
        out.add(triple)
        if isinstance(triple[2], BNode):
            _structure(graph, triple[2], out, seen)


def _holders(graph: Graph, node: BNode, out: Graph, roots: set[Node], seen: set[Node]) -> None:
    """The anonymous structure holding ``node``, whole, from where a named term (or a
    blank node nothing holds) holds it: removed into ``out``; those roots into ``roots``."""
    if node in seen:
        return
    seen.add(node)
    holding = list(graph.triples((None, None, node)))
    if not holding:
        roots.add(node)
        _structure(graph, node, out, set())
        return
    for subject, predicate, value in holding:
        if isinstance(subject, BNode):
            _holders(graph, subject, out, roots, seen)
        else:
            roots.add(subject)
            out.add((subject, predicate, value))
            _structure(graph, node, out, set())


def axioms_of(graph: Graph, term: URIRef) -> tuple[Graph, list[URIRef]]:
    """What deleting ``term`` removes from ``graph``, and the other named terms it
    takes something from (sorted)."""
    out = Graph()
    roots: set[Node] = set()
    naming = [
        *graph.triples((term, None, None)),
        *graph.triples((None, None, term)),
        *graph.triples((None, term, None)),
    ]
    held: set[Node] = set()
    for subject, predicate, value in naming:
        out.add((subject, predicate, value))
        if isinstance(value, BNode):
            _structure(graph, value, out, set())
        if isinstance(subject, BNode):
            _holders(graph, subject, out, roots, held)
        elif subject != term:
            roots.add(subject)
    others = sorted((r for r in roots if isinstance(r, URIRef) and r != term), key=str)
    return out, others


# A prefix an export may bind for the ontology's own namespace.
_PREFIX = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")


def bind_prefixes(graph: Graph, iri: str) -> Graph:
    """``graph`` with the prefixes an export of the ontology ``iri`` reads with: ``owl``,
    ``rdfs``, ``dcterms``, and its own namespace by its last segment."""
    graph.bind("owl", OWL)
    graph.bind("rdfs", RDFS)
    graph.bind("dcterms", DCTERMS)
    prefix = iri.rstrip("/").rsplit("/", 1)[-1].lower()
    if _PREFIX.match(prefix):
        graph.bind(prefix, iri.rstrip("/") + "/")
    return graph


__all__ = [
    "DEFINITION",
    "LABEL",
    "ONTOLOGY_DESCRIPTION",
    "ONTOLOGY_LABEL",
    "PROPERTY_KINDS",
    "TERM_KINDS",
    "axioms_of",
    "bind_prefixes",
    "date_literal",
    "set_links",
    "set_text",
    "shown_literal",
    "shown_order",
    "shown_text",
    "term_kind",
    "term_label",
]

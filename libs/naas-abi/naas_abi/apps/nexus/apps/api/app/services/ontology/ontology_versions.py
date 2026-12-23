"""The version history of a workspace's ontologies (#2200), pure: what a version is, how
one is rebuilt from the history, and what changed between two.

A version is one saved change: the triples it removed and added, or, at a checkpoint, the
whole content after it (version 1, every ``CHECKPOINT_EVERY``-th one, and one saved after
the content changed outside Nexus). Rebuilding a version reads the nearest checkpoint at
or before it and applies the changes after it, so no version costs more than
``CHECKPOINT_EVERY - 1`` changes to read.

Blank nodes are the ones ``OntologyGraphs.graph`` gives (stable labels): a change removes
the blank node it read. Comparing two versions reads anonymous structures (restrictions,
unions) by their content, never by their labels.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology_edit import (
    ONTOLOGY_LABEL,
    shown_text,
    term_kind,
    term_label,
)
from rdflib import BNode, Graph, URIRef
from rdflib.namespace import DCTERMS, OWL, RDF
from rdflib.term import Node

# A version every this many holds the whole content.
CHECKPOINT_EVERY = 50
# How long the history of a deleted ontology is kept before it is purged.
RETIRED_HISTORY_DAYS = 30
# The most versions one page lists.
MAX_PAGE = 200
# What a version records it did.
ACTIONS = ("created", "imported", "baseline", "added", "updated", "deleted", "renamed", "restored")
# Never a change of its own: Nexus's header says when an ontology changed at each save.
_IGNORED = frozenset({DCTERMS.modified})


@dataclass(frozen=True)
class OntologyVersionData:
    """A version of an ontology, as its history lists it (no content)."""

    id: str
    number: int
    author_id: str | None
    # Naive UTC.
    created_at: datetime
    action: str
    subject: str | None = None
    subject_label: str = ""
    restored_from: int | None = None
    # The ontology's triples after it.
    triples: int = 0
    removed_count: int = 0
    added_count: int = 0
    checkpoint: bool = False
    author_name: str = ""


@dataclass(frozen=True)
class NewVersion:
    """A version to record: ``added`` is the whole content after it when ``checkpoint``."""

    number: int
    author_id: str | None
    created_at: datetime
    action: str
    triples: int
    removed: Graph
    added: Graph
    checkpoint: bool = False
    subject: str | None = None
    subject_label: str = ""
    restored_from: int | None = None


@dataclass(frozen=True)
class VersionContent:
    """What a stored version holds, to rebuild one."""

    number: int
    checkpoint: bool
    removed: Graph
    added: Graph


@dataclass(frozen=True)
class TermChange:
    """A term added, removed or changed between two versions; ``properties``: the
    predicates whose values changed (a changed term's)."""

    iri: str
    label: str
    type: str
    properties: tuple[str, ...] = ()


@dataclass(frozen=True)
class VersionComparison:
    """What changed from ``base`` (None: nothing before) to ``target``."""

    base: OntologyVersionData | None
    target: OntologyVersionData
    added: list[TermChange] = field(default_factory=list)
    removed: list[TermChange] = field(default_factory=list)
    changed: list[TermChange] = field(default_factory=list)
    triples_added: int = 0
    triples_removed: int = 0


def is_checkpoint(number: int) -> bool:
    """Whether version ``number`` holds the whole content by its place in the history."""
    return number == 1 or number % CHECKPOINT_EVERY == 0


def rebuild(contents: list[VersionContent]) -> Graph:
    """The content of the last of ``contents`` (oldest first, a checkpoint first)."""
    if not contents or not contents[0].checkpoint:
        raise ValueError("A version is rebuilt from a checkpoint.")
    graph = Graph()
    for content in contents:
        if content.checkpoint:
            graph = Graph()
            graph += content.added
            continue
        graph -= content.removed
        graph += content.added
    return graph


def difference(before: Graph, after: Graph) -> tuple[Graph, Graph]:
    """The triples to remove from ``before`` and to add to it to give ``after``."""
    return before - after, after - before


def _terms(graph: Graph) -> dict[URIRef, str]:
    """The named terms ``graph`` declares, by kind, and its ontology header."""
    found: dict[URIRef, str] = {}
    for subject in set(graph.subjects()):
        if not isinstance(subject, URIRef):
            continue
        if (subject, RDF.type, OWL.Ontology) in graph:
            found[subject] = "ontology"
            continue
        kind = term_kind(graph, subject)
        if kind is not None:
            found[subject] = kind
    return found


def _canon(graph: Graph, node: Node, seen: frozenset[Node] = frozenset()) -> object:
    """``node`` as a value two versions compare: an anonymous structure by its content."""
    if not isinstance(node, BNode):
        return node
    if node in seen:
        return ("cycle",)
    inner = seen | {node}
    return tuple(
        sorted(
            ((str(p), repr(_canon(graph, o, inner))) for p, o in graph.predicate_objects(node)),
        )
    )


def _description(graph: Graph, term: URIRef) -> dict[str, frozenset[str]]:
    values: dict[str, set[str]] = {}
    for predicate, value in graph.predicate_objects(term):
        if predicate in _IGNORED:
            continue
        values.setdefault(str(predicate), set()).add(repr(_canon(graph, value)))
    return {predicate: frozenset(found) for predicate, found in values.items()}


def compare(
    before: Graph | None,
    after: Graph,
    base: OntologyVersionData | None,
    target: OntologyVersionData,
) -> VersionComparison:
    """What changed from ``before`` (the content of ``base``) to ``after`` (``target``'s):
    the terms added, removed and changed (by their own triples, ``dcterms:modified``
    left out), and the triples."""
    before = before if before is not None else Graph()
    old, new = _terms(before), _terms(after)

    def change(graph: Graph, iri: URIRef, kind: str, properties: tuple[str, ...] = ()):
        label = shown_text(graph, iri, ONTOLOGY_LABEL) if kind == "ontology" else None
        return TermChange(str(iri), label or term_label(graph, iri), kind, properties)

    added = [change(after, iri, kind) for iri, kind in new.items() if iri not in old]
    removed = [change(before, iri, kind) for iri, kind in old.items() if iri not in new]
    changed: list[TermChange] = []
    for iri, kind in new.items():
        if iri not in old:
            continue
        was, now = _description(before, iri), _description(after, iri)
        properties = tuple(
            sorted(p for p in set(was) | set(now) if was.get(p, frozenset()) != now.get(p))
        )
        if properties:
            changed.append(change(after, iri, kind, properties))
    removed_triples, added_triples = difference(before, after)
    order = lambda item: (item.label.lower(), item.iri)  # noqa: E731
    return VersionComparison(
        base=base,
        target=target,
        added=sorted(added, key=order),
        removed=sorted(removed, key=order),
        changed=sorted(changed, key=order),
        triples_added=len(added_triples),
        triples_removed=len(removed_triples),
    )


__all__ = [
    "ACTIONS",
    "CHECKPOINT_EVERY",
    "MAX_PAGE",
    "RETIRED_HISTORY_DAYS",
    "NewVersion",
    "OntologyVersionData",
    "TermChange",
    "VersionComparison",
    "VersionContent",
    "compare",
    "difference",
    "is_checkpoint",
    "rebuild",
]

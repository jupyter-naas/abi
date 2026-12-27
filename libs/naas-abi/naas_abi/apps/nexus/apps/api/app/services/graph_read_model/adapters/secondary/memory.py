"""The read model in memory: local development and tests (``graph_read_model: memory``),
as the vector and key-value stores have one. Lost at restart; the startup rebuild fills
it again."""

from __future__ import annotations

import re
import threading
from collections.abc import Iterable
from dataclasses import replace
from datetime import datetime

from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.port import (
    CLASS,
    GRAPH_SORTS,
    ONTOLOGY_SORTS,
    CatalogPage,
    CatalogQuery,
    GraphRecord,
    GraphStats,
    GraphTerm,
    IGraphCatalogReadModel,
    IGraphStatsReadModel,
    IGraphTermIndex,
    OntologyRecord,
    ReadModelQueryError,
    StatsKind,
    TermQuery,
    storable_terms,
)
from naas_abi_core.services.iam.action_types import PERMISSION_NAMESPACE


def _text(value: object) -> str:
    return "" if value is None else str(value).casefold()


def _when(value: datetime | None) -> str:
    return "" if value is None else value.isoformat()


def _page(rows: list, query: CatalogQuery, key, search_fields) -> CatalogPage:
    if query.subjects is not None:
        rows = [row for row in rows if key(row) in query.subjects]
    needle = query.search.strip().casefold()
    if needle:
        rows = [row for row in rows if any(needle in _text(f(row)) for f in search_fields)]
    total = len(rows)
    if query.offset < 0 or (query.limit is not None and query.limit < 0):
        raise ReadModelQueryError("A page starts at 0 and holds 0 rows or more.")
    end = None if query.limit is None else query.offset + query.limit
    return CatalogPage(items=rows[query.offset : end], total=total)


def graph_sort_key(sort: str):
    sort = sort or "label"
    if sort not in GRAPH_SORTS:
        raise ReadModelQueryError(f"Unknown sort {sort!r}: one of {', '.join(GRAPH_SORTS)}.")
    if sort in ("updated_at", "created_at"):
        return lambda r: (_when(getattr(r, sort)), _text(r.label), r.iri)
    return lambda r: (_text(getattr(r, sort)), _text(r.label), r.iri)


def ontology_sort_key(sort: str):
    sort = sort or "module_name"
    if sort not in ONTOLOGY_SORTS:
        raise ReadModelQueryError(f"Unknown sort {sort!r}: one of {', '.join(ONTOLOGY_SORTS)}.")
    if sort == "updated_at":
        return lambda r: (_when(r.updated_at), _text(r.module_name), _text(r.name), r.path)
    return lambda r: (_text(getattr(r, sort)), _text(r.module_name), _text(r.name), r.path)


class InMemoryGraphCatalog(IGraphCatalogReadModel):
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._graphs: dict[str, GraphRecord] = {}
        self._ontologies: dict[str, OntologyRecord] = {}

    async def upsert_graph(self, record: GraphRecord) -> None:
        with self._lock:
            self._graphs[record.iri] = record

    async def delete_graph(self, iri: str) -> None:
        with self._lock:
            self._graphs.pop(iri, None)

    async def get_graph(self, iri: str) -> GraphRecord | None:
        with self._lock:
            return self._graphs.get(iri)

    async def list_graphs(self, query: CatalogQuery) -> CatalogPage:
        key = graph_sort_key(query.sort)
        with self._lock:
            rows = sorted(self._graphs.values(), key=key, reverse=query.descending)
        return _page(rows, query, lambda r: r.iri, (lambda r: r.label, lambda r: r.iri))

    async def replace_graphs(self, records: Iterable[GraphRecord]) -> None:
        fresh = {record.iri: record for record in records}
        with self._lock:
            self._graphs = fresh

    async def upsert_ontology(self, record: OntologyRecord) -> None:
        with self._lock:
            self._ontologies[record.path] = record

    async def delete_ontology(self, path: str) -> None:
        with self._lock:
            self._ontologies.pop(path, None)

    async def get_ontology(self, path: str) -> OntologyRecord | None:
        with self._lock:
            return self._ontologies.get(path)

    async def list_ontologies(self, query: CatalogQuery) -> CatalogPage:
        key = ontology_sort_key(query.sort)
        with self._lock:
            rows = sorted(self._ontologies.values(), key=key, reverse=query.descending)
        return _page(rows, query, lambda r: r.path, (lambda r: r.name, lambda r: r.path))

    async def replace_ontologies(self, records: Iterable[OntologyRecord]) -> None:
        fresh = {record.path: record for record in records}
        with self._lock:
            self._ontologies = fresh


class InMemoryGraphStats(IGraphStatsReadModel):
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stats: dict[str, GraphStats] = {}

    async def write(self, stats: GraphStats) -> None:
        with self._lock:
            self._stats[stats.subject] = replace(stats, data=dict(stats.data))

    async def read(self, subjects: Iterable[str]) -> dict[str, GraphStats]:
        wanted = set(subjects)
        with self._lock:
            return {s: v for s, v in self._stats.items() if s in wanted}

    async def computed_at(self, subject: str) -> datetime | None:
        with self._lock:
            found = self._stats.get(subject)
        return found.computed_at if found else None

    async def delete(self, subject: str) -> None:
        with self._lock:
            self._stats.pop(subject, None)

    async def subjects(self, kind: StatsKind) -> set[str]:
        with self._lock:
            return {s for s, v in self._stats.items() if v.kind == kind}


def term_order(term: GraphTerm) -> tuple:
    """Classes first, then A-Z, IAM's permissions after the others, then the names that are
    dates (instants)."""
    dated = re.match(r"\d{4}-\d{2}-\d{2}", term.label) is not None
    permission = term.iri.startswith(PERMISSION_NAMESPACE)
    return (term.kind != CLASS, dated, permission, term.label.casefold(), term.iri, term.graph)


def term_matches(term: GraphTerm, query: TermQuery) -> bool:
    needle = query.text.strip().casefold()
    return (
        term.graph in query.graphs
        and (not query.kinds or term.kind in query.kinds)
        and (not query.types or term.type in query.types or term.iri in query.types)
        and (not needle or needle in term.label.casefold() or needle in term.iri.casefold())
    )


class InMemoryGraphTermIndex(IGraphTermIndex):
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._terms: dict[str, dict[tuple[str, str], GraphTerm]] = {}

    async def index(self, graph: str, terms: Iterable[GraphTerm]) -> None:
        fresh = {(t.iri, t.kind): replace(t, graph=graph) for t in storable_terms(terms)}
        with self._lock:
            self._terms[graph] = fresh

    async def remove(self, graph: str) -> None:
        with self._lock:
            self._terms.pop(graph, None)

    async def search(self, query: TermQuery) -> list[GraphTerm]:
        if not query.graphs or query.limit <= 0:
            return []
        with self._lock:
            found = [
                term
                for graph in query.graphs
                for term in self._terms.get(graph, {}).values()
                if term_matches(term, query)
            ]
        return sorted(found, key=term_order)[query.offset : query.offset + query.limit]

    async def graphs(self) -> set[str]:
        with self._lock:
            return {graph for graph, terms in self._terms.items() if terms}


__all__ = [
    "InMemoryGraphCatalog",
    "InMemoryGraphStats",
    "InMemoryGraphTermIndex",
    "graph_sort_key",
    "ontology_sort_key",
    "term_matches",
    "term_order",
]

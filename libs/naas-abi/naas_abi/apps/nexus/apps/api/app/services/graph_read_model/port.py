"""Ports of the graph read model (#1737, ADR ``docs/adr/20261202_graph_read_model.md``).

The triple store is the only source of truth for graphs and ontologies. The read model
is what the list, KPI and search paths of the Knowledge graph and Ontology pages read:
derived, rebuildable, never written by hand.

- ``IGraphCatalogReadModel``: the catalog rows (knowledge graphs, ontologies): upsert,
  delete, list, page, sort, filter;
- ``IGraphStatsReadModel``: the stats of one graph or one ontology, with ``computed_at``;
- ``IGraphTermIndex``: the classes and individuals of each graph (iri, label, type,
  graph), what search and autocompletion read.

What the read model is built from is reached through ``IGraphSource`` and
``IOntologySource`` (the triple store's ``TripleStoreService`` and the ontology
listing, behind adapters). What a write tells it goes through ``IGraphProjector``;
what a page reads through ``IGraphReadModelReader``: the graph and ontology services
know only these two.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Literal

GRAPH = "graph"
ONTOLOGY = "ontology"
StatsKind = Literal["graph", "ontology"]

# A term's kind in the index: a class used in a graph, or an individual of it.
CLASS = "class"
INDIVIDUAL = "individual"

# Sort keys of the catalogs. Anything else is refused by both adapters.
GRAPH_SORTS = ("label", "updated_at", "created_at", "role", "iri")
ONTOLOGY_SORTS = ("name", "module_name", "updated_at", "path")


class ReadModelQueryError(ValueError):
    """A read the read model cannot answer: an unknown sort key, a bad page."""


class ReadModelUnavailableError(RuntimeError):
    """The read model's store cannot be reached (the caller falls back to the source)."""


@dataclass(frozen=True)
class GraphRecord:
    """One ``KnowledgeGraph`` of the catalog, as the ``nexus`` graph records it."""

    iri: str
    label: str
    role: str = "unknown"
    description: str | None = None
    owner_workspace_id: str | None = None
    creator: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


@dataclass(frozen=True)
class OntologyRecord:
    """One ontology of the listing: a module's file, a remote module's, or one created in
    a workspace (``source``). ``path`` is what the pages name it by."""

    path: str
    name: str
    module_name: str
    source: str = "module"
    module_key: str = ""
    iri: str | None = None
    label: str | None = None
    description: str | None = None
    file_path: str | None = None
    workspace_id: str | None = None
    creator: str | None = None
    license: str | None = None
    contributors: tuple[str, ...] = ()
    imports: tuple[str, ...] = ()
    date: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


# Raised when a graph's snapshot gains a part (3: ``temporal`` and its ``by_region``, #2028): the
# start counts again, once, the graphs whose stats were written before.
GRAPH_STATS_VERSION = 3


@dataclass(frozen=True)
class GraphStats:
    """What a graph's or an ontology's page counts, with when it was computed.

    For a graph: ``triples``, ``instances``, ``classes``, ``predicates``, ``labeled``
    (labelled instances) and ``data``, the whole snapshot (counts by class, relations,
    literal values, what could not be read). For an ontology: ``classes`` and the
    declarations, label, definition and example coverage in ``data``."""

    subject: str
    kind: StatsKind
    computed_at: datetime
    triples: int | None = None
    instances: int | None = None
    classes: int | None = None
    predicates: int | None = None
    labeled: int | None = None
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class GraphTerm:
    """A class used in a graph or an individual of it. ``type`` is an individual's
    class (or ``owl:Class`` for a class), ``type_label`` its label; ``instances`` a
    class's count of individuals in the graph."""

    graph: str
    iri: str
    kind: str
    label: str
    type: str = ""
    type_label: str = ""
    instances: int = 0


# The sizes of the read model's text columns (migration 0077): a label, an IRI.
LABEL_SIZE = 1024
IRI_SIZE = 2048


def fit(text: str, size: int = LABEL_SIZE) -> str:
    """``text`` as a column of ``size`` characters holds it: cut, an ellipsis last."""
    return text if len(text) <= size else text[: size - 1] + "…"


def storable_terms(terms: Iterable[GraphTerm]) -> list[GraphTerm]:
    """The terms the index keeps, one per (iri, kind), the last given winning. Labels are
    cut to their column; a type longer than its column is dropped (the term stays, untyped);
    a term whose IRI is longer than its column is left out, as nothing could find it by
    it. A graph's data is anyone's: a literal label of several kilobytes is not an error."""
    kept: dict[tuple[str, str], GraphTerm] = {}
    for term in terms:
        if len(term.iri) > IRI_SIZE:
            continue
        kept[(term.iri, term.kind)] = replace(
            term,
            label=fit(term.label),
            type=term.type if len(term.type) <= IRI_SIZE else "",
            type_label=fit(term.type_label),
        )
    return list(kept.values())


@dataclass(frozen=True)
class CatalogQuery:
    """A page of a catalog. ``subjects`` narrows it to those IRIs (graphs) or paths
    (ontologies): the caller's readable ones; ``None`` is every row (trusted reads)."""

    subjects: frozenset[str] | None = None
    search: str = ""
    sort: str = ""
    descending: bool = False
    offset: int = 0
    limit: int | None = None


@dataclass(frozen=True)
class CatalogPage:
    items: list[Any]
    total: int


@dataclass(frozen=True)
class TermQuery:
    """A search of the index: ``text`` in a term's label or IRI, in ``graphs`` only (the
    caller's readable ones; never all of them), optionally of ``kinds`` and of the
    classes ``types``."""

    text: str
    graphs: frozenset[str]
    kinds: frozenset[str] = frozenset()
    types: frozenset[str] = frozenset()
    limit: int = 30
    #: Terms skipped first: a listing (no text, ``kinds`` given) pages A-Z.
    offset: int = 0


# ── Driven ports: where the read model is kept ─────────────────────────────────────


class IGraphCatalogReadModel(ABC):
    """The catalog rows: knowledge graphs and ontologies."""

    @abstractmethod
    async def upsert_graph(self, record: GraphRecord) -> None: ...

    @abstractmethod
    async def delete_graph(self, iri: str) -> None:
        """No row is no error."""

    @abstractmethod
    async def get_graph(self, iri: str) -> GraphRecord | None: ...

    @abstractmethod
    async def list_graphs(self, query: CatalogQuery) -> CatalogPage:
        """``GraphRecord`` items, sorted (``GRAPH_SORTS``, label by default) and paged."""

    @abstractmethod
    async def replace_graphs(self, records: Iterable[GraphRecord]) -> None:
        """Make the graph rows exactly ``records`` (a rebuild)."""

    @abstractmethod
    async def upsert_ontology(self, record: OntologyRecord) -> None: ...

    @abstractmethod
    async def delete_ontology(self, path: str) -> None: ...

    @abstractmethod
    async def get_ontology(self, path: str) -> OntologyRecord | None: ...

    @abstractmethod
    async def list_ontologies(self, query: CatalogQuery) -> CatalogPage:
        """``OntologyRecord`` items, sorted (``ONTOLOGY_SORTS``, module then name by
        default) and paged."""

    @abstractmethod
    async def replace_ontologies(self, records: Iterable[OntologyRecord]) -> None: ...


class IGraphStatsReadModel(ABC):
    """The stats of graphs and ontologies, each with ``computed_at``."""

    @abstractmethod
    async def write(self, stats: GraphStats) -> None:
        """Replace the stats of ``stats.subject``."""

    @abstractmethod
    async def read(self, subjects: Iterable[str]) -> dict[str, GraphStats]:
        """The stats of those subjects that have some."""

    @abstractmethod
    async def computed_at(self, subject: str) -> datetime | None: ...

    @abstractmethod
    async def delete(self, subject: str) -> None: ...

    @abstractmethod
    async def subjects(self, kind: StatsKind) -> set[str]:
        """Every subject of ``kind`` with stats (a rebuild prunes the others)."""


class IGraphTermIndex(ABC):
    """The classes and individuals of each graph, for search and autocompletion."""

    @abstractmethod
    async def index(self, graph: str, terms: Iterable[GraphTerm]) -> None:
        """Make ``graph``'s terms exactly ``terms``."""

    @abstractmethod
    async def remove(self, graph: str) -> None: ...

    @abstractmethod
    async def search(self, query: TermQuery) -> list[GraphTerm]:
        """Classes first, then individuals, each by label, the names that are dates after the
        others, then IAM's permissions; at most ``query.limit``."""

    @abstractmethod
    async def graphs(self) -> set[str]:
        """Every graph with indexed terms."""


# ── Driven ports: what the read model is built from ────────────────────────────────


class IGraphSource(ABC):
    """The graphs as the triple store holds them. Blocking calls: run off the loop."""

    @abstractmethod
    def knowledge_graphs(self) -> list[GraphRecord]:
        """Every ``KnowledgeGraph`` record of the catalog."""

    @abstractmethod
    def knowledge_graph(self, iri: str) -> GraphRecord | None:
        """The record of ``iri``, else None (gone, or never registered)."""

    @abstractmethod
    def stats(self, iri: str) -> GraphStats:
        """Count the graph ``iri`` (full scans: the background's alone)."""

    @abstractmethod
    def terms(self, iri: str) -> list[GraphTerm]:
        """The classes and individuals of ``iri``."""


class IOntologySource(ABC):
    """The ontologies as the modules and the registry list them. Blocking calls."""

    @abstractmethod
    def ontologies(self) -> list[OntologyRecord]:
        """Every ontology, module, remote and created."""

    @abstractmethod
    def ontology(self, path: str) -> OntologyRecord | None: ...

    @abstractmethod
    def stats(self, path: str) -> GraphStats:
        """Declarations and their label, definition and example coverage."""

    @abstractmethod
    def modified_at(self, record: OntologyRecord) -> datetime | None:
        """When the ontology last changed, as far as its source can tell (a module
        file's modification time, a created one's last edit); ``None`` when unknown.
        A rebuild counts an ontology again when it changed after its stats."""


class IReadModelJobs(ABC):
    """Starts the reconciliation as an Orchestrations job."""

    @abstractmethod
    async def start(self, actor_id: str, payload: dict[str, Any]) -> str:
        """Start a run as ``actor_id``; its run id. Raises ``ReadModelJobsUnavailable``."""

    @abstractmethod
    async def recent(self, limit: int) -> list[Any]:
        """The latest runs, newest first. Raises ``ReadModelJobsUnavailable``."""


class ReadModelJobsUnavailable(RuntimeError):
    """The job cannot be started here (no NATS jobs host): the caller runs it inline."""


# ── Driving ports: what the graph and ontology services use ────────────────────────


@dataclass(frozen=True)
class RebuildReport:
    graphs: int
    ontologies: int
    stats: int
    terms: int
    removed: int
    failed: list[str]
    started_at: datetime
    finished_at: datetime


class IGraphProjector(ABC):
    """What a successful write tells the read model. Never raises: a projection that
    fails is logged, the write stands, the reconciliation repairs the row."""

    @abstractmethod
    async def graph_written(self, iri: str) -> None:
        """A graph's record was made or changed: project it, count it later."""

    @abstractmethod
    async def graph_removed(self, iri: str) -> None: ...

    @abstractmethod
    async def graph_data_changed(self, iri: str) -> None:
        """A graph's content changed: count it and index it again (debounced)."""

    @abstractmethod
    def store_changed(self, iri: str) -> None:
        """The triple store wrote a graph, in any process (its insert, delete, clear,
        create and drop events): count it again, debounced. From any thread."""

    @abstractmethod
    async def recount_graph(self, iri: str) -> GraphStats:
        """Count a graph again now, as someone asks. Raises."""

    @abstractmethod
    def ontology_written(self, path: str) -> None:
        """An ontology was made or changed (the registry's blocking calls)."""

    @abstractmethod
    def ontology_removed(self, path: str) -> None: ...


class IGraphReadModelReader(ABC):
    """What the pages read. ``None`` from a catalog read means "not built yet": the
    caller reads the source as before."""

    @abstractmethod
    async def graph_catalog(self) -> list[GraphRecord] | None: ...

    @abstractmethod
    async def ontology_catalog(self) -> list[OntologyRecord] | None: ...

    @abstractmethod
    async def stats(self, subjects: Iterable[str], kind: StatsKind) -> dict[str, GraphStats]:
        """The stats there are; the missing ones are counted in the background."""

    @abstractmethod
    async def search(self, query: TermQuery) -> list[GraphTerm]: ...


__all__ = [
    "CLASS",
    "GRAPH",
    "GRAPH_SORTS",
    "INDIVIDUAL",
    "ONTOLOGY",
    "ONTOLOGY_SORTS",
    "CatalogPage",
    "CatalogQuery",
    "GraphRecord",
    "GraphStats",
    "GraphTerm",
    "IGraphCatalogReadModel",
    "IGraphProjector",
    "IGraphReadModelReader",
    "IGraphSource",
    "IGraphStatsReadModel",
    "IGraphTermIndex",
    "IOntologySource",
    "IReadModelJobs",
    "OntologyRecord",
    "ReadModelJobsUnavailable",
    "ReadModelQueryError",
    "ReadModelUnavailableError",
    "RebuildReport",
    "StatsKind",
    "TermQuery",
]

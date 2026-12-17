"""What a directory's curators decide about its people: display labels and merges.

    curation graph (one per workspace)  ->  Curation  ->  apply_curation(tables)

An import replaces its own graph whole (each newer LinkedIn export rewrites its
owner's graph), so a curator's decision cannot live there: the next import
would take it away. It lives in the workspace's curation graph, which only this
module writes, and is applied over the people tables every graph produced:

- a display label (``abi:display_label``) replaces the name a person is shown
  under. The name their source gave (``rdfs:label``, ``linkedin:profile_name``),
  their IRI and their LinkedIn URL are left as they are, and both names stay
  searchable;
- a merge (``abi:mergedInto``, with ``owl:sameAs``) folds a duplicate into the
  person kept: one row in search, the sections of both without repeats, their
  connections re-pointed without duplicates or a connection to oneself, and
  the duplicate's slug resolving to the person kept. The import reuses the
  person kept (``import_redirects``).

Every decision is also recorded as a ``prov:Activity``: what it did, to whom,
who did it and when. A curation is per workspace: what one workspace decides
does not change what another one shows.
"""

from __future__ import annotations

import re
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from naas_abi_core import logger
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts import (
    datasets as ds,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts.memory_people_store import (
    MemoryPeopleStore,
    PeopleStore,
)
from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts.text import (
    words,
)
from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import DCTERMS, OWL, PROV, RDF, RDFS, XSD

ABI = Namespace("http://ontology.naas.ai/abi/")
LINKEDIN = Namespace("http://ontology.naas.ai/abi/linkedin/")

# Where a workspace's curation is kept, unless the instance names its own
# (``data.curation_graph``). Per instance namespace too: two People apps in one
# workspace are two directories, and curate separately.
DEFAULT_GRAPH_TEMPLATE = (
    "http://ontology.naas.ai/graph/{workspace_id}/{namespace}/curation"
)
# How long a curation read is taken as current. Past it, the copy kept is still
# answered and a background read replaces it (load_curation): no request waits
# for the triple store. A write replaces it at once in the process that made
# it; another API worker sees it after about this many seconds.
CACHE_SECONDS = 5.0
LABEL_MAX = 200
# Columns a merge never copies from the duplicate onto the person kept.
_NOT_FILLED = frozenset({"slug", "iri", "search_text", "full_name", "profile_name"})
_SAFE_ID = re.compile(r"[^A-Za-z0-9_-]")
# An IRI that may go between <> in a SPARQL query as it is.
_PLAIN_IRI = re.compile(r'^[^\s<>"{}|^`\\]+$')


class CurationError(ValueError):
    """A curation the directory cannot record (a cycle, a missing person)."""


# --- The curation, read --------------------------------------------------


@dataclass(frozen=True)
class MergeRecord:
    merged_slug: str
    canonical_slug: str
    merged_iri: str
    canonical_iri: str


@dataclass(frozen=True)
class Curation:
    """Labels and merges by slug, as the curation graph states them."""

    labels: dict[str, str] = field(default_factory=dict)
    profile_names: dict[str, str] = field(default_factory=dict)
    merges: dict[str, MergeRecord] = field(default_factory=dict)
    iris: dict[str, str] = field(default_factory=dict)

    @property
    def is_empty(self) -> bool:
        return not (self.labels or self.profile_names or self.merges)

    @property
    def fingerprint(self) -> str:
        return repr(
            (
                sorted(self.labels.items()),
                sorted(self.profile_names.items()),
                sorted(
                    (slug, record.canonical_slug)
                    for slug, record in self.merges.items()
                ),
            )
        )

    def canonical_slug(self, slug: str) -> str:
        """The slug *slug* resolves to: itself, or the person it was merged into."""
        seen = {slug}
        while slug in self.merges:
            target = self.merges[slug].canonical_slug
            if target in seen:
                break
            seen.add(target)
            slug = target
        return slug

    def merged_into(self, slug: str) -> list[str]:
        """Every slug that resolves to *slug*, apart from itself."""
        return sorted(
            other
            for other in self.merges
            if other != slug and self.canonical_slug(other) == slug
        )


EMPTY = Curation()


def curation_from_graph(graph: Graph) -> Curation:
    """The decisions a curation graph states.

    A person is named there by their IRI, with the slug the directory knows
    them by: the tables are keyed by slug, the graphs by IRI.
    """
    slug_of: dict[Any, str] = {
        subject: str(value)
        for subject, value in graph.subject_objects(ABI.profile_slug)
        if isinstance(subject, URIRef)
    }
    labels = {
        slug_of[subject]: str(value)
        for subject, value in graph.subject_objects(ABI.display_label)
        if subject in slug_of and str(value).strip()
    }
    profile_names = {
        slug_of[subject]: str(value)
        for subject, value in graph.subject_objects(LINKEDIN.profile_name)
        if subject in slug_of and str(value).strip()
    }
    merges = {
        slug_of[merged]: MergeRecord(
            merged_slug=slug_of[merged],
            canonical_slug=slug_of[canonical],
            merged_iri=str(merged),
            canonical_iri=str(canonical),
        )
        for merged, canonical in graph.subject_objects(ABI.mergedInto)
        if merged in slug_of and canonical in slug_of and merged != canonical
    }
    return Curation(
        labels=labels,
        profile_names=profile_names,
        merges=merges,
        iris={slug: str(iri) for iri, slug in slug_of.items()},
    )


# --- Where the curation is kept ------------------------------------------


def curation_graph_iri(config: dict[str, Any], workspace_id: str) -> str:
    """The workspace's curation graph for this instance."""
    data = config["data"]
    template = data.get("curation_graph") or DEFAULT_GRAPH_TEMPLATE
    return template.format(
        workspace_id=_SAFE_ID.sub("_", workspace_id),
        namespace=data["namespace"],
    )


# What a curation decides. Reading a curation graph reads these only: every
# change also adds a prov:Activity, a history that grows with each edit and
# that neither the directory nor a change needs.
DECISIONS = (
    ABI.profile_slug,
    ABI.display_label,
    LINKEDIN.profile_name,
    ABI.mergedInto,
    OWL.sameAs,
)


class CurationRepository(Protocol):
    """Reads a curation graph's decisions, and changes it a set of triples at a time."""

    def read(self, graph_iri: str) -> Graph: ...

    def change(self, graph_iri: str, *, remove: Graph, add: Graph) -> None: ...


class MemoryCurationRepository:
    """Curation graphs in memory: tests, and a dev server without a store."""

    def __init__(self) -> None:
        self.graphs: dict[str, Graph] = {}

    def read(self, graph_iri: str) -> Graph:
        copy = Graph()
        graph = self.graphs.get(graph_iri, Graph())
        for predicate in DECISIONS:
            for triple in graph.triples((None, predicate, None)):
                copy.add(triple)
        return copy

    def change(self, graph_iri: str, *, remove: Graph, add: Graph) -> None:
        graph = self.graphs.setdefault(graph_iri, Graph())
        for triple in remove:
            graph.remove(triple)
        for triple in add:
            graph.add(triple)


class TripleStoreCurationRepository:
    """Curation graphs in the platform's triple store."""

    def __init__(self, store: Any) -> None:
        self._store = store

    def read(self, graph_iri: str) -> Graph:
        predicates = " ".join(f"<{predicate}>" for predicate in DECISIONS)
        graph = Graph()
        for triple in self._store.query(
            f"CONSTRUCT {{ ?s ?p ?o }} WHERE {{ GRAPH <{graph_iri}> "
            f"{{ VALUES ?p {{ {predicates} }} ?s ?p ?o }} }}"
        ):
            graph.add(triple)
        return graph

    def change(self, graph_iri: str, *, remove: Graph, add: Graph) -> None:
        if len(remove):
            self._store.remove(remove, graph_name=URIRef(graph_iri))
        if len(add):
            self._store.insert(add, graph_name=URIRef(graph_iri))


def find_person_iri(
    triple_store: Any, graph_iris: Sequence[str], slug: str
) -> str | None:
    """The IRI of the person listed under *slug* in one of *graph_iris*.

    One indexed lookup in the triple store, for a dataset written before people
    carried their IRI: the graphs are never loaded for it.
    """
    graphs = [iri for iri in graph_iris if _PLAIN_IRI.match(iri)]
    if not graphs:
        return None
    values = " ".join(f"<{iri}>" for iri in graphs)
    typed = Literal(slug, datatype=XSD.string).n3()
    plain = Literal(slug).n3()
    query = (
        f"SELECT ?person WHERE {{ VALUES ?g {{ {values} }} GRAPH ?g {{ "
        f"{{ ?person <{ABI.profile_slug}> {typed} }} UNION "
        f"{{ ?person <{ABI.profile_slug}> {plain} }} }} }} LIMIT 1"
    )
    for row in triple_store.query(query):
        person = row[0]
        if isinstance(person, URIRef):
            return str(person)
    return None


_repository: CurationRepository | None = None
_cache: dict[str, tuple[float, Curation]] = {}
_cache_lock = threading.Lock()
# Graphs a background read is refreshing, and how many times each was written
# to here: a refresh that read before a write must not replace what it wrote.
_refreshing: set[str] = set()
_generation: dict[str, int] = {}


def set_repository(repository: CurationRepository | None) -> None:
    """Use *repository* instead of the triple store (tests, dev server)."""
    global _repository
    _repository = repository
    with _cache_lock:
        _cache.clear()
        _generation.clear()


def repository() -> CurationRepository:
    if _repository is not None:
        return _repository
    # Imported here: the resolver imports the dataset machinery, which this
    # module's pure functions do not need.
    from naas_abi_marketplace.domains.intelligence.modules.people.apps.people.scripts.people_resolver import (
        _triple_store,
    )

    return TripleStoreCurationRepository(_triple_store())


def load_curation(graph_iri: str) -> Curation:
    """The curation of *graph_iri*. No request waits for the triple store once
    it has been read: after ``CACHE_SECONDS`` the copy kept is still answered,
    and a background read replaces it (another worker's change shows within
    about that long). Only the first read of a graph is waited for.
    """
    now = time.monotonic()
    with _cache_lock:
        cached = _cache.get(graph_iri)
        if cached is not None:
            fresh_until, curation = cached
            if fresh_until <= now and graph_iri not in _refreshing:
                _refreshing.add(graph_iri)
                threading.Thread(
                    target=_refresh_quietly,
                    args=(graph_iri,),
                    name="people-curation-refresh",
                    daemon=True,
                ).start()
            return curation
    return _read(graph_iri)


def _read(graph_iri: str) -> Curation:
    with _cache_lock:
        generation = _generation.get(graph_iri, 0)
    try:
        curation = curation_from_graph(repository().read(graph_iri))
    finally:
        with _cache_lock:
            _refreshing.discard(graph_iri)
    with _cache_lock:
        if _generation.get(graph_iri, 0) == generation:
            _cache[graph_iri] = (time.monotonic() + CACHE_SECONDS, curation)
    return curation


def _refresh_quietly(graph_iri: str) -> None:
    try:
        _read(graph_iri)
    except Exception as exc:  # noqa: BLE001 - the copy kept is still answered
        logger.warning(f"people curation: could not refresh {graph_iri}: {exc}")


def invalidate(graph_iri: str) -> None:
    with _cache_lock:
        _cache.pop(graph_iri, None)
        _generation[graph_iri] = _generation.get(graph_iri, 0) + 1


# --- The curation, applied -----------------------------------------------


def _with_words(search_text: str | None, *values: Any) -> str:
    """*search_text* with the words of *values* it does not hold yet."""
    collected = (search_text or "").split()
    seen = set(collected)
    for value in values:
        for word in words(value):
            if word not in seen:
                seen.add(word)
                collected.append(word)
    return " ".join(collected)


# What makes two rows of a section one statement, once two records are one
# person: the same job, the same degree, the same skill. A row is kept from the
# person kept when both state it; it is filled from the duplicate where empty.
SAME_ROW = {
    "experience": ("organization", "client", "title", "start_date", "end_date"),
    "education": ("school", "degree", "field_of_study", "start_date", "end_date"),
    "skills": ("skill_name",),
    "certifications": ("name", "issuer", "issued"),
    "languages": ("name",),
    "recommendations": ("author_name", "written_on", "content"),
    "interests": ("name",),
    "sources": ("source_url",),
}


def _fold(value: Any) -> str:
    return " ".join(words(value)) if value not in (None, "") else ""


def _row_key(row: dict[str, Any], logical: str) -> tuple[Any, ...]:
    columns = SAME_ROW.get(logical)
    if columns is None:
        columns = tuple(
            sorted(key for key in row if key not in ("slug", "seq", "group_seq"))
        )
    return tuple(_fold(row.get(column)) for column in columns)


def _merge_children(rows: list[dict[str, Any]], logical: str) -> list[dict[str, Any]]:
    """One person's rows of one section, the kept person's first, without repeats."""
    kept: list[dict[str, Any]] = []
    seen: dict[tuple[Any, ...], dict[str, Any]] = {}
    for row in rows:
        key = _row_key(row, logical)
        first = seen.get(key)
        if first is not None:
            for column, value in row.items():
                if first.get(column) in (None, "") and value not in (None, ""):
                    first[column] = value
            continue
        seen[key] = row
        kept.append(row)
    if logical == "skills":
        return kept
    groups: dict[Any, int] = {}
    for seq, row in enumerate(kept):
        row["seq"] = seq
        if "group_seq" in row:
            # Roles at one employer stay under one heading, whichever record
            # stated them.
            row["group_seq"] = groups.setdefault(
                row.get("organization") or f"#{seq}", len(groups)
            )
    return kept


def apply_curation(
    tables: dict[str, list[dict[str, Any]]], curation: Curation
) -> dict[str, list[dict[str, Any]]]:
    """*tables* as the curators left them. The input is not modified."""
    if curation.is_empty:
        return tables
    canonical = curation.canonical_slug
    people = tables.get("people", [])
    listed = {row.get("slug") for row in people}

    result: dict[str, dict[str, Any]] = {}
    merged_from: dict[str, list[str]] = {}
    # The people kept first, so a duplicate fills only what they left empty.
    for row in sorted(people, key=lambda row: canonical(row["slug"]) != row["slug"]):
        slug = row["slug"]
        target = canonical(slug)
        if target == slug:
            result[slug] = dict(row)
            continue
        merged_from.setdefault(target, []).append(slug)
        kept = result.get(target)
        if kept is None:
            # The person kept is not listed here (a graph this workspace no
            # longer reads): the duplicate stands in for them, under their slug.
            kept = result[target] = {**row, "slug": target}
            if target not in listed:
                kept["iri"] = curation.iris.get(target) or row.get("iri")
            continue
        for column, value in row.items():
            if column in _NOT_FILLED or value in (None, ""):
                continue
            if kept.get(column) in (None, ""):
                kept[column] = value
        kept["search_text"] = _with_words(
            kept.get("search_text"), *str(row.get("search_text") or "").split()
        )

    for slug, label in curation.labels.items():
        labelled = result.get(canonical(slug))
        if labelled is None:
            continue
        labelled["full_name"] = label
        labelled["label_edited"] = True
        labelled["search_text"] = _with_words(labelled.get("search_text"), label)
    for slug, name in curation.profile_names.items():
        named = result.get(canonical(slug))
        if named is None:
            continue
        named["profile_name"] = name
        named["search_text"] = _with_words(named.get("search_text"), name)
    for slug, sources in merged_from.items():
        if slug in result:
            result[slug]["merged_from"] = sorted(sources)

    curated: dict[str, list[dict[str, Any]]] = {"people": list(result.values())}
    for logical, rows in tables.items():
        if logical == "people":
            continue
        if logical in ds.SHARED_TABLES:
            curated[logical] = _curated_connections(rows, canonical)
            continue
        if not merged_from:
            curated[logical] = rows
            continue
        by_slug: dict[str, list[tuple[bool, int, dict[str, Any]]]] = {}
        others: list[dict[str, Any]] = []
        for row in rows:
            original = str(row.get("slug"))
            target = canonical(original)
            if target in merged_from:
                # The person kept first, then the duplicates, each in its order.
                by_slug.setdefault(target, []).append(
                    (
                        original != target,
                        int(row.get("seq") or 0),
                        {**row, "slug": target},
                    )
                )
            else:
                others.append(row)
        merged_rows = [
            row
            for items in by_slug.values()
            for row in _merge_children(
                [item for *_, item in sorted(items, key=lambda i: (i[0], i[1]))],
                logical,
            )
        ]
        curated[logical] = others + merged_rows
    return curated


def _curated_connections(
    rows: list[dict[str, Any]], canonical: Any
) -> list[dict[str, Any]]:
    """Connections between the people kept: no repeats, nobody connected to themselves."""
    pairs: dict[tuple[str, str], Any] = {}
    for row in rows:
        slug = canonical(str(row.get("slug")))
        peer = canonical(str(row.get("peer_slug")))
        if slug == peer:
            continue
        key = (slug, peer)
        connected_on = row.get("connected_on")
        earlier = connected_on and (
            pairs.get(key) is None or str(connected_on) < str(pairs[key])
        )
        if key not in pairs or earlier:
            pairs[key] = connected_on
    return [
        {"slug": slug, "peer_slug": peer, "connected_on": connected_on}
        for (slug, peer), connected_on in pairs.items()
    ]


_curated_cache: OrderedDict[tuple[int, str], tuple[Any, MemoryPeopleStore]] = (
    OrderedDict()
)
_CURATED_MAX = 32


def curated_store(
    store: PeopleStore, config: dict[str, Any], curation: Curation
) -> PeopleStore:
    """*store* with *curation* applied, kept while both are unchanged.

    A workspace's store is in memory (its graphs' datasets, merged); another
    store is returned as it is, uncurated.
    """
    if curation.is_empty or not isinstance(store, MemoryPeopleStore):
        return store
    key = (id(store), curation.fingerprint)
    with _cache_lock:
        cached = _curated_cache.get(key)
        if cached is not None and cached[0] is store:
            _curated_cache.move_to_end(key)
            return cached[1]
    curated = MemoryPeopleStore(apply_curation(store.tables, curation), config)
    with _cache_lock:
        _curated_cache[key] = (store, curated)
        while len(_curated_cache) > _CURATED_MAX:
            _curated_cache.popitem(last=False)
    return curated


# --- The curation, changed -----------------------------------------------


@dataclass(frozen=True)
class PersonRef:
    """A person as the curation names them: their IRI and their slug."""

    iri: str
    slug: str


def _activity(
    graph_iri: str, kind: str, label: str, people: Iterable[PersonRef], user_id: str
) -> Graph:
    graph = Graph()
    activity = URIRef(f"{graph_iri}/activity/{kind}/{uuid.uuid4()}")
    graph.add((activity, RDF.type, PROV.Activity))
    graph.add((activity, RDFS.label, Literal(label)))
    graph.add((activity, DCTERMS.type, Literal(kind)))
    graph.add((activity, DCTERMS.creator, Literal(user_id)))
    graph.add(
        (
            activity,
            PROV.endedAtTime,
            Literal(datetime.now(UTC).replace(tzinfo=None), datatype=XSD.dateTime),
        )
    )
    for person in people:
        graph.add((activity, PROV.used, URIRef(person.iri)))
    return graph


def _named(graph: Graph, person: PersonRef) -> None:
    graph.add(
        (
            URIRef(person.iri),
            ABI.profile_slug,
            Literal(person.slug, datatype=XSD.string),
        )
    )


def label_change(
    current: Graph,
    graph_iri: str,
    person: PersonRef,
    label: str | None,
    *,
    user_id: str,
) -> tuple[Graph, Graph]:
    """Set *person*'s display label, or take it back to their source's name.

    Returns the triples to remove from the curation graph and those to add.
    """
    remove = Graph()
    for triple in current.triples((URIRef(person.iri), ABI.display_label, None)):
        remove.add(triple)
    text = (label or "").strip()
    add = Graph()
    if text:
        _named(add, person)
        add.add(
            (URIRef(person.iri), ABI.display_label, Literal(text, datatype=XSD.string))
        )
    description = (
        f"Display label of {person.slug} set to {text}"
        if text
        else f"Display label of {person.slug} reset to its source's name"
    )
    add += _activity(graph_iri, "display_label", description, [person], user_id)
    return remove, add


def merge_change(
    current: Graph,
    graph_iri: str,
    *,
    keep: PersonRef,
    merge: PersonRef,
    label: str | None,
    profile_name: str | None,
    user_id: str,
) -> tuple[Graph, Graph]:
    """Merge *merge* into *keep*, with the label and source name the curator chose.

    ``label`` None keeps *keep*'s label; ``profile_name`` None keeps the source
    name the directory already shows for them.
    """
    curation = curation_from_graph(current)
    if curation.canonical_slug(keep.slug) == merge.slug or keep.slug == merge.slug:
        raise CurationError(f"{keep.slug} is already {merge.slug}")
    remove = Graph()
    add = Graph()
    _named(add, keep)
    _named(add, merge)
    add.add((URIRef(merge.iri), ABI.mergedInto, URIRef(keep.iri)))
    add.add((URIRef(merge.iri), OWL.sameAs, URIRef(keep.iri)))
    # The duplicate's own decisions go: the person kept is who is shown.
    for predicate in (ABI.display_label, LINKEDIN.profile_name):
        for triple in current.triples((URIRef(merge.iri), predicate, None)):
            remove.add(triple)
    if label is not None and label.strip():
        for triple in current.triples((URIRef(keep.iri), ABI.display_label, None)):
            remove.add(triple)
        add.add(
            (
                URIRef(keep.iri),
                ABI.display_label,
                Literal(label.strip(), datatype=XSD.string),
            )
        )
    if profile_name is not None and profile_name.strip():
        for triple in current.triples((URIRef(keep.iri), LINKEDIN.profile_name, None)):
            remove.add(triple)
        add.add(
            (
                URIRef(keep.iri),
                LINKEDIN.profile_name,
                Literal(profile_name.strip(), datatype=XSD.string),
            )
        )
    add += _activity(
        graph_iri,
        "merge",
        f"{merge.slug} merged into {keep.slug}",
        [keep, merge],
        user_id,
    )
    return remove, add


def record(graph_iri: str, change: tuple[Graph, Graph]) -> Curation:
    """Write *change* to the curation graph and return the curation it leaves."""
    remove, add = change
    store = repository()
    store.change(graph_iri, remove=remove, add=add)
    invalidate(graph_iri)
    return load_curation(graph_iri)


# --- What a merge would do -----------------------------------------------

PREVIEW_SECTIONS = (
    "experience",
    "education",
    "skills",
    "certifications",
    "languages",
    "recommendations",
    "interests",
    "sources",
)


def _person_tables(
    store: PeopleStore, config: dict[str, Any], slugs: list[str]
) -> dict[str, list[dict[str, Any]]]:
    data = config["data"]
    people = ds.fetch_people(
        store,
        namespace=data["namespace"],
        table=data["tables"]["people"],
        where=f"slug IN ({ds.slug_list(slugs)})",
    )
    tables: dict[str, list[dict[str, Any]]] = {"people": people}
    for logical in (*PREVIEW_SECTIONS, "connections"):
        table = data["tables"].get(logical)
        if not table:
            continue
        grouped = ds.fetch_children(
            store,
            namespace=data["namespace"],
            table=table,
            slugs=slugs,
            order_by="skill_name"
            if logical == "skills"
            else "seq"
            if logical != "connections"
            else "peer_slug",
        )
        tables[logical] = [row for slug in slugs for row in grouped.get(slug, [])]
    return tables


def _summary(tables: dict[str, list[dict[str, Any]]], slug: str) -> dict[str, Any]:
    person = next(row for row in tables["people"] if row["slug"] == slug)
    counts = {
        logical: sum(1 for row in tables.get(logical, []) if row.get("slug") == slug)
        for logical in (*PREVIEW_SECTIONS, "connections")
    }
    return {
        "slug": slug,
        "full_name": person.get("full_name"),
        "profile_name": person.get("profile_name"),
        "headline": person.get("headline"),
        "organization": person.get("organization"),
        "photo_url": person.get("photo_url"),
        "label_edited": bool(person.get("label_edited")),
        "counts": counts,
    }


def merge_preview(
    store: PeopleStore,
    config: dict[str, Any],
    curation: Curation,
    *,
    keep: str,
    merge: str,
) -> dict[str, Any]:
    """Both people side by side, the choices to make, and the person a merge leaves."""
    tables = _person_tables(store, config, [keep, merge])
    found = {row["slug"] for row in tables["people"]}
    missing = [slug for slug in (keep, merge) if slug not in found]
    if missing:
        raise LookupError(f"No profile for {', '.join(missing)}")
    left, right = _summary(tables, keep), _summary(tables, merge)
    hypothetical = Curation(
        merges={
            merge: MergeRecord(
                merged_slug=merge, canonical_slug=keep, merged_iri="", canonical_iri=""
            )
        }
    )
    after = _summary(apply_curation(tables, hypothetical), keep)

    def options(*values: Any) -> list[str]:
        return list(dict.fromkeys(str(v) for v in values if v not in (None, "")))

    return {
        "keep": left,
        "merge": right,
        "after": after,
        "choices": {
            "label": options(left["full_name"], right["full_name"]),
            "profile_name": options(left["profile_name"], right["profile_name"]),
        },
        "already_merged": curation.canonical_slug(merge) == keep,
    }


# --- For the import ------------------------------------------------------


def import_redirects(curation: Curation) -> dict[str, Any]:
    """The pipeline's ``merged_people``: merged IRI -> the person kept.

    An import that meets a merged person (by their LinkedIn URL, or by the IRI
    it would mint) writes the person kept instead, so a merge is not undone
    by the next export.
    """
    from naas_abi_marketplace.domains.intelligence.modules.people.pipelines.ActOfConnectionsOnLinkedInExportPipeline import (
        KnownPerson,
    )

    return {
        record.merged_iri: KnownPerson(
            uri=record.canonical_iri, slug=record.canonical_slug
        )
        for record in curation.merges.values()
    }


def read_import_redirects(
    triple_store: Any, config: dict[str, Any], workspace_id: str
) -> dict[str, Any]:
    """``import_redirects`` of *workspace_id*'s curation, read from *triple_store*."""
    graph_iri = curation_graph_iri(config, workspace_id)
    try:
        graph = TripleStoreCurationRepository(triple_store).read(graph_iri)
    except Exception as exc:  # noqa: BLE001 - an import must not fail on this
        logger.warning(f"people curation: could not read {graph_iri}: {exc}")
        return {}
    return import_redirects(curation_from_graph(graph))

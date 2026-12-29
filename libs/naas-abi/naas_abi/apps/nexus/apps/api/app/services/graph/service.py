from __future__ import annotations

import asyncio
import contextvars
import hashlib
import os
import re
import shutil
import threading
import time
import uuid
import weakref
from collections.abc import Callable, Iterable
from concurrent.futures import Future, ThreadPoolExecutor, wait
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

from naas_abi import ABIModule
from naas_abi.apps.nexus.apps.api.app.services.coordination.runtime import INVALIDATION
from naas_abi.apps.nexus.apps.api.app.services.graph.access import (
    GraphAccessScope,
    workspace_graph_operation,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.secondary.nexus_catalog import (
    NexusCatalogStore,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.secondary.scoped_store import (
    WorkspaceGraphStore,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.graph__schema import (
    DiscoveryClassData,
    DiscoveryClassMetaData,
    DiscoveryClassObjectPropertyData,
    DiscoveryDataProperty,
    DiscoveryInspectorRelation,
    DiscoveryInstanceData,
    DiscoveryInstanceDetailData,
    DiscoveryPropertyData,
    DiscoveryRangeOptionData,
    DiscoveryRelationRowData,
    DiscoveryRelationTargetData,
    DiscoveryRelationTypeData,
    GraphAccessError,
    GraphAnalysisData,
    GraphConflictError,
    GraphDetailData,
    GraphEdgeData,
    GraphExportData,
    GraphInfoData,
    GraphKpisData,
    GraphNameInvalidError,
    GraphNameTakenError,
    GraphNetworkData,
    GraphNodeData,
    GraphOverviewData,
    GraphPackData,
    GraphProtectedError,
    GraphQuerySpecError,
    GraphServiceUnavailableError,
    IndividualTriple,
    IndividualValue,
    NetworkSchemaData,
    NetworkSchemaEdgeData,
    NetworkSchemaNodeData,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.paths import PathSearch, find_paths
from naas_abi.apps.nexus.apps.api.app.services.graph.query.sparql_safe import (
    sparql_iri,
    sparql_string_literal,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.read_ahead import read_ahead
from naas_abi.apps.nexus.apps.api.app.services.graph.timeline import (
    TimelineSearch,
    known_dates,
    timeline,
)
from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.port import (
    GRAPH,
    GRAPH_STATS_VERSION,
    GraphRecord,
    GraphStats,
    IGraphProjector,
    IGraphReadModelReader,
)
from naas_abi.apps.nexus.graph_policy_config import is_nexus_system_graph, is_platform_graph
from naas_abi.apps.nexus.ontology_iri import (
    InvalidGraphSlugError,
    graph_iri,
    graph_namespace,
    graph_slug,
)
from naas_abi.ontologies.modules.NexusPlatformOntology import KnowledgeGraph, KnowledgeGraphRole
from naas_abi_core import logger
from naas_abi_core.engine.call_context import (
    as_service_account,
    current_call_context,
    use_call_context,
)
from naas_abi_core.engine.nats_transfer import thread_frames
from naas_abi_core.services.cache.CacheFactory import CacheFactory
from naas_abi_core.services.cache.CachePort import DataType
from naas_abi_core.services.triple_store.adapters.triple_store_stream_codec import nt_line
from naas_abi_core.services.triple_store.TripleStoreService import TripleStoreService
from naas_abi_core.utils import rdf_upload
from rdflib import OWL, RDF, RDFS, XSD, Graph, Literal, Namespace, URIRef
from rdflib.query import ResultRow

_cache = CacheFactory.CacheFS_find_storage(subpath="nexus/graph")

# Uploads (``/analyze``, ``/import``): size cap at the route, time cap here.
GRAPH_UPLOAD_MAX_BYTES = 20 * 1024 * 1024
GRAPH_UPLOAD_PARSE_SECONDS = 60.0
# What a path search has past its own time limit, to end its last read and name what it found.
PATHS_GRACE_SECONDS = 5.0
# What one page of the timeline may take in all.
TIMELINE_SECONDS = 20.0

# New graphs are named ``<namespace>graph/<slug>`` (``ontology_iri``); the system
# graphs below and the graphs already made keep their IRIs.
ONTOLOGY_NAMESPACE = str(ABIModule.get_instance().configuration.nexus_config.ontology_base_uri)
GRAPH_BASE_URI = URIRef(graph_namespace(ONTOLOGY_NAMESPACE))
NEXUS_GRAPH_URI = URIRef("http://ontology.naas.ai/graph/nexus")
SCHEMA_GRAPH_URI = URIRef("http://ontology.naas.ai/graph/schema")

_PROTECTED_URIS = {SCHEMA_GRAPH_URI, NEXUS_GRAPH_URI}


class GraphReadModel(IGraphProjector, IGraphReadModelReader):
    """What the graph service needs of the read model: its two ports."""


# When a graph's record was made and last changed: what the graphs' list says "Updated".
DCTERMS_CREATED = URIRef("http://purl.org/dc/terms/created")
DCTERMS_MODIFIED = URIRef("http://purl.org/dc/terms/modified")
# A graph's logo in the Nexus graph: a URL (an upload's too), or a path in the storage.
GRAPH_LOGO = URIRef("http://ontology.naas.ai/nexus/logo")
GRAPH_LOGO_PATH = URIRef("http://ontology.naas.ai/nexus/logo_path")


def _logo_src(logo: str | None) -> str | None:
    """A graph's logo URL as a browser loads it: a module asset (``src/external/…``, as a
    workspace's logo may be) from the API's ``/modules/``, an upload (``/uploads/…``) from
    the API host, any other as it is."""
    if not logo:
        return None
    from naas_abi.apps.nexus.apps.api.app.utils.public_urls import (
        public_api_host,
        resolve_stored_asset_url,
    )

    if logo.startswith("/uploads/"):
        host = public_api_host()
        return f"{host.rstrip('/')}{logo}" if host else logo
    if logo.startswith("src/"):
        return resolve_stored_asset_url(logo)
    return logo


_OWL_TYPE_MAP: dict[str, str] = {
    str(OWL.NamedIndividual): "named_individual",
    str(OWL.Class): "class",
    str(OWL.ObjectProperty): "object_property",
    str(OWL.DatatypeProperty): "datatype_property",
    str(OWL.Restriction): "restriction",
}
_TYPE_PRIORITY: dict[str, int] = {
    "named_individual": 5,
    "class": 4,
    "object_property": 3,
    "datatype_property": 3,
    "restriction": 2,
    "unknown": 0,
}


def _scope_cache_prefix(triple_store: Any) -> str:
    """``{scope}_{wipe}_{scope_gen}_{graphs_gen}_``, the prefix of a scope's keys.

    ``graphs_gen`` digests the generations of the graphs the scope reads, so a
    write to a graph moves the keys of the scopes that read it, and no others.
    Loops over many keys compute it once.
    """
    namespace = getattr(triple_store, "cache_namespace", "internal")
    graphs = _graphs_generation(_readable_graphs(triple_store))
    return (
        f"{namespace}_{_GRAPH_CACHE_GENERATION}_{_GRAPH_SCOPE_GENERATIONS.get(namespace, 0)}"
        f"_{graphs}_"
    )


def _scope_cache_key(triple_store: Any, key: str) -> str:
    """``key`` within its scope: :func:`_scope_cache_prefix` + ``key``."""
    return _scope_cache_prefix(triple_store) + key


# Advanced by a full wipe only (clear_graph_service_caches).
_GRAPH_CACHE_GENERATION = 0
# Advanced by a workspace's own cache reset (GraphService.clear_cache).
_GRAPH_SCOPE_GENERATIONS: dict[str, int] = {}
# One generation per graph, advanced by every write to that graph.
_GRAPH_GENERATIONS: dict[str, int] = {}
_GRAPH_GENERATIONS_LOCK = threading.Lock()
# The channels on which the API processes advance these together (``coordination``).
CHANNEL_GRAPH = "graph.generation"
CHANNEL_SCOPE = "graph.scope"
CHANNEL_WIPE = "graph.wipe"


def _readable_graphs(triple_store: Any) -> Any:
    """The graphs a scoped store reads; None for an unscoped store (every graph)."""
    return getattr(getattr(triple_store, "scope", None), "readable", None)


def _graphs_generation(readable: Any) -> str:
    with _GRAPH_GENERATIONS_LOCK:
        written = list(_GRAPH_GENERATIONS.items())
    if readable is not None:
        written = [(graph, generation) for graph, generation in written if graph in readable]
    if not written:
        return "0"
    return hashlib.sha256(repr(sorted(written)).encode()).hexdigest()[:16]


def _analyze_upload(content: bytes, fmt: str) -> GraphAnalysisData:
    """Parse an upload (``rdf_upload``, in a child process) and count it by OWL category."""
    g = rdf_upload.parse_upload(content, fmt, timeout=GRAPH_UPLOAD_PARSE_SECONDS)

    # First pass: determine each subject's primary OWL category from rdf:type triples
    subject_category: dict[str, str] = {}
    for s, p, o in g:
        if p == RDF.type:
            s_str = str(s)
            new_cat = _OWL_TYPE_MAP.get(str(o), "unknown")
            current = subject_category.get(s_str, "unknown")
            if _TYPE_PRIORITY.get(new_cat, 0) > _TYPE_PRIORITY.get(current, 0):
                subject_category[s_str] = new_cat

    # Second pass: accumulate triples and collect unique subject sets per category
    _cats = (
        "named_individual",
        "class",
        "object_property",
        "datatype_property",
        "restriction",
        "unknown",
    )
    triple_counts: dict[str, int] = dict.fromkeys(_cats, 0)
    subject_sets: dict[str, set[str]] = {c: set() for c in _cats}

    for s, _p, _o in g:
        cat = subject_category.get(str(s), "unknown")
        triple_counts[cat] += 1
        subject_sets[cat].add(str(s))

    return GraphAnalysisData(
        total_triples=len(g),
        total_subjects=sum(len(v) for v in subject_sets.values()),
        named_individuals_subjects=len(subject_sets["named_individual"]),
        named_individuals_triples=triple_counts["named_individual"],
        classes_subjects=len(subject_sets["class"]),
        classes_triples=triple_counts["class"],
        object_properties_subjects=len(subject_sets["object_property"]),
        object_properties_triples=triple_counts["object_property"],
        datatype_properties_subjects=len(subject_sets["datatype_property"]),
        datatype_properties_triples=triple_counts["datatype_property"],
        restrictions_subjects=len(subject_sets["restriction"]),
        restrictions_triples=triple_counts["restriction"],
        unknown_subjects=len(subject_sets["unknown"]),
        unknown_triples=triple_counts["unknown"],
    )


def _individuals_of_upload(content: bytes, fmt: str) -> Graph:
    """The triples of an upload whose subject is an ``owl:NamedIndividual``."""
    g = rdf_upload.parse_upload(content, fmt, timeout=GRAPH_UPLOAD_PARSE_SECONDS)
    individual_subjects: set[URIRef] = set()
    for s, p, o in g:
        if p == RDF.type and o == OWL.NamedIndividual and isinstance(s, URIRef):
            individual_subjects.add(s)

    individual_graph = Graph()
    for s, p, o in g:
        if isinstance(s, URIRef) and s in individual_subjects:
            individual_graph.add((s, p, o))
    return individual_graph


def _detect_rdf_format(filename: str) -> str:
    return rdf_upload.format_for_filename(filename)


_BFO_BUCKET_ROOTS_VALUES = " ".join(
    f"<http://purl.obolibrary.org/obo/{bfo_id}>"
    for bfo_id in (
        "BFO_0000040",  # Material Entity (WHO)
        "BFO_0000015",  # Process (WHAT)
        "BFO_0000008",  # Temporal Region (WHEN)
        "BFO_0000029",  # Site (WHERE)
        "BFO_0000031",  # Generically Dependent Continuant (HOW WE KNOW)
        "BFO_0000019",  # Quality (HOW IT IS)
        "BFO_0000017",  # Realizable (WHY)
    )
)

# ABI ontology defines owl:equivalentClass aliases for the 7 BFO bucket roots, but
# their rdfs:subClassOf chains point ABOVE the bucket root (e.g. abi:TemporalRegion
# rdfs:subClassOf bfo:BFO_0000003, not BFO_0000008). Domain classes subclass these
# aliases (e.g. report:ReportingPeriod ⊆ abi:TemporalRegion), so a subClassOf+ walk
# reaches the alias but never the bucket root. We therefore include the aliases in
# the ancestor search and map any match back to its canonical BFO bucket root.
_ABI_NS = "http://ontology.naas.ai/abi/"
_ABI_TO_BFO_BUCKET_ROOT: dict[str, str] = {
    f"{_ABI_NS}{abi_name}": f"http://purl.obolibrary.org/obo/{bfo_id}"
    for abi_name, bfo_id in (
        ("MaterialEntity", "BFO_0000040"),  # WHO
        ("Site", "BFO_0000029"),  # WHERE
        ("GenericallyDependentContinuant", "BFO_0000031"),  # HOW WE KNOW
        ("Quality", "BFO_0000019"),  # HOW IT IS
        ("Role", "BFO_0000017"),  # WHY
        ("Disposition", "BFO_0000017"),  # WHY
        ("Process", "BFO_0000015"),  # WHAT
        ("TemporalRegion", "BFO_0000008"),  # WHEN
        ("TemporalInstant", "BFO_0000008"),  # zero-dim ⊆ temporal region
    )
}
_ABI_BUCKET_VALUES = " ".join(f"<{iri}>" for iri in _ABI_TO_BFO_BUCKET_ROOT)


def _escape_sparql_string(value: str) -> str:
    """``value`` escaped for the inside of a double-quoted SPARQL string."""
    return sparql_string_literal(value)[1:-1]


@_cache(
    lambda triple_store, uri: _scope_cache_key(triple_store, f"ontology_label_{uri}"),
    DataType.JSON,
    ttl=timedelta(days=1),
)
def _get_ontology_label(triple_store: TripleStoreService, uri: str) -> str:
    query = f"""
    PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
    SELECT ?label
    WHERE {{
        GRAPH <http://ontology.naas.ai/graph/schema> {{
            <{uri}> rdfs:label ?label .
        }}
    }}
    """
    for row in triple_store.query(query):
        assert isinstance(row, ResultRow)
        return str(row.label) if row.label else uri.split("/")[-1].split("#")[-1]
    return uri.split("/")[-1].split("#")[-1]


@_cache(
    lambda triple_store, class_uri: _scope_cache_key(triple_store, f"bfo_parent_{class_uri}"),
    DataType.JSON,
    ttl=timedelta(days=1),
)
def _get_bfo_parent_for_class(triple_store: TripleStoreService, class_uri: str) -> str | None:
    """Walk rdfs:subClassOf+ in the schema graph to find the nearest BFO bucket-root ancestor.

    Domain classes typically subclass an ABI bucket-root alias (e.g.
    report:ReportingPeriod ⊆ abi:TemporalRegion) rather than the BFO root itself,
    and the alias' own subClassOf chain points above the root, so we also search
    for the aliases and map any match back to its canonical BFO bucket root.
    """
    query = f"""
    PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
    SELECT ?ancestor WHERE {{
        GRAPH <http://ontology.naas.ai/graph/schema> {{
            VALUES ?ancestor {{ {_BFO_BUCKET_ROOTS_VALUES} {_ABI_BUCKET_VALUES} }}
            <{class_uri}> rdfs:subClassOf+ ?ancestor .
        }}
    }}
    LIMIT 1
    """
    for row in triple_store.query(query):
        assert isinstance(row, ResultRow)
        val = getattr(row, "ancestor", None)
        if not val:
            return None
        ancestor_iri = str(val)
        return _ABI_TO_BFO_BUCKET_ROOT.get(ancestor_iri, ancestor_iri)
    return None


def _uri_fragment(uri: str) -> str:
    if not uri:
        return ""
    return uri.split("/")[-1].split("#")[-1]


_VALUES_BATCH_SIZE = 500
_DEFAULT_RELATIONS_LIMIT = 5000


def _chunked_uris(uris: list[str], size: int = _VALUES_BATCH_SIZE) -> list[list[str]]:
    if not uris:
        return []
    return [uris[index : index + size] for index in range(0, len(uris), size)]


_ONTOLOGY_LABEL_TTL = timedelta(days=1)
_BFO_PARENT_TTL = timedelta(days=1)

# TTL for the per-graph derived caches (KPIs, network schema, class discovery).
# Every write path calls _invalidate_graph_cache(), which drops these keys, so
# the TTL is only a backstop against changes made outside the service (direct
# SPARQL updates, restored dumps). It used to be 5 minutes, which meant the
# first visitor after any idle period paid the full rebuild for no benefit.
_GRAPH_DERIVED_TTL = timedelta(hours=1)


def _cache_lookup(key: str, ttl: timedelta | None) -> tuple[bool, Any]:
    """Return ``(hit, value)`` for a cached JSON key; any failure counts as a miss.

    A ``ttl`` of ``None`` accepts an entry of any age (a deliberately stale read).
    """
    try:
        return True, _cache.get(key, ttl)
    except Exception:
        return False, None


# Rebuilds of the per-graph derived caches run here so no HTTP request ever waits
# on them. Two workers is enough: rebuilds are serialised per key by
# _REBUILDS_IN_FLIGHT, and a backlog only delays freshness, never a response.
_REBUILD_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="graph-cache-refresh")
_REBUILDS_IN_FLIGHT: set[str] = set()
_REBUILDS_LOCK = threading.Lock()


def _refresh_in_background(key: str, builder: Callable[..., Any], **kwargs: Any) -> None:
    """Recompute a derived cache entry off the request path, once per key at a time.

    ``builder`` must be one of the ``@_cache``-decorated builders; passing
    ``force_cache_refresh`` makes the decorator bypass its read and re-store the
    fresh result under the same key.
    """
    with _REBUILDS_LOCK:
        if key in _REBUILDS_IN_FLIGHT:
            return
        _REBUILDS_IN_FLIGHT.add(key)

    def _run() -> None:
        try:
            builder(force_cache_refresh=True, **kwargs)
        except Exception as exc:  # noqa: BLE001 - a failed refresh keeps serving the stale entry
            logger.warning(f"Background refresh of {key!r} failed: {exc}")
        finally:
            with _REBUILDS_LOCK:
                _REBUILDS_IN_FLIGHT.discard(key)

    try:
        # The refresh runs as the caller the request named: the kernel checks it.
        _REBUILD_EXECUTOR.submit(contextvars.copy_context().run, _run)
    except Exception as exc:  # noqa: BLE001 - executor shutting down
        logger.warning(f"Could not schedule background refresh of {key!r}: {exc}")
        with _REBUILDS_LOCK:
            _REBUILDS_IN_FLIGHT.discard(key)


def _read_stale_while_revalidate(
    key: str, builder: Callable[..., Any], **kwargs: Any
) -> tuple[Any, bool]:
    """Return ``(value, stale)`` for a derived cache entry, never blocking on a rebuild.

    Fresh hit → serve it. Expired hit → serve the stale value *immediately* and
    rebuild in the background. Cold miss → build inline; that first request is
    the only one that ever pays the full cost (~12 s on a multi-million-triple
    graph, where the aggregation has to scan every object-property triple).
    """
    hit, value = _cache_lookup(key, _GRAPH_DERIVED_TTL)
    if hit:
        return value, False

    hit, value = _cache_lookup(key, None)
    if hit:
        _refresh_in_background(key, builder, **kwargs)
        return value, True

    return builder(**kwargs), False


# Explorer dashboard snapshots: one per named graph, consolidated per request.
# Short TTL because they back live counters; writes also bump the generation.
_EXPLORER_SNAPSHOT_TTL = timedelta(minutes=5)
# A metric that failed (e.g. unreadable nodes) is not re-scanned before this.
# Each attempt is a full-graph scan the Fuseki adapter retries on HTTP 500, and
# repeated scans of a multi-million-triple graph starve Fuseki's health check.
_EXPLORER_FAILED_METRIC_TTL = timedelta(hours=1)
# How long an overview request waits for snapshots before answering with the
# graphs that are ready and listing the rest as pending (the client polls).
_EXPLORER_SNAPSHOT_WAIT_SECONDS = 4.0
# One lane: snapshots are full-graph scans, so they run strictly one at a time
# across all requests and workspaces rather than competing for Fuseki.
_EXPLORER_SNAPSHOT_LANE = ThreadPoolExecutor(max_workers=1, thread_name_prefix="explorer-snapshot")
_EXPLORER_SNAPSHOT_JOBS: dict[str, Future[Any]] = {}


def _build_explorer_snapshot(
    key: str, store: Any, graph_uri: str, previous: dict[str, Any] | None
) -> dict[str, Any]:

    from naas_abi.apps.nexus.apps.api.app.services.graph.explorer import graph_snapshot

    now = datetime.now(UTC)
    skip: list[str] = []
    failed_at = None
    if previous and previous.get("failed_at"):
        previous_failure = datetime.fromisoformat(previous["failed_at"])
        if now - previous_failure < _EXPLORER_FAILED_METRIC_TTL:
            # Only data failures are remembered; outages are retried next build.
            transient = set(previous.get("transient") or [])
            skip = [m for m in previous.get("unavailable") or [] if m not in transient]
            failed_at = previous["failed_at"]
    snapshot = graph_snapshot(store, graph_uri, skip=skip)
    snapshot["computed_at"] = now.isoformat()
    if set(snapshot["unavailable"]) - set(snapshot["transient"]):
        snapshot["failed_at"] = failed_at or now.isoformat()
    try:
        _cache.set_json(key, snapshot)
    except Exception as exc:  # noqa: BLE001 - an uncached snapshot is still correct
        logger.warning(f"Could not cache explorer snapshot {key!r}: {exc}")
    return snapshot


def _schedule_explorer_snapshot(
    key: str, store: Any, graph_uri: str, previous: dict[str, Any] | None
) -> Future[Any]:
    """Queue one snapshot build on the single lane, deduplicated per key."""
    with _REBUILDS_LOCK:
        job = _EXPLORER_SNAPSHOT_JOBS.get(key)
        if job is not None and not job.done():
            return job
        job = _EXPLORER_SNAPSHOT_LANE.submit(
            contextvars.copy_context().run,
            _build_explorer_snapshot,
            key,
            store,
            graph_uri,
            previous,
        )
        _EXPLORER_SNAPSHOT_JOBS[key] = job

    def _forget(done: Future[Any]) -> None:
        with _REBUILDS_LOCK:
            if _EXPLORER_SNAPSHOT_JOBS.get(key) is done:
                del _EXPLORER_SNAPSHOT_JOBS[key]
        if done.exception() is not None:
            logger.warning(f"Explorer snapshot {key!r} failed: {done.exception()}")

    job.add_done_callback(_forget)
    return job


def _explorer_snapshots(
    store: Any, keys: dict[str, str], wait_seconds: float
) -> dict[str, dict[str, Any] | None]:
    """Return a snapshot per graph URI, or ``None`` while it is still computing.

    Fresh (< 5 min) snapshots are served as is. Expired ones are served once more
    while a rebuild is queued. Missing ones are queued and awaited for at most
    ``wait_seconds`` in total; a failed build surfaces as an error.
    """
    result: dict[str, dict[str, Any] | None] = {}
    waiting: dict[str, Future[Any]] = {}
    for graph_uri, key in keys.items():
        hit, value = _cache_lookup(key, _EXPLORER_SNAPSHOT_TTL)
        if hit:
            result[graph_uri] = value
            continue
        hit, value = _cache_lookup(key, None)
        job = _schedule_explorer_snapshot(key, store, graph_uri, value if hit else None)
        if hit:
            result[graph_uri] = value
        else:
            waiting[graph_uri] = job
    if waiting:
        wait(list(waiting.values()), timeout=wait_seconds)
    for graph_uri, job in waiting.items():
        # .result() re-raises a build failure (e.g. Fuseki unreachable).
        result[graph_uri] = job.result() if job.done() else None
    return result


def _batch_ontology_labels(triple_store: TripleStoreService, uris: Iterable[str]) -> dict[str, str]:
    """Resolve ``rdfs:label`` for many URIs, one SPARQL query per 500 cache misses.

    Semantically equivalent to calling :func:`_get_ontology_label` in a loop —
    same ``ontology_label_*`` cache keys, same URI-fragment fallback — but it
    collapses the N sequential round-trips that dominated cold-cache latency of
    the network view into a single query. Resolved labels are written back to
    the per-URI keys, so both functions share one cache.

    A failed chunk query leaves its URIs out of the result (and out of the
    cache) rather than poisoning them with a fallback, matching the behaviour of
    the single-URI function, whose exception propagates to the caller.
    """
    labels: dict[str, str] = {}
    missing: list[str] = []
    prefix = _scope_cache_prefix(triple_store)
    for uri in dict.fromkeys(uris):  # de-dupe, preserve order
        if not uri:
            continue
        hit, value = _cache_lookup(f"{prefix}ontology_label_{uri}", _ONTOLOGY_LABEL_TTL)
        if hit and isinstance(value, str):
            labels[uri] = value
        else:
            missing.append(uri)

    for chunk in _chunked_uris(missing):
        values = " ".join(f"<{uri}>" for uri in chunk)
        query = f"""
    PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
    SELECT ?uri ?label
    WHERE {{
        GRAPH <http://ontology.naas.ai/graph/schema> {{
            VALUES ?uri {{ {values} }}
            ?uri rdfs:label ?label .
        }}
    }}
    """
        try:
            rows = list(triple_store.query(query))
        except Exception:
            continue
        for row in rows:
            if not isinstance(row, ResultRow):
                continue
            uri_value = getattr(row, "uri", None)
            label_value = getattr(row, "label", None)
            if uri_value is None or not label_value:
                continue
            # First label wins, mirroring the single-URI query returning row one.
            labels.setdefault(str(uri_value), str(label_value))
        for uri in chunk:
            label = labels.get(uri) or _uri_fragment(uri)
            labels[uri] = label
            try:
                _cache.set_json(f"{prefix}ontology_label_{uri}", label)
            except Exception:
                pass

    return labels


def _batch_bfo_parents(
    triple_store: TripleStoreService, class_uris: Iterable[str]
) -> dict[str, str]:
    """Resolve the nearest BFO bucket-root ancestor for many classes in one query.

    Batched counterpart of :func:`_get_bfo_parent_for_class`, sharing its
    ``bfo_parent_*`` cache keys. Classes with no bucket ancestor map to ``""``.
    """
    parents: dict[str, str] = {}
    missing: list[str] = []
    prefix = _scope_cache_prefix(triple_store)
    for class_uri in dict.fromkeys(class_uris):
        if not class_uri:
            continue
        hit, cached = _cache_lookup(f"{prefix}bfo_parent_{class_uri}", _BFO_PARENT_TTL)
        if not hit:
            missing.append(class_uri)
            continue
        parents[class_uri] = str(cached) if cached else ""

    for chunk in _chunked_uris(missing):
        values = " ".join(f"<{uri}>" for uri in chunk)
        query = f"""
    PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
    SELECT ?cls ?ancestor
    WHERE {{
        GRAPH <http://ontology.naas.ai/graph/schema> {{
            VALUES ?cls {{ {values} }}
            VALUES ?ancestor {{ {_BFO_BUCKET_ROOTS_VALUES} {_ABI_BUCKET_VALUES} }}
            ?cls rdfs:subClassOf+ ?ancestor .
        }}
    }}
    """
        try:
            rows = list(triple_store.query(query))
        except Exception:
            continue
        for row in rows:
            if not isinstance(row, ResultRow):
                continue
            cls_value = getattr(row, "cls", None)
            ancestor_value = getattr(row, "ancestor", None)
            if cls_value is None or not ancestor_value:
                continue
            ancestor_iri = str(ancestor_value)
            # First ancestor wins, mirroring the single-class query's LIMIT 1.
            parents.setdefault(
                str(cls_value), _ABI_TO_BFO_BUCKET_ROOT.get(ancestor_iri, ancestor_iri)
            )
        for class_uri in chunk:
            parent = parents.get(class_uri, "")
            parents[class_uri] = parent
            try:
                _cache.set_json(f"{prefix}bfo_parent_{class_uri}", parent or None)
            except Exception:
                pass

    return parents


def _stats_snapshot(graph_uri: str, stats: GraphStats | None) -> dict[str, Any] | None:
    """A read model's stats as the Explorer's snapshot of the graph (``None``: pending)."""
    if stats is None or not stats.data:
        return None
    # Written before the inventory was what it is now: as if it had none, until the graph is
    # counted again.
    current = stats.data.get("version") == GRAPH_STATS_VERSION
    return {
        **stats.data,
        "temporal": stats.data.get("temporal") if current else None,
        "graph_uri": graph_uri,
        "unavailable": list(stats.data.get("unavailable") or []),
        "unreadable_predicates": list(stats.data.get("unreadable_predicates") or []),
        "computed_at": stats.computed_at.isoformat(),
    }


def _invalidate_graph_cache(graph_uri: str) -> None:
    """Advance ``graph_uri``'s generation: the keys of every scope reading it miss.

    A graph may be readable in many workspaces; each of their keys digests the
    generations of the graphs it reads (``_scope_cache_key``). Scopes that do
    not read the graph keep their entries. Keys left behind are removed by the
    periodic prune, which bounds the cache directory.
    """
    graph = str(graph_uri)
    _advance_graph(graph)
    # The other API processes key the same (shared) cache files (#1795).
    INVALIDATION.tell_others(CHANNEL_GRAPH, graph)
    _schedule_cache_prune()


def _advance_graph(graph: str | None) -> None:
    _CATALOG.drop()
    if graph is None:
        return
    with _GRAPH_GENERATIONS_LOCK:
        _GRAPH_GENERATIONS[graph] = _GRAPH_GENERATIONS.get(graph, 0) + 1


def _advance_scope(namespace: str | None) -> None:
    _CATALOG.drop()
    if namespace is None:
        return
    with _GRAPH_GENERATIONS_LOCK:
        _GRAPH_SCOPE_GENERATIONS[namespace] = _GRAPH_SCOPE_GENERATIONS.get(namespace, 0) + 1


def _advance_wipe(_key: str | None = None) -> None:
    global _GRAPH_CACHE_GENERATION
    _CATALOG.drop()
    with _GRAPH_GENERATIONS_LOCK:
        _GRAPH_CACHE_GENERATION += 1
        _GRAPH_SCOPE_GENERATIONS.clear()


# How long this process keeps Nexus's graph catalog when nothing drops it: the bound
# on a change no invalidation reaches (the engine's own pipeline writing graph/nexus,
# a broadcast lost while the bus restarts).
CATALOG_TTL_SECONDS = 30.0


class _CatalogCache:
    """Nexus's graph catalog (the ``KnowledgeGraph`` rows of ``graph/nexus``), kept in
    this API process per catalog store (#1849). Broadcast treatment (ADR
    ``20261204_nexus_multi_process_state``, row 14a).

    The rows are the same for every caller: the catalog is read as ``api`` for no user
    (``NexusCatalogStore``), from the unscoped store, so no workspace's view enters
    them. Each caller's view (``GraphService.list_graphs``) is applied to them on every
    call. They are a tuple of frozen ``GraphInfoData``: a caller cannot change them.

    Dropped by every change of the graph generations (``_advance_graph``,
    ``_advance_scope``, ``_advance_wipe``): a write to any graph, a workspace's cache
    reset and a full wipe, in this process or heard from another (``graph.*``
    channels); otherwise kept ``CATALOG_TTL_SECONDS``. Concurrent misses share one
    read (single flight); a read that overlaps a drop is returned to its callers but
    not kept, and a failed one is not kept.
    """

    def __init__(self, ttl_seconds: float, clock: Callable[[], float] = time.monotonic) -> None:
        self._ttl_seconds = ttl_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._generation = 0
        self._rows: weakref.WeakKeyDictionary[Any, tuple[int, float, tuple[GraphInfoData, ...]]]
        self._rows = weakref.WeakKeyDictionary()
        # id(store) -> (generation, store, the read in flight)
        self._reading: dict[int, tuple[int, Any, Future[tuple[GraphInfoData, ...]]]] = {}

    def drop(self) -> None:
        with self._lock:
            self._generation += 1
            self._rows.clear()

    def rows(
        self, store: Any, read: Callable[[Any], tuple[GraphInfoData, ...]]
    ) -> tuple[GraphInfoData, ...]:
        try:
            weakref.ref(store)
            hash(store)
        except TypeError:  # a store that cannot be a key is read every time
            return read(store)
        with self._lock:
            kept = self._rows.get(store)
            if kept is not None and kept[0] == self._generation and self._clock() < kept[1]:
                return kept[2]
            generation = self._generation
            flight = self._reading.get(id(store))
            leading = flight is None or flight[0] != generation or flight[1] is not store
            if leading:
                future: Future[tuple[GraphInfoData, ...]] = Future()
                self._reading[id(store)] = (generation, store, future)
            else:
                assert flight is not None
                future = flight[2]
        if not leading:
            return future.result()
        try:
            found = tuple(read(store))
        except BaseException as exc:
            self._landed(store, future)
            future.set_exception(exc)
            raise
        expires = self._clock() + self._ttl_seconds
        self._landed(store, future)
        with self._lock:
            if self._generation == generation:
                self._rows[store] = (generation, expires, found)
        future.set_result(found)
        return found

    def _landed(self, store: Any, future: Future[tuple[GraphInfoData, ...]]) -> None:
        with self._lock:
            flight = self._reading.get(id(store))
            if flight is not None and flight[2] is future:
                del self._reading[id(store)]


_CATALOG = _CatalogCache(CATALOG_TTL_SECONDS)


def _read_catalog(store: Any) -> tuple[GraphInfoData, ...]:
    """Every ``KnowledgeGraph`` of Nexus's catalog, one per row (label, role, description,
    last change: ``dcterms:modified``, else ``created``), as ``api``."""
    from naas_abi.apps.nexus.apps.api.app.services.graph.explorer import catalog_update_dates

    query = f"""
    PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
    PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
    PREFIX nexus: <http://ontology.naas.ai/nexus/>
    SELECT DISTINCT ?uri ?label ?role_label ?description
    WHERE {{
        GRAPH <{NEXUS_GRAPH_URI}> {{
            ?uri rdf:type <{KnowledgeGraph._class_uri}> .
            OPTIONAL {{ ?uri rdfs:label ?label . }}
            OPTIONAL {{ ?uri nexus:description ?description . }}
            OPTIONAL {{
                ?uri nexus:hasKnowledgeGraphRole ?role_uri .
                ?role_uri rdfs:label ?role_label .
            }}
        }}
    }}
    """
    catalog = NexusCatalogStore(store)
    dates = catalog_update_dates(catalog, str(NEXUS_GRAPH_URI), KnowledgeGraph._class_uri)
    rows: list[GraphInfoData] = []
    for row in catalog.query(query):
        assert isinstance(row, ResultRow)
        graph_uri = str(row.uri)
        graph_id = graph_uri.split("/")[-1]
        rows.append(
            GraphInfoData(
                id=graph_id,
                uri=graph_uri,
                label=str(row.label) if row.label else graph_id,
                role_label=(
                    str(row.role_label).strip().lower() if row.role_label is not None else "unknown"
                )
                or "unknown",
                updated_at=dates.get(graph_uri),
                description=str(row.description) if row.description else None,
            )
        )
    return tuple(rows)


# What another API process wrote, reset or wiped moves this process's keys too: the
# generations differ between processes, so any change of the digest is enough.
INVALIDATION.on(CHANNEL_GRAPH, _advance_graph)
INVALIDATION.on(CHANNEL_SCOPE, _advance_scope)
INVALIDATION.on(CHANNEL_WIPE, _advance_wipe)


# The derived-cache directory is bounded: entries older than this, then the
# oldest beyond the count, are removed, at most once per interval.
_CACHE_MAX_ENTRIES = 20_000
_CACHE_MAX_AGE = timedelta(days=7)
_CACHE_PRUNE_INTERVAL_SECONDS = 600.0
_CACHE_PRUNE_LOCK = threading.Lock()
_cache_pruned_at: float | None = None


def _prune_cache_dir(
    cache_dir: str,
    *,
    max_entries: int = _CACHE_MAX_ENTRIES,
    max_age: timedelta = _CACHE_MAX_AGE,
    now: float | None = None,
) -> int:
    """Remove the entries of ``cache_dir`` past ``max_age``, then the oldest
    beyond ``max_entries``. Returns how many were removed."""
    entries: list[tuple[float, str]] = []
    try:
        with os.scandir(cache_dir) as scan:
            for entry in scan:
                try:
                    if entry.is_file():
                        entries.append((entry.stat().st_mtime, entry.path))
                except OSError:
                    continue
    except OSError:
        return 0
    current = time.time() if now is None else now
    oldest_kept = current - max_age.total_seconds()
    expired = [path for mtime, path in entries if mtime < oldest_kept]
    kept = sorted((mtime, path) for mtime, path in entries if mtime >= oldest_kept)
    excess = [path for _, path in kept[: max(0, len(kept) - max_entries)]]
    removed = 0
    for path in expired + excess:
        try:
            os.unlink(path)
            removed += 1
        except OSError:
            continue
    return removed


def _schedule_cache_prune() -> None:
    """Prune the cache directories off the request path, once per interval."""
    global _cache_pruned_at
    now = time.monotonic()
    with _CACHE_PRUNE_LOCK:
        if _cache_pruned_at is not None and now - _cache_pruned_at < _CACHE_PRUNE_INTERVAL_SECONDS:
            return
        _cache_pruned_at = now
    for _, adapter in _cache._adapters:
        cache_dir = getattr(adapter, "cache_dir", None)
        if not cache_dir:
            continue
        try:
            _REBUILD_EXECUTOR.submit(_prune_cache_dir, cache_dir)
        except RuntimeError:  # executor shutting down
            return


def clear_graph_service_caches() -> None:
    """Wipe every filesystem graph cache (KPIs, network schema, BFO buckets, …).

    Generation bumps cover normal writes. This full wipe remains for operator
    refresh: schema-derived caches (``bfo_parent_*``, ``property_kind_*``,
    ``ontology_label_*``) keep a 1-day TTL and can outlive ontology edits.
    """
    _advance_wipe()
    INVALIDATION.tell_others(CHANNEL_WIPE)
    for _, adapter in _cache._adapters:
        cache_dir = getattr(adapter, "cache_dir", None)
        if cache_dir and Path(cache_dir).exists():
            shutil.rmtree(cache_dir, ignore_errors=True)
            Path(cache_dir).mkdir(parents=True, exist_ok=True)


@_cache(
    lambda triple_store, uri: _scope_cache_key(triple_store, f"property_kind_{uri}"),
    DataType.JSON,
    ttl=timedelta(days=1),
)
def _classify_property(triple_store: TripleStoreService, uri: str) -> str:
    """Return 'datatype' for owl:DatatypeProperty, 'annotation' for owl:AnnotationProperty.

    Falls back to 'datatype' if the property is not declared in the schema graph.
    """
    query = f"""
    PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
    PREFIX owl: <http://www.w3.org/2002/07/owl#>
    SELECT ?type WHERE {{
        GRAPH <http://ontology.naas.ai/graph/schema> {{
            <{uri}> rdf:type ?type .
            FILTER(?type IN (owl:DatatypeProperty, owl:AnnotationProperty))
        }}
    }}
    LIMIT 1
    """
    for row in triple_store.query(query):
        assert isinstance(row, ResultRow)
        type_str = str(row.type)
        if type_str.endswith("AnnotationProperty"):
            return "annotation"
        return "datatype"
    return "datatype"


_LABEL_PROPERTY_URIS = frozenset(
    {
        "http://www.w3.org/2000/01/rdf-schema#label",
        "http://www.w3.org/2004/02/skos/core#prefLabel",
    }
)


def _discover_class_datatype_properties_sync(
    triple_store: TripleStoreService, class_uri: str
) -> list[DiscoveryPropertyData]:
    """Return datatype/annotation properties allowed for instances of a class (schema graph)."""
    if not class_uri.strip():
        return []
    query = f"""
    PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
    PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
    PREFIX owl: <http://www.w3.org/2002/07/owl#>
    SELECT DISTINCT ?prop WHERE {{
        GRAPH <{SCHEMA_GRAPH_URI}> {{
            {{
                ?prop a ?propType .
                FILTER(?propType IN (owl:DatatypeProperty, owl:AnnotationProperty))
                ?prop rdfs:domain ?domain .
                <{class_uri}> rdfs:subClassOf* ?domain .
            }}
            UNION
            {{
                <{class_uri}> rdfs:subClassOf* ?ancestor .
                ?ancestor rdfs:subClassOf ?restriction .
                ?restriction a owl:Restriction ;
                              owl:onProperty ?prop .
                ?prop a ?propType .
                FILTER(?propType IN (owl:DatatypeProperty, owl:AnnotationProperty))
            }}
        }}
    }}
    """
    prop_uris: list[str] = []
    try:
        for row in triple_store.query(query):
            if not isinstance(row, ResultRow):
                continue
            prop_value = getattr(row, "prop", None)
            if prop_value is None:
                continue
            prop_uri = str(prop_value)
            if prop_uri:
                prop_uris.append(prop_uri)
    except Exception:
        prop_uris = []

    results: list[DiscoveryPropertyData] = []
    seen: set[str] = set()
    for uri in prop_uris:
        if uri in seen or uri in _LABEL_PROPERTY_URIS:
            continue
        seen.add(uri)
        label = _get_ontology_label(triple_store, uri)
        kind = _classify_property(triple_store, uri)
        results.append(DiscoveryPropertyData(uri=uri, label=label, kind=kind))
    results.sort(key=lambda item: item.label.lower())
    return results


def _is_named_individual_in_store(triple_store: TripleStoreService, uri: str) -> bool:
    query = f"""
    PREFIX owl: <http://www.w3.org/2002/07/owl#>
    ASK {{
        GRAPH <{SCHEMA_GRAPH_URI}> {{
            <{uri}> a owl:NamedIndividual .
        }}
    }}
    """
    try:
        return bool(triple_store.query(query).askAnswer)
    except Exception:
        return False


def _discover_class_object_properties_sync(
    triple_store: TripleStoreService, class_uri: str
) -> list[DiscoveryClassObjectPropertyData]:
    """Return object properties applicable to a class with schema-derived range options."""
    if not class_uri.strip():
        return []
    query = f"""
    PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
    PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
    PREFIX owl: <http://www.w3.org/2002/07/owl#>
    SELECT DISTINCT ?prop ?range WHERE {{
        GRAPH <{SCHEMA_GRAPH_URI}> {{
            {{
                ?prop a owl:ObjectProperty .
                ?prop rdfs:domain ?domain .
                <{class_uri}> rdfs:subClassOf* ?domain .
                OPTIONAL {{
                    ?prop rdfs:range ?range .
                    FILTER(isIRI(?range))
                }}
            }}
            UNION
            {{
                <{class_uri}> rdfs:subClassOf* ?ancestor .
                ?ancestor rdfs:subClassOf ?restriction .
                ?restriction a owl:Restriction ;
                              owl:onProperty ?prop .
                ?prop a owl:ObjectProperty .
                {{
                    ?restriction owl:someValuesFrom ?range .
                }}
                UNION
                {{
                    ?restriction owl:allValuesFrom ?range .
                }}
                UNION
                {{
                    ?restriction owl:hasValue ?range .
                }}
                FILTER(isIRI(?range))
            }}
        }}
    }}
    """
    ranges_by_prop: dict[str, set[str]] = {}
    prop_uris: set[str] = set()
    try:
        for row in triple_store.query(query):
            if not isinstance(row, ResultRow):
                continue
            prop_value = getattr(row, "prop", None)
            if prop_value is None:
                continue
            prop_uri = str(prop_value)
            if not prop_uri:
                continue
            prop_uris.add(prop_uri)
            range_value = getattr(row, "range", None)
            if range_value is None:
                continue
            range_uri = str(range_value)
            if range_uri:
                ranges_by_prop.setdefault(prop_uri, set()).add(range_uri)
    except Exception:
        return []

    results: list[DiscoveryClassObjectPropertyData] = []
    for prop_uri in sorted(
        prop_uris, key=lambda uri: (_get_ontology_label(triple_store, uri) or uri).lower()
    ):
        range_options: list[DiscoveryRangeOptionData] = []
        seen_ranges: set[str] = set()
        for range_uri in sorted(ranges_by_prop.get(prop_uri, set())):
            if range_uri in seen_ranges:
                continue
            seen_ranges.add(range_uri)
            kind = (
                "individual" if _is_named_individual_in_store(triple_store, range_uri) else "class"
            )
            label = _get_ontology_label(triple_store, range_uri) or _uri_fragment(range_uri)
            range_options.append(DiscoveryRangeOptionData(uri=range_uri, label=label, kind=kind))
        prop_label = _get_ontology_label(triple_store, prop_uri) or _uri_fragment(prop_uri)
        results.append(
            DiscoveryClassObjectPropertyData(
                uri=prop_uri,
                label=prop_label,
                range_options=range_options,
            )
        )
    return results


def _discover_relation_targets_sync(
    triple_store: TripleStoreService,
    graph_uri: str,
    range_class_uris: list[str],
    individual_uris: list[str],
    search: str,
    limit: int,
) -> list[DiscoveryRelationTargetData]:
    """Return named individuals that can fill an object property range."""
    targets: list[DiscoveryRelationTargetData] = []
    seen: set[str] = set()

    for individual_uri in individual_uris:
        normalized = individual_uri.strip()
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        label = _get_ontology_label(triple_store, normalized) or _uri_fragment(normalized)
        class_uri = ""
        class_label = ""
        class_query = f"""
        PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
        PREFIX owl: <http://www.w3.org/2002/07/owl#>
        SELECT ?cls WHERE {{
            VALUES ?g {{ <{graph_uri}> }}
            GRAPH ?g {{
                <{normalized}> rdf:type ?cls .
                FILTER(isIRI(?cls))
                FILTER(?cls != owl:NamedIndividual)
            }}
        }}
        LIMIT 1
        """
        try:
            for row in triple_store.query(class_query):
                if not isinstance(row, ResultRow):
                    continue
                cls = getattr(row, "cls", None)
                if cls is not None:
                    class_uri = str(cls)
                    class_label = _get_ontology_label(triple_store, class_uri) or _uri_fragment(
                        class_uri
                    )
                    break
        except Exception:
            pass
        targets.append(
            DiscoveryRelationTargetData(
                uri=normalized,
                label=label,
                class_uri=class_uri,
                class_label=class_label,
            )
        )

    normalized_ranges = [uri.strip() for uri in range_class_uris if uri.strip()]
    if normalized_ranges:
        range_values = " ".join(f"<{uri}>" for uri in normalized_ranges)
        search_clause = ""
        if search.strip():
            escaped = _escape_sparql_string(search.strip().lower())
            search_clause = f"""
            {{
                ?s rdfs:label ?searchLabel .
                FILTER(CONTAINS(LCASE(STR(?searchLabel)), "{escaped}"))
            }}
            """
        query = f"""
        PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
        PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
        PREFIX owl: <http://www.w3.org/2002/07/owl#>
        SELECT DISTINCT ?s ?cls WHERE {{
            VALUES ?g {{ <{graph_uri}> }}
            GRAPH ?g {{
                ?s a owl:NamedIndividual .
                ?s rdf:type ?cls .
                FILTER(isIRI(?cls))
                FILTER(?cls != owl:NamedIndividual)
                {search_clause}
            }}
            FILTER EXISTS {{
                GRAPH <{SCHEMA_GRAPH_URI}> {{
                    VALUES ?allowed {{ {range_values} }}
                    {{ ?cls rdfs:subClassOf* ?allowed . }}
                    UNION
                    {{ FILTER(?cls = ?allowed) }}
                }}
            }}
        }}
        ORDER BY ?s
        LIMIT {int(limit)}
        """
        try:
            for row in triple_store.query(query):
                if not isinstance(row, ResultRow):
                    continue
                subject = getattr(row, "s", None)
                cls = getattr(row, "cls", None)
                if subject is None or cls is None:
                    continue
                subject_uri = str(subject)
                if subject_uri in seen:
                    continue
                seen.add(subject_uri)
                class_uri = str(cls)
                label = _get_ontology_label(triple_store, subject_uri) or _uri_fragment(subject_uri)
                class_label = _get_ontology_label(triple_store, class_uri) or _uri_fragment(
                    class_uri
                )
                targets.append(
                    DiscoveryRelationTargetData(
                        uri=subject_uri,
                        label=label,
                        class_uri=class_uri,
                        class_label=class_label,
                    )
                )
        except Exception:
            pass
    elif not individual_uris:
        search_clause = ""
        if search.strip():
            escaped = _escape_sparql_string(search.strip().lower())
            search_clause = f"""
            {{
                ?s rdfs:label ?searchLabel .
                FILTER(CONTAINS(LCASE(STR(?searchLabel)), "{escaped}"))
            }}
            """
        query = f"""
        PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
        PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
        PREFIX owl: <http://www.w3.org/2002/07/owl#>
        SELECT DISTINCT ?s ?cls WHERE {{
            VALUES ?g {{ <{graph_uri}> }}
            GRAPH ?g {{
                ?s a owl:NamedIndividual .
                ?s rdf:type ?cls .
                FILTER(isIRI(?cls))
                FILTER(?cls != owl:NamedIndividual)
                {search_clause}
            }}
        }}
        ORDER BY ?s
        LIMIT {int(limit)}
        """
        try:
            for row in triple_store.query(query):
                if not isinstance(row, ResultRow):
                    continue
                subject = getattr(row, "s", None)
                cls = getattr(row, "cls", None)
                if subject is None or cls is None:
                    continue
                subject_uri = str(subject)
                if subject_uri in seen:
                    continue
                seen.add(subject_uri)
                class_uri = str(cls)
                label = _get_ontology_label(triple_store, subject_uri) or _uri_fragment(subject_uri)
                class_label = _get_ontology_label(triple_store, class_uri) or _uri_fragment(
                    class_uri
                )
                targets.append(
                    DiscoveryRelationTargetData(
                        uri=subject_uri,
                        label=label,
                        class_uri=class_uri,
                        class_label=class_label,
                    )
                )
        except Exception:
            pass

    targets.sort(key=lambda item: item.label.lower())
    return targets[: int(limit)]


def _fetch_property_values(
    triple_store: TripleStoreService,
    graph_uri: str,
    subject_uris: list[str],
    property_uris: list[str],
) -> dict[str, dict[str, str]]:
    """Fetch literal property values for subjects, grouped by subject and property."""
    if not subject_uris or not property_uris:
        return {}
    pred_values = " ".join(f"<{uri}>" for uri in property_uris)
    out: dict[str, dict[str, str]] = {}
    for subject_chunk in _chunked_uris(subject_uris):
        subj_values = " ".join(f"<{uri}>" for uri in subject_chunk)
        query = f"""
        SELECT ?s ?p ?o WHERE {{
            GRAPH <{graph_uri}> {{
                VALUES ?s {{ {subj_values} }}
                VALUES ?p {{ {pred_values} }}
                ?s ?p ?o .
                FILTER(isLiteral(?o))
            }}
        }}
        """
        for row in triple_store.query(query):
            assert isinstance(row, ResultRow)
            s_uri = str(row.s)
            p_uri = str(row.p)
            value = str(row.o)
            bucket = out.setdefault(s_uri, {})
            bucket.setdefault(p_uri, value)
    return out


def _fetch_relation_counts(
    triple_store: TripleStoreService,
    graph_uri: str,
    subject_uris: list[str],
) -> dict[str, int]:
    """Count object-property edges per subject in *graph_uri*.

    For each subject, returns the number of triples ``?s ?p ?o`` where
    ``?p != rdf:type`` and ``?o`` is an IRI — i.e. the outgoing
    relations count visible in Table 2.
    """
    if not subject_uris:
        return {}
    counts: dict[str, int] = {}
    for subject_chunk in _chunked_uris(subject_uris):
        subj_values = " ".join(f"<{uri}>" for uri in subject_chunk)
        query = f"""
        PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
        SELECT ?s (COUNT(*) AS ?total) WHERE {{
            VALUES ?g {{ <{graph_uri}> }}
            GRAPH ?g {{
                VALUES ?s {{ {subj_values} }}
                ?s ?p ?o .
                FILTER(?p != rdf:type)
                FILTER(isIRI(?o))
            }}
        }}
        GROUP BY ?s
        """
        try:
            for row in triple_store.query(query):
                if not isinstance(row, ResultRow):
                    continue
                s_value = getattr(row, "s", None)
                total_value = getattr(row, "total", None)
                if s_value is None or total_value is None:
                    continue
                try:
                    counts[str(s_value)] = int(total_value)
                except (ValueError, TypeError):
                    continue
        except Exception:
            continue
    return counts


def _fetch_data_property_counts(
    triple_store: TripleStoreService,
    graph_uri: str,
    subject_uris: list[str],
) -> dict[str, int]:
    """Count datatype-property assertions per subject (triples where o is a Literal)."""
    if not subject_uris:
        return {}
    counts: dict[str, int] = {}
    for subject_chunk in _chunked_uris(subject_uris):
        subj_values = " ".join(f"<{uri}>" for uri in subject_chunk)
        query = f"""
        SELECT ?s (COUNT(*) AS ?total) WHERE {{
            VALUES ?g {{ <{graph_uri}> }}
            GRAPH ?g {{
                VALUES ?s {{ {subj_values} }}
                ?s ?p ?o .
                FILTER(isLiteral(?o))
            }}
        }}
        GROUP BY ?s
        """
        try:
            for row in triple_store.query(query):
                if not isinstance(row, ResultRow):
                    continue
                s_value = getattr(row, "s", None)
                total_value = getattr(row, "total", None)
                if s_value is None or total_value is None:
                    continue
                try:
                    counts[str(s_value)] = int(total_value)
                except (ValueError, TypeError):
                    continue
        except Exception:
            continue
    return counts


def _fetch_object_property_values(
    triple_store: TripleStoreService,
    graph_uri: str,
    subject_uris: list[str],
) -> dict[str, dict[str, dict[str, str]]]:
    """Fetch IRI-valued property values involving subject_uris as subject or object.

    Covers both outgoing (?s in subject_uris → ?o) and incoming (?s → ?o in subject_uris)
    relations between owl:NamedIndividuals.

    Returns dict[uri][predicate_uri] = {"uri": str, "label": str}
    """
    if not subject_uris:
        return {}
    out: dict[str, dict[str, dict[str, str]]] = {}

    for subject_chunk in _chunked_uris(subject_uris):
        subj_values = " ".join(f"<{uri}>" for uri in subject_chunk)
        outgoing_query = f"""
        PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
        PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
        PREFIX owl: <http://www.w3.org/2002/07/owl#>
        SELECT ?s ?p ?o ?oLabel WHERE {{
            GRAPH <{graph_uri}> {{
                VALUES ?s {{ {subj_values} }}
                ?s ?p ?o .
                ?o a owl:NamedIndividual .
                FILTER(isIRI(?o))
                FILTER(?p != rdf:type)
                OPTIONAL {{ ?o rdfs:label ?oLabel . }}
            }}
        }}
        """
        try:
            for row in triple_store.query(outgoing_query):
                if not isinstance(row, ResultRow):
                    continue
                s_uri = str(row.s)
                p_uri = str(row.p)
                o_uri = str(row.o)
                o_label_val = getattr(row, "oLabel", None)
                o_label = str(o_label_val) if o_label_val else _uri_fragment(o_uri)
                out.setdefault(s_uri, {}).setdefault(p_uri, {"uri": o_uri, "label": o_label})
        except Exception:
            continue

        incoming_query = f"""
        PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
        PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
        PREFIX owl: <http://www.w3.org/2002/07/owl#>
        SELECT ?s ?p ?o ?sLabel WHERE {{
            GRAPH <{graph_uri}> {{
                VALUES ?o {{ {subj_values} }}
                ?s ?p ?o .
                ?s a owl:NamedIndividual .
                FILTER(isIRI(?s))
                FILTER(?p != rdf:type)
                OPTIONAL {{ ?s rdfs:label ?sLabel . }}
            }}
        }}
        """
        try:
            for row in triple_store.query(incoming_query):
                if not isinstance(row, ResultRow):
                    continue
                s_uri = str(row.s)
                p_uri = str(row.p)
                o_uri = str(row.o)
                s_label_val = getattr(row, "sLabel", None)
                s_label = str(s_label_val) if s_label_val else _uri_fragment(s_uri)
                out.setdefault(o_uri, {}).setdefault(p_uri, {"uri": s_uri, "label": s_label})
        except Exception:
            continue

    return out


def _fetch_range_relation_counts(
    triple_store: TripleStoreService,
    graph_uri: str,
    object_uris: list[str],
) -> dict[str, int]:
    """Count incoming object-property edges per instance (triples where ?o is the instance)."""
    if not object_uris:
        return {}
    counts: dict[str, int] = {}
    for object_chunk in _chunked_uris(object_uris):
        obj_values = " ".join(f"<{uri}>" for uri in object_chunk)
        query = f"""
        PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
        SELECT ?o (COUNT(*) AS ?total) WHERE {{
            VALUES ?g {{ <{graph_uri}> }}
            GRAPH ?g {{
                VALUES ?o {{ {obj_values} }}
                ?s ?p ?o .
                FILTER(?p != rdf:type)
                FILTER(isIRI(?s))
            }}
        }}
        GROUP BY ?o
        """
        try:
            for row in triple_store.query(query):
                if not isinstance(row, ResultRow):
                    continue
                o_value = getattr(row, "o", None)
                total_value = getattr(row, "total", None)
                if o_value is None or total_value is None:
                    continue
                try:
                    counts[str(o_value)] = int(total_value)
                except (ValueError, TypeError):
                    continue
        except Exception:
            continue
    return counts


def _get_subjects_graph_batch(
    triple_store: TripleStoreService,
    subject_uris: list[str],
    graph_names: list[str],
    depth: int = 2,
) -> Graph:
    """Fetch all triples for a batch of subjects in a single CONSTRUCT query.

    Equivalent to calling SPARQLUtils.get_subject_graph once per URI, but in one
    round-trip to the triple store. With depth=2 also follows IRI objects to
    pull their labels/types.
    """
    graph = Graph()
    if not subject_uris or depth <= 0:
        return graph

    values_subjects = " ".join(f"<{u}>" for u in subject_uris)
    values_graphs = " ".join(f"<{g}>" for g in graph_names)

    construct_clauses: list[str] = []
    where_clauses: list[str] = []
    for i in range(depth):
        if i == 0:
            construct_clauses.append("?s ?p0 ?o0 .")
            where_clauses.append("?s ?p0 ?o0 .")
        else:
            construct_clauses.append(f"?o{i - 1} ?p{i} ?o{i} .")
            where_clauses.append(f"OPTIONAL {{ ?o{i - 1} ?p{i} ?o{i} . FILTER(isIRI(?o{i - 1})) }}")

    sparql = f"""
    PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
    PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
    PREFIX owl: <http://www.w3.org/2002/07/owl#>
    CONSTRUCT {{ {" ".join(construct_clauses)} }}
    WHERE {{
        VALUES ?s {{ {values_subjects} }}
        VALUES ?g {{ {values_graphs} }}
        GRAPH ?g {{
            {" ".join(where_clauses)}
        }}
    }}
    """
    for triple in triple_store.query(sparql):
        graph.add(triple)  # type: ignore[arg-type]
    return graph


def _build_network_from_subject_graph(
    triple_store: TripleStoreService,
    workspace_id: str,
    subject_graph: Graph,
    limit: int,
) -> GraphNetworkData:
    """Walk a pre-fetched subject graph and build the GraphNetworkData payload.

    Replaces the per-row inner loop that previously triggered N+1 SPARQL
    queries — assumes all triples needed for nodes/edges are already in
    ``subject_graph``.
    """
    nodes: dict[str, dict[str, Any]] = {}
    edges: dict[str, dict[str, Any]] = {}

    for s, p, o in subject_graph:
        subject_uri = str(s)
        subject_label_value = subject_graph.value(URIRef(subject_uri), RDFS.label)
        subject_label = str(subject_label_value) if subject_label_value else subject_uri
        subject_types = list(subject_graph.objects(URIRef(subject_uri), RDF.type))
        if OWL.NamedIndividual not in subject_types:
            continue
        if o == OWL.NamedIndividual or p == RDFS.label:
            continue
        if subject_uri not in nodes:
            nodes[subject_uri] = {"uri": subject_uri, "label": subject_label}
        if "type" not in nodes[subject_uri]:
            class_type = next(
                (
                    str(subject_type)
                    for subject_type in subject_types
                    if subject_type not in {OWL.NamedIndividual, OWL.Class}
                ),
                None,
            )
            if class_type:
                nodes[subject_uri]["type"] = class_type
                nodes[subject_uri]["type_label"] = _get_ontology_label(triple_store, class_type)
                bfo_parent = _get_bfo_parent_for_class(triple_store, class_type)
                nodes[subject_uri]["bfo_parent_iri"] = bfo_parent or ""
        if isinstance(o, Literal):
            nodes[subject_uri][_get_ontology_label(triple_store, str(p))] = str(o)
        elif isinstance(o, URIRef) and p != RDF.type:
            object_uri = str(o)
            edge_id = hashlib.sha256(f"{subject_uri}|{str(p)}|{object_uri}".encode()).hexdigest()
            if edge_id not in edges:
                object_label_value = subject_graph.value(URIRef(object_uri), RDFS.label)
                object_label = str(object_label_value) if object_label_value else object_uri
                edges[edge_id] = {
                    "id": edge_id,
                    "label": _get_ontology_label(triple_store, str(p)),
                    "source_id": subject_uri,
                    "source_label": subject_label,
                    "target_id": object_uri,
                    "target_label": object_label,
                }

    graph_nodes: list[GraphNodeData] = []
    graph_edges: list[GraphEdgeData] = []

    for node_data in list(nodes.values())[: int(limit)]:
        node_id = str(node_data.get("uri", "") or "").strip()
        if not node_id:
            continue
        _excluded = {"uri", "label", "type", "type_label"}
        graph_nodes.append(
            GraphNodeData(
                id=node_id,
                workspace_id=workspace_id,
                type=str(node_data.get("type_label") or node_data.get("type") or "unknown"),
                label=str(node_data.get("label") or node_id),
                properties={
                    key.split("/")[-1]: value
                    for key, value in node_data.items()
                    if key not in _excluded and (value != "unknown" or key == "bfo_parent_iri")
                },
            )
        )

    for edge_data in list(edges.values())[: int(limit)]:
        source_id = str(edge_data.get("source_id", "") or "").strip()
        target_id = str(edge_data.get("target_id", "") or "").strip()
        if not source_id or not target_id:
            continue
        graph_edges.append(
            GraphEdgeData(
                id=str(
                    edge_data.get("id") or f"{source_id}|{edge_data.get('label', '')}|{target_id}"
                ),
                workspace_id=workspace_id,
                source_id=source_id,
                target_id=target_id,
                source_label=str(edge_data.get("source_label") or source_id),
                target_label=str(edge_data.get("target_label") or target_id),
                type=str(edge_data.get("label") or "related"),
                properties={},
            )
        )

    return GraphNetworkData(nodes=graph_nodes, edges=graph_edges)


# @_cache(
#     lambda triple_store, workspace_id, graph_names, graph_filters: (
#         f"list_individuals_{str(triple_store)}_{workspace_id}_{str(graph_names)}_{str(graph_filters)}"
#     ),
#     DataType.JSON,
#     ttl=timedelta(days=1),
# )
def _list_individuals(
    triple_store: TripleStoreService,
    workspace_id: str,
    graph_names: list[str],
    graph_filters: list[dict[str, str | None]],
    limit: int = 200,
    depth: int = 2,
) -> GraphNetworkData:
    values = " ".join(f"<{name}>" for name in graph_names)
    filter_clauses: list[str] = []
    for filter_item in graph_filters:
        parts: list[str] = []
        subject_uri = filter_item.get("subject_uri")
        predicate_uri = filter_item.get("predicate_uri")
        object_uri = filter_item.get("object_uri")
        if subject_uri:
            parts.append(f"?s = <{subject_uri}>")
        if predicate_uri:
            parts.append(f"?p = <{predicate_uri}>")
        if object_uri:
            parts.append(f"?o = <{object_uri}>")
        if parts:
            filter_clauses.append(f"({' && '.join(parts)})")
    triple_filter_clause = f"FILTER({' || '.join(filter_clauses)})" if filter_clauses else ""

    query = f"""
    PREFIX owl: <http://www.w3.org/2002/07/owl#>
    SELECT DISTINCT ?uri
    WHERE {{
        VALUES ?g {{ {values} }}
        GRAPH ?g {{
            ?s ?p ?o .
            ?s a owl:NamedIndividual ;
            FILTER(?s != owl:NamedIndividual)
            {triple_filter_clause}
            BIND(?s AS ?uri)
        }}
    }}
    LIMIT {int(limit)}
    """
    subject_uris = [str(row.uri) for row in triple_store.query(query) if isinstance(row, ResultRow)]
    subject_graph = _get_subjects_graph_batch(
        triple_store=triple_store,
        subject_uris=subject_uris,
        graph_names=graph_names,
        depth=depth,
    )
    return _build_network_from_subject_graph(
        triple_store=triple_store,
        workspace_id=workspace_id,
        subject_graph=subject_graph,
        limit=limit,
    )


def _search_individuals(
    triple_store: TripleStoreService,
    workspace_id: str,
    graph_names: list[str],
    search_query: str,
    limit: int = 200,
    depth: int = 2,
) -> GraphNetworkData:
    values = " ".join(f"<{name}>" for name in graph_names)
    escaped = _escape_sparql_string(search_query)

    query = f"""
    PREFIX owl: <http://www.w3.org/2002/07/owl#>
    PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
    SELECT DISTINCT ?uri
    WHERE {{
        VALUES ?g {{ {values} }}
        GRAPH ?g {{
            ?s a owl:NamedIndividual ;
               rdfs:label ?label .
            FILTER(CONTAINS(LCASE(STR(?label)), "{escaped}"))
            BIND(?s AS ?uri)
        }}
    }}
    LIMIT {int(limit)}
    """
    subject_uris = [str(row.uri) for row in triple_store.query(query) if isinstance(row, ResultRow)]
    subject_graph = _get_subjects_graph_batch(
        triple_store=triple_store,
        subject_uris=subject_uris,
        graph_names=graph_names,
        depth=depth,
    )
    return _build_network_from_subject_graph(
        triple_store=triple_store,
        workspace_id=workspace_id,
        subject_graph=subject_graph,
        limit=limit,
    )


def _build_graph_overview(
    triple_store: TripleStoreService, graph_uri: URIRef, limit: int = 500
) -> GraphOverviewData:
    query = f"""
    PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
    PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
    PREFIX owl: <http://www.w3.org/2002/07/owl#>
    SELECT ?uri ?label ?type
    WHERE {{
        GRAPH <{str(graph_uri)}> {{
            ?uri a owl:NamedIndividual ;
                 rdfs:label ?label ;
                 rdf:type ?type .
            FILTER(?type != owl:NamedIndividual)
        }}
    }}
    LIMIT {int(limit)}
    """
    rows = triple_store.query(query)
    nodes: list[dict[str, Any]] = []
    class_dict: dict[str, str] = {}
    type_counts: dict[str, int] = {}
    for row in rows:
        assert isinstance(row, ResultRow)
        class_uri = str(row.type)
        class_label = class_dict.get(class_uri)
        if not class_label:
            class_label = _get_ontology_label(triple_store, class_uri)
            class_dict[class_uri] = class_label
        type_counts[class_label] = type_counts.get(class_label, 0) + 1
        nodes.append(
            {
                "uri": str(row.uri),
                "label": str(row.label),
                "type": str(row.type),
                "type_label": class_label,
            }
        )

    node_uris = [node["uri"] for node in nodes]
    edges: list[dict[str, Any]] = []
    if node_uris:
        values_clause = " ".join(f"<{uri}>" for uri in node_uris)
        query_edges = f"""
        PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
        SELECT ?s ?p ?o
        WHERE {{
            GRAPH <{str(graph_uri)}> {{
                VALUES ?s {{ {values_clause} }}
                ?s ?p ?o .
                FILTER(?p != rdf:type && isIRI(?o))
            }}
        }}
        """
        for row_edge in triple_store.query(query_edges):
            assert isinstance(row_edge, ResultRow)
            edges.append({"s": str(row_edge.s), "p": str(row_edge.p), "o": str(row_edge.o)})

    count_query = f"""
    PREFIX owl: <http://www.w3.org/2002/07/owl#>
    SELECT (COUNT(DISTINCT ?uri) AS ?total)
    WHERE {{
        GRAPH <{str(graph_uri)}> {{
            ?uri a owl:NamedIndividual .
        }}
    }}
    """
    count_rows = list(triple_store.query(count_query))
    total_instances = (
        int(count_rows[0].total)
        if count_rows and isinstance(count_rows[0], ResultRow)
        else len(nodes)
    )

    kpis: dict[str, Any] = {
        "total_instances": total_instances,
        "total_relationships": len(edges),
        "average_degree": (2 * len(edges) / len(nodes)) if nodes else 0,
        "density": (len(edges) / (len(nodes) * (len(nodes) - 1))) if len(nodes) > 1 else 0,
    }
    instances_by_class = [
        {"type": node_type, "count": count}
        for node_type, count in sorted(type_counts.items(), key=lambda item: (-item[1], item[0]))
    ]
    return GraphOverviewData(kpis=kpis, instances_by_class=instances_by_class)


@_cache(
    lambda triple_store, graph_uri: _scope_cache_key(triple_store, f"graph_kpis_{graph_uri}"),
    DataType.JSON,
    ttl=_GRAPH_DERIVED_TTL,
)
def _get_graph_kpis(triple_store: TripleStoreService, graph_uri: str) -> dict[str, int]:
    def _count(sparql: str) -> int:
        try:
            for row in triple_store.query(sparql):
                if not isinstance(row, ResultRow):
                    continue
                val = getattr(row, "total", None)
                return int(val) if val is not None else 0
        except Exception:
            pass
        return 0

    individuals = _count(f"""
    PREFIX owl: <http://www.w3.org/2002/07/owl#>
    SELECT (COUNT(DISTINCT ?s) AS ?total)
    WHERE {{
        GRAPH <{graph_uri}> {{
            ?s a owl:NamedIndividual .
        }}
    }}
    """)

    relations = _count(f"""
    PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
    SELECT (COUNT(*) AS ?total)
    WHERE {{
        GRAPH <{graph_uri}> {{
            ?s ?p ?o .
            FILTER(?p != rdf:type)
            FILTER(isIRI(?o))
        }}
    }}
    """)

    properties = _count(f"""
    SELECT (COUNT(*) AS ?total)
    WHERE {{
        GRAPH <{graph_uri}> {{
            ?s ?p ?o .
            FILTER(isLiteral(?o))
        }}
    }}
    """)

    classes = _count(f"""
    PREFIX owl: <http://www.w3.org/2002/07/owl#>
    PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
    SELECT (COUNT(DISTINCT ?type) AS ?total)
    WHERE {{
        GRAPH <{graph_uri}> {{
            ?s rdf:type ?type .
            FILTER(?type != owl:NamedIndividual)
        }}
    }}
    """)

    return {
        "individuals": individuals,
        "relations": relations,
        "properties": properties,
        "classes": classes,
    }


@_cache(
    lambda triple_store, graph_uri: _scope_cache_key(triple_store, f"network_schema_{graph_uri}"),
    DataType.JSON,
    ttl=_GRAPH_DERIVED_TTL,
)
def _build_network_schema(
    triple_store: TripleStoreService, graph_uri: str
) -> dict[str, list[dict[str, Any]]]:
    """Aggregate class-level nodes and edges for the network schema view."""
    class_counts: dict[str, int] = {}
    class_counts_query = f"""
    PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
    PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
    PREFIX owl: <http://www.w3.org/2002/07/owl#>
    SELECT ?cls (COUNT(DISTINCT ?s) AS ?total)
    WHERE {{
        VALUES ?g {{ <{graph_uri}> }}
        GRAPH ?g {{
            ?s rdf:type ?cls .
        }}
        FILTER(?cls != owl:NamedIndividual)
        FILTER(?cls != owl:Class)
        FILTER(?cls != rdfs:Class)
        FILTER(isIRI(?cls))
    }}
    GROUP BY ?cls
    """
    try:
        for row in triple_store.query(class_counts_query):
            if not isinstance(row, ResultRow):
                continue
            cls_value = getattr(row, "cls", None)
            if cls_value is None:
                continue
            class_uri = str(cls_value)
            if not class_uri:
                continue
            total_value = getattr(row, "total", None)
            try:
                count = int(total_value) if total_value is not None else 0
            except (ValueError, TypeError):
                count = 0
            class_counts[class_uri] = class_counts.get(class_uri, 0) + count
    except Exception:
        class_counts = {}

    edge_counts: dict[tuple[str, str, str], int] = {}
    edge_query = f"""
    PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
    PREFIX owl: <http://www.w3.org/2002/07/owl#>
    SELECT ?domainClass ?rangeClass ?p (COUNT(*) AS ?total)
    WHERE {{
        VALUES ?g {{ <{graph_uri}> }}
        GRAPH ?g {{
            ?s ?p ?o .
            ?s a owl:NamedIndividual .
            ?o a owl:NamedIndividual .
            ?s rdf:type ?domainClass .
            ?o rdf:type ?rangeClass .
            FILTER(?p != rdf:type)
            FILTER(?domainClass != owl:NamedIndividual)
            FILTER(?rangeClass != owl:NamedIndividual)
            FILTER(isIRI(?domainClass))
            FILTER(isIRI(?rangeClass))
        }}
    }}
    GROUP BY ?domainClass ?rangeClass ?p
    """
    try:
        for row in triple_store.query(edge_query):
            if not isinstance(row, ResultRow):
                continue
            domain_class = getattr(row, "domainClass", None)
            range_class = getattr(row, "rangeClass", None)
            predicate = getattr(row, "p", None)
            if domain_class is None or range_class is None or predicate is None:
                continue
            domain_uri = str(domain_class)
            range_uri = str(range_class)
            relation_uri = str(predicate)
            if not domain_uri or not range_uri or not relation_uri:
                continue
            total_value = getattr(row, "total", None)
            try:
                count = int(total_value) if total_value is not None else 0
            except (ValueError, TypeError):
                count = 0
            key = (domain_uri, range_uri, relation_uri)
            edge_counts[key] = edge_counts.get(key, 0) + count
            class_counts.setdefault(domain_uri, 0)
            class_counts.setdefault(range_uri, 0)
    except Exception:
        edge_counts = {}

    # Labels and BFO buckets are resolved in bulk. Doing this per class/relation
    # cost 2N + E sequential SPARQL round-trips on a cold cache, which dominated
    # the load time of the network view; batching makes it 2 to 3 queries.
    all_class_uris = set(class_counts)
    relation_label_uris = {relation_uri for (_, _, relation_uri) in edge_counts}
    raw_labels = _batch_ontology_labels(triple_store, sorted(all_class_uris | relation_label_uris))
    bfo_parents = _batch_bfo_parents(triple_store, sorted(all_class_uris))

    def _display_label(uri: str) -> str:
        label = raw_labels.get(uri, "")
        if not label or label == uri:
            return _uri_fragment(uri) or uri
        return label

    label_cache = {class_uri: _display_label(class_uri) for class_uri in all_class_uris}
    bfo_cache = {class_uri: bfo_parents.get(class_uri, "") for class_uri in all_class_uris}

    nodes = [
        {
            "class_uri": class_uri,
            "class_label": label_cache[class_uri],
            "count": count,
            "bfo_parent_iri": bfo_cache[class_uri],
        }
        for class_uri, count in class_counts.items()
    ]
    nodes.sort(key=lambda item: (-int(item["count"]), str(item["class_label"]).lower()))

    edges: list[dict[str, Any]] = []
    for (domain_uri, range_uri, relation_uri), count in edge_counts.items():
        relation_label = _display_label(relation_uri)
        edges.append(
            {
                "source_class_uri": domain_uri,
                "target_class_uri": range_uri,
                "relation_uri": relation_uri,
                "relation_label": relation_label,
                "count": count,
            }
        )
    edges.sort(
        key=lambda item: (
            -int(item["count"]),
            str(item["relation_label"]).lower(),
            str(item["source_class_uri"]).lower(),
        )
    )

    return {"nodes": nodes, "edges": edges}


@_cache(
    lambda triple_store, graph_uri: _scope_cache_key(triple_store, f"discover_classes_{graph_uri}"),
    DataType.JSON,
    ttl=_GRAPH_DERIVED_TTL,
)
def _discover_classes_data(
    triple_store: TripleStoreService, graph_uri: str
) -> list[dict[str, Any]]:
    query = f"""
    PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
    PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
    PREFIX owl: <http://www.w3.org/2002/07/owl#>
    SELECT ?cls (COUNT(DISTINCT ?s) AS ?total)
    WHERE {{
        VALUES ?g {{ <{graph_uri}> }}
        GRAPH ?g {{
            ?s rdf:type ?cls .
        }}
        FILTER(?cls != owl:NamedIndividual)
        FILTER(?cls != owl:Class)
        FILTER(?cls != rdfs:Class)
        FILTER(isIRI(?cls))
    }}
    GROUP BY ?cls
    ORDER BY DESC(?total)
    """
    counts: dict[str, int] = {}
    try:
        for row in triple_store.query(query):
            if not isinstance(row, ResultRow):
                continue
            cls_value = getattr(row, "cls", None)
            if cls_value is None:
                continue
            class_uri = str(cls_value)
            if not class_uri:
                continue
            total_value = getattr(row, "total", None)
            try:
                count = int(total_value) if total_value is not None else 0
            except (ValueError, TypeError):
                count = 0
            counts[class_uri] = counts.get(class_uri, 0) + count
    except Exception:
        counts = {}

    if not counts:
        distinct_query = f"""
        PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
        PREFIX owl: <http://www.w3.org/2002/07/owl#>
        SELECT DISTINCT ?cls ?s
        WHERE {{
            VALUES ?g {{ <{graph_uri}> }}
            GRAPH ?g {{
                ?s rdf:type ?cls .
            }}
            FILTER(?cls != owl:NamedIndividual)
            FILTER(isIRI(?cls))
        }}
        """
        try:
            for row in triple_store.query(distinct_query):
                if not isinstance(row, ResultRow):
                    continue
                cls_value = getattr(row, "cls", None)
                if cls_value is None:
                    continue
                class_uri = str(cls_value)
                if not class_uri:
                    continue
                counts[class_uri] = counts.get(class_uri, 0) + 1
        except Exception:
            pass

    results: list[dict[str, Any]] = []
    for class_uri, count in counts.items():
        try:
            label = _get_ontology_label(triple_store, class_uri)
        except Exception:
            label = ""
        if not label or label == class_uri:
            label = _uri_fragment(class_uri) or class_uri
        results.append({"uri": class_uri, "label": label, "count": count})
    results.sort(key=lambda item: (-int(item["count"]), str(item["label"]).lower()))
    return results


def _normalize_role_label(role_label: str | None) -> str:
    normalized = (role_label or "unknown").strip().lower()
    return normalized or "unknown"


def _get_or_create_knowledge_graph_role(
    store: NexusCatalogStore, role_label: str
) -> KnowledgeGraphRole:
    normalized = _normalize_role_label(role_label)
    if normalized == "admin":
        raise ValueError("Admin role cannot be assigned to user-created graphs.")
    query = f"""
    PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
    PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
    PREFIX nexus: <http://ontology.naas.ai/nexus/>
    SELECT ?role WHERE {{
        GRAPH <{NEXUS_GRAPH_URI}> {{
            ?role rdf:type nexus:KnowledgeGraphRole ;
                  rdfs:label ?label .
            FILTER(LCASE(STR(?label)) = "{_escape_sparql_string(normalized)}")
        }}
    }}
    LIMIT 1
    """
    for row in store.query(query):
        assert isinstance(row, ResultRow)
        role_uri = getattr(row, "role", None)
        if role_uri is not None:
            return KnowledgeGraphRole(_uri=str(role_uri), label=normalized)
    role = KnowledgeGraphRole(label=normalized)
    store.insert(role.rdf(), graph_name=NEXUS_GRAPH_URI)
    return role


_IRI = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:[^\s<>\"{}|\\^`]+$")


def _require_iri(value: str) -> None:
    """An IRI safe to put between ``<>`` in SPARQL; else ``GraphQuerySpecError``."""
    if not _IRI.match(value or ""):
        raise GraphQuerySpecError(f"Not an IRI: {value!r}")


def _individual_objects(store: Any, subject: URIRef, graph: URIRef) -> list[tuple[Any, Any]]:
    rows = store.query(f"SELECT ?p ?o WHERE {{ GRAPH <{graph}> {{ <{subject}> ?p ?o }} }}")
    return [(row.p, row.o) for row in rows if isinstance(row, ResultRow)]


def _individual_triples(store: Any, uri: URIRef, graph: URIRef) -> list[tuple[Any, Any, Any]]:
    """The triples of ``graph`` with ``uri`` as subject, then those with it as object."""
    found = [(uri, p, o) for p, o in _individual_objects(store, uri, graph)]
    rows = store.query(f"SELECT ?s ?p WHERE {{ GRAPH <{graph}> {{ ?s ?p <{uri}> }} }}")
    seen = set(found)
    for row in rows:
        if isinstance(row, ResultRow) and (row.s, row.p, uri) not in seen:
            found.append((row.s, row.p, uri))
    return found


class GraphService:
    def __init__(
        self,
        triple_store_getter: Callable[[], TripleStoreService] | None = None,
        access_scope: GraphAccessScope | None = None,
        read_model: GraphReadModel | None = None,
    ) -> None:
        self._triple_store_getter = triple_store_getter
        self.access_scope = access_scope
        # The read model (#1737): told of every write, read by the list, KPI and search
        # paths. None: those read the triple store, as before.
        self.read_model = read_model

    # ── Internal ──────────────────────────────────────────────────────────────

    def for_scope(self, scope: GraphAccessScope) -> GraphService:
        return GraphService(self._get_catalog_store, access_scope=scope, read_model=self.read_model)

    async def _projected(self, iri: str, change: str) -> None:
        """Tell the read model of a successful write. Never raises: the write stands,
        the reconciliation repairs a projection that failed."""
        if self.read_model is None:
            return
        try:
            if change == "written":
                await self.read_model.graph_written(iri)
            elif change == "removed":
                await self.read_model.graph_removed(iri)
            else:
                await self.read_model.graph_data_changed(iri)
        except Exception as exc:  # noqa: BLE001 - a projection never fails the write
            logger.warning(f"Read model: projecting {iri} ({change}) failed: {exc}")

    def _get_triple_store(self) -> Any:
        if self.access_scope is None:
            raise GraphAccessError("A workspace graph scope is required")
        return WorkspaceGraphStore(self._get_catalog_store(), self.access_scope)

    def _get_nexus_store(self) -> NexusCatalogStore:
        """Nexus's application graph (labels, roles, view filters): Nexus's own."""
        return NexusCatalogStore(self._get_catalog_store())

    def _get_catalog_store(self) -> TripleStoreService:
        if self._triple_store_getter is not None:
            return self._triple_store_getter()
        try:
            from naas_abi import ABIModule

            return ABIModule.get_instance().engine.services.triple_store
        except Exception as exc:
            raise GraphServiceUnavailableError(
                "Triple store is not initialized. Load API through naas_abi.ABIModule."
            ) from exc

    # ── Public API ────────────────────────────────────────────────────────────

    @workspace_graph_operation()
    async def explorer_catalog(self, workspace_id: str, graph_uris: list[str]) -> dict[str, Any]:
        from naas_abi.apps.nexus.apps.api.app.services.graph.explorer import (
            catalog,
            resolve_graphs,
            snapshot_class_counts,
        )

        packs = await self._explorer_packs(workspace_id)
        # Empty client selection = all readable graphs.
        graphs_for_catalog = resolve_graphs(packs, graph_uris)
        # Class counts come from the same per-graph snapshots as the dashboard
        # KPIs (one queued scan per graph, cached 5 min) rather than a combined
        # scan of every graph that competes with them for Fuseki. Graphs still
        # computing are listed in ``pending``; the sidebar polls until empty.
        store = self._get_catalog_store()
        snapshots = await self._graph_snapshots(graphs_for_catalog)
        ready = [snap for snap in snapshots.values() if snap is not None]
        class_counts = snapshot_class_counts(ready)
        # The classes' labels and hierarchy cost two store reads (a property path over
        # the schema): kept per graphs and counts, in the scope's generation, so a
        # write to a graph read here moves the key and the next call reads again.
        digest = hashlib.sha1(
            repr((sorted(graphs_for_catalog), sorted(class_counts.items()))).encode()
        ).hexdigest()
        key = f"{_scope_cache_prefix(self._get_triple_store())}explorer_catalog_v3_{digest}"

        def read() -> dict[str, Any]:
            # Only the classes are kept: the graphs (labels, can_write) are the caller's.
            hit, kept = _cache_lookup(key, _GRAPH_DERIVED_TTL)
            classes = kept if hit and isinstance(kept, list) else None
            found = catalog(
                store,
                packs,
                graphs_for_catalog,
                str(SCHEMA_GRAPH_URI),
                class_counts=class_counts,
                classes=classes,
            )
            # A hierarchy that failed to read is read again by the next call.
            if found.pop("complete") and classes is None and graphs_for_catalog:
                try:
                    _cache.set_json(key, found["classes"])
                except Exception:  # a cache that cannot write only costs the next read
                    pass
            return found

        result = dict(await asyncio.to_thread(read))
        result["pending"] = sorted(uri for uri, snap in snapshots.items() if snap is None)
        if not graph_uris:
            result["selected_graphs"] = []
        result["permissions"] = {
            "can_create_graph": bool(self.access_scope and self.access_scope.can_create)
        }
        return result

    def _explorer_snapshot_keys(self, graph_uris: list[str]) -> dict[str, str]:
        prefix = _scope_cache_prefix(self._get_triple_store())
        return {uri: f"{prefix}explorer_snapshot_v3_{uri}" for uri in graph_uris}

    @workspace_graph_operation()
    async def explorer_overview(self, workspace_id: str, graph_uris: list[str]) -> dict[str, Any]:
        from naas_abi.apps.nexus.apps.api.app.services.graph.explorer import (
            overview,
            resolve_graphs,
        )

        packs = await self._explorer_packs(workspace_id)
        # Empty client selection = every readable graph, consolidated from
        # per-graph snapshots. Graphs are pack-scoped here, so snapshots query
        # the raw store with an explicit GRAPH IRI (as the catalog does).
        selected = resolve_graphs(packs, graph_uris)
        store = self._get_catalog_store()
        snapshots = await self._graph_snapshots(selected)
        # Consolidating every graph's snapshot is CPU work: off the event loop, so
        # other requests are not held behind it.
        result = await asyncio.to_thread(
            lambda: overview(
                store,
                packs,
                selected,
                str(SCHEMA_GRAPH_URI),
                snapshot=lambda _, uri: snapshots[uri],
            )
        )
        # Each graph's logo (its heading's, its card's): one read of the Nexus graph.
        logos = await asyncio.to_thread(self._graph_logos_sync)
        for key in ("graphs", "graph_metrics"):
            result[key] = [
                {
                    **entry,
                    **logos.get(entry["uri"], {"logo": None, "logo_path": None, "logo_src": None}),
                }
                for entry in result.get(key, [])
            ]
        result["permissions"] = {
            "can_create_graph": bool(self.access_scope and self.access_scope.can_create)
        }
        # When the oldest of these counts was computed: the page says "computed N min ago".
        computed = sorted(
            snap["computed_at"] for snap in snapshots.values() if snap and snap.get("computed_at")
        )
        result["computed_at"] = computed[0] if computed else None
        result["read_model"] = self.read_model is not None
        return result

    @workspace_graph_operation()
    async def explorer_recount(self, workspace_id: str, graph_uri: str) -> dict[str, Any]:
        """Count one graph again now, as its page asks (#2023): a graph the caller reads
        on the page. A write counts its graph itself; this is the hand-made recount, for
        what reached the store another way (a SPARQL update, the store directly)."""
        from naas_abi.apps.nexus.apps.api.app.services.graph.explorer import resolve_graphs

        if not graph_uri:
            raise GraphQuerySpecError("A graph is required.")
        resolve_graphs(await self._explorer_packs(workspace_id), [graph_uri])
        if self.read_model is None:
            # No read model: the per-graph snapshots are counted again once they expire.
            return {"graph_uri": graph_uri, "computed_at": None, "triples": None}
        stats = await self.read_model.recount_graph(graph_uri)
        return {
            "graph_uri": graph_uri,
            "computed_at": stats.computed_at.isoformat(),
            "triples": stats.triples,
        }

    async def _graph_snapshots(self, graph_uris: list[str]) -> dict[str, dict[str, Any] | None]:
        """Each graph's counts, ``None`` while they are being computed. From the read
        model (#1737) when there is one: never counted while the page waits, missing
        ones counted in the background. Else the per-graph snapshot cache."""
        if self.read_model is None:
            return await asyncio.to_thread(
                _explorer_snapshots,
                self._get_catalog_store(),
                self._explorer_snapshot_keys(graph_uris),
                _EXPLORER_SNAPSHOT_WAIT_SECONDS,
            )
        found = await self.read_model.stats(graph_uris, GRAPH)
        return {uri: _stats_snapshot(uri, found.get(uri)) for uri in graph_uris}

    @workspace_graph_operation()
    async def search_terms(
        self,
        workspace_id: str,
        graph_uris: list[str],
        class_uris: list[str],
        text: str,
        limit: int,
        kinds: list[str] | None = None,
        offset: int = 0,
    ) -> list[dict[str, Any]] | None:
        """Classes and individuals whose label or IRI holds ``text``, from the read
        model's term index (#1737), in the graphs the caller reads here (those asked
        for, else all). With ``kinds`` and no text, those terms A-Z from ``offset``.
        ``None`` when the index cannot answer (no read model, or a graph not indexed
        yet): the caller searches the store instead."""
        from naas_abi.apps.nexus.apps.api.app.services.graph.explorer import resolve_graphs
        from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.port import (
            CLASS,
            TermQuery,
        )

        if self.read_model is None:
            return None
        packs = await self._explorer_packs(workspace_id)
        graphs = resolve_graphs(packs, graph_uris)
        if not graphs:
            return []
        indexed = await self.read_model.stats(graphs, GRAPH)
        if len(indexed) < len(graphs):
            return None
        terms = await self.read_model.search(
            TermQuery(
                text=text,
                graphs=frozenset(graphs),
                types=frozenset(class_uris),
                kinds=frozenset(kinds or []),
                limit=limit,
                offset=offset,
            )
        )
        hits: dict[tuple[str, str], dict[str, Any]] = {}
        for term in terms:
            if term.kind == CLASS:
                key = ("class", term.iri)
                hit = hits.setdefault(
                    key,
                    {
                        "uri": term.iri,
                        "label": term.label,
                        "kind": "class",
                        "class_uri": term.iri,
                        "class_label": term.label,
                        "graph_uri": term.graph,
                        "instance_count": 0,
                    },
                )
                hit["instance_count"] += term.instances
            else:
                hits[(term.graph, term.iri)] = {
                    "uri": term.iri,
                    "label": term.label,
                    "kind": "individual",
                    "class_uri": term.type,
                    "class_label": term.type_label or term.type,
                    "graph_uri": term.graph,
                    "instance_count": 0,
                }
        return list(hits.values())

    @workspace_graph_operation()
    async def explorer_instances(
        self,
        workspace_id: str,
        graph_uris: list[str],
        class_uris: list[str],
        search: str,
        offset: int,
        limit: int,
        predicate: str = "",
    ) -> dict[str, Any]:
        from naas_abi.apps.nexus.apps.api.app.services.graph.explorer import (
            instances,
            resolve_graphs,
        )

        packs = await self._explorer_packs(workspace_id)
        pack_uris = sorted({g.uri for pack in packs for g in pack.graphs})
        if graph_uris:
            selected = resolve_graphs(packs, graph_uris)
        elif class_uris or search.strip() or predicate:
            selected = pack_uris
        else:
            selected = []
        # Several graphs: the term index pages their individuals (A-Z, at once over 200
        # graphs); the store reads only that page's details. Not indexed yet, a
        # relationship's subjects, or a class filter (the index keeps one class per
        # individual, the store every one): the store pages them itself.
        page = None
        if len(selected) > 1 and not predicate and not class_uris:
            hits = await self.search_terms(
                workspace_id,
                selected,
                [],
                search.strip(),
                limit + 1,
                kinds=["individual"],
                offset=offset,
            )
            if hits is not None:
                pairs = [(hit["graph_uri"], hit["uri"]) for hit in hits]
                page = (pairs[:limit], len(pairs) > limit)
        return await asyncio.to_thread(
            lambda: instances(
                self._get_catalog_store(),
                selected,
                class_uris,
                search,
                offset,
                limit,
                str(SCHEMA_GRAPH_URI),
                predicate=predicate,
                page=page,
            ),
        )

    @workspace_graph_operation()
    async def explorer_network(
        self,
        workspace_id: str,
        graph_uris: list[str],
        class_uris: list[str],
        search: str,
        offset: int,
        limit: int,
        instance_uris: list[str] | None = None,
    ) -> dict[str, Any]:
        from naas_abi.apps.nexus.apps.api.app.services.graph.explorer import (
            network,
            resolve_graphs,
        )

        packs = await self._explorer_packs(workspace_id)
        selected = resolve_graphs(packs, graph_uris) if graph_uris else []
        return await asyncio.to_thread(
            lambda: network(
                self._get_triple_store(),
                selected,
                class_uris,
                search,
                offset,
                limit,
                str(SCHEMA_GRAPH_URI),
                instance_uris=instance_uris,
            ),
        )

    @workspace_graph_operation()
    async def explorer_neighbors(
        self,
        workspace_id: str,
        graph_uris: list[str],
        instance_uri: str,
        direction: str,
        predicate: str,
        offset: int,
        limit: int,
    ) -> dict[str, Any]:
        """One page of an individual's neighbours in the readable graphs asked for (#2025)."""
        from naas_abi.apps.nexus.apps.api.app.services.graph.explorer import (
            neighbors,
            resolve_graphs,
        )

        packs = await self._explorer_packs(workspace_id)
        selected = resolve_graphs(packs, graph_uris) if graph_uris else []
        return await asyncio.to_thread(
            lambda: neighbors(
                self._get_triple_store(),
                selected,
                instance_uri,
                str(SCHEMA_GRAPH_URI),
                direction=direction,
                predicate=predicate,
                offset=offset,
                limit=limit,
            ),
        )

    @workspace_graph_operation()
    async def explorer_opening(self, workspace_id: str, centre: str) -> dict[str, Any]:
        """``centre`` and what stands around it, over every graph of the scope (#2347)."""
        from naas_abi.apps.nexus.apps.api.app.services.graph.explorer import resolve_graphs
        from naas_abi.apps.nexus.apps.api.app.services.graph.opening import opening

        graphs = resolve_graphs(await self._explorer_packs(workspace_id), [])
        found = await asyncio.to_thread(
            lambda: opening(self._get_triple_store(), graphs, centre, str(SCHEMA_GRAPH_URI))
        )
        return {**found, "graph_uris": graphs}

    @workspace_graph_operation()
    async def explorer_paths(
        self, workspace_id: str, graph_uris: list[str], search: PathSearch
    ) -> dict[str, Any]:
        """The paths between two individuals in the readable graphs asked for (#2027)."""
        from naas_abi.apps.nexus.apps.api.app.services.graph.explorer import resolve_graphs

        packs = await self._explorer_packs(workspace_id)
        selected = resolve_graphs(packs, graph_uris) if graph_uris else []
        # The search stops itself between two reads; this answers for a store that hangs.
        return await self._bounded(
            search.timeout_seconds + PATHS_GRACE_SECONDS,
            lambda: find_paths(self._get_triple_store(), selected, search, str(SCHEMA_GRAPH_URI)),
        )

    async def _bounded(self, seconds: float, read: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        """``read`` off the event loop, given up after ``seconds``: the store has no limit
        per query, and the thread ends with the read that hangs."""
        try:
            return await asyncio.wait_for(asyncio.to_thread(read), seconds)
        except TimeoutError as exc:
            raise GraphServiceUnavailableError("The graph store took too long to answer.") from exc

    @workspace_graph_operation()
    async def explorer_timeline(
        self, workspace_id: str, graph_uris: list[str], search: TimelineSearch
    ) -> dict[str, Any]:
        """The dated individuals of the readable graphs asked for, page by page (#2028). The
        date properties come from the graphs' inventories (the read model's), or from the
        graphs while one of them has none."""
        from naas_abi.apps.nexus.apps.api.app.services.graph.explorer import resolve_graphs

        packs = await self._explorer_packs(workspace_id)
        selected = resolve_graphs(packs, graph_uris)
        known = [
            known_dates(uri, snap["temporal"])
            for uri, snap in (await self._graph_snapshots(selected)).items()
            if snap and snap.get("temporal")
        ]
        return await self._bounded(
            TIMELINE_SECONDS,
            lambda: timeline(
                self._get_triple_store(), selected, search, str(SCHEMA_GRAPH_URI), known
            ),
        )

    @workspace_graph_operation()
    async def clear_cache(self, workspace_id: str) -> None:
        """Invalidate this workspace's caches without flushing other workspaces."""
        namespace = self._get_triple_store().cache_namespace
        _advance_scope(namespace)
        INVALIDATION.tell_others(CHANNEL_SCOPE, namespace)

    @workspace_graph_operation()
    async def list_graphs(self, workspace_id: str) -> list[GraphPackData]:
        # Every triple-store call below is blocking I/O. Running it directly in
        # this coroutine froze the whole event loop — and because the sidebar and
        # the graph page both request /api/graph/list on load, that stall was
        # serialising every other request the browser had in flight.
        records = await self.read_model.graph_catalog() if self.read_model is not None else None
        packs = await asyncio.to_thread(self._list_graphs_sync, records)
        assert self.access_scope is not None
        return [
            GraphPackData(role_label=pack.role_label, graphs=visible)
            for pack in packs
            if (
                visible := [
                    replace(g, can_write=g.uri in self.access_scope.writable)
                    for g in pack.graphs
                    if g.uri in self.access_scope.readable
                ]
            )
        ]

    async def _explorer_packs(self, workspace_id: str) -> list[GraphPackData]:
        """The graphs the Knowledge graph page shows: the caller's, less the technical
        ones (the schema graph the ontologies are loaded into, Nexus's own graph)."""
        packs = await self.list_graphs(workspace_id)
        return [
            GraphPackData(role_label=pack.role_label, graphs=shown)
            for pack in packs
            if (shown := [g for g in pack.graphs if URIRef(g.uri) not in _PROTECTED_URIS])
        ]

    def _list_graphs_sync(self, records: list[GraphRecord] | None = None) -> list[GraphPackData]:
        """The packs before the caller's filter. From the read model's rows when given
        (#1737); else from Nexus's catalog (kept in this process, ``_CATALOG``, #1849).
        Both add the graphs of the caller's view the catalog does not list."""
        if records is not None:
            return self._packs_of_records(records)
        role_graphs: dict[str, list[GraphInfoData]] = {}
        seen_uris: set[str] = set()
        for graph in _CATALOG.rows(self._get_catalog_store(), _read_catalog):
            seen_uris.add(graph.uri)
            role_graphs.setdefault(graph.role_label, []).append(graph)

        if unlisted := self._unlisted(seen_uris):
            role_graphs.setdefault("unknown", []).extend(unlisted)

        packed_graphs: list[GraphPackData] = []
        for role_label in sorted(role_graphs):
            graphs = sorted(role_graphs[role_label], key=lambda graph: graph.label.lower())
            packed_graphs.append(GraphPackData(role_label=role_label, graphs=graphs))
        return packed_graphs

    def _unlisted(self, listed: set[str]) -> list[GraphInfoData]:
        """The graphs of the caller's view (granted, or owned) the catalog does not list
        yet. Not from store.list_graphs(): that enumerates every named graph and stalls
        the dropdown behind store I/O. One of the platform's (#2235, the graph about the
        caller #2236) that is not listed is not written yet: there is nothing to show."""
        readable = self.access_scope.readable if self.access_scope is not None else frozenset()
        return [
            GraphInfoData(id=graph_id, uri=uri, label=graph_id, role_label="unknown")
            for uri in readable - listed
            if URIRef(uri) not in _PROTECTED_URIS and not is_platform_graph(uri)
            for graph_id in (uri.rstrip("/").split("/")[-1] or uri,)
        ]

    def _packs_of_records(self, records: list[GraphRecord]) -> list[GraphPackData]:
        role_graphs: dict[str, list[GraphInfoData]] = {}
        seen_uris: set[str] = set()
        for record in records:
            seen_uris.add(record.iri)
            role_label = (record.role or "unknown").strip().lower() or "unknown"
            role_graphs.setdefault(role_label, []).append(
                GraphInfoData(
                    id=record.iri.split("/")[-1],
                    uri=record.iri,
                    label=record.label,
                    role_label=role_label,
                    updated_at=record.updated_at.isoformat() if record.updated_at else None,
                    description=record.description or None,
                )
            )
        if unlisted := self._unlisted(seen_uris):
            role_graphs.setdefault("unknown", []).extend(unlisted)
        return [
            GraphPackData(
                role_label=role_label,
                graphs=sorted(role_graphs[role_label], key=lambda graph: graph.label.lower()),
            )
            for role_label in sorted(role_graphs)
        ]

    @workspace_graph_operation()
    async def list_graph_roles(self, workspace_id: str) -> list[str]:
        packs = await self.list_graphs(workspace_id)
        roles = sorted({pack.role_label for pack in packs if pack.role_label})
        if "unknown" not in roles:
            roles.append("unknown")
        return roles

    @workspace_graph_operation(create=True)
    async def create_graph(
        self,
        workspace_id: str,
        label: str,
        description: str | None,
        user_id: str,
        role_label: str | None = None,
    ) -> GraphInfoData:
        created = await asyncio.to_thread(
            self._create_graph_sync, workspace_id, label, description, user_id, role_label
        )
        await self._projected(created.uri, "written")
        return created

    def _create_graph_sync(
        self,
        workspace_id: str,
        label: str,
        description: str | None,
        user_id: str,
        role_label: str | None = None,
    ) -> GraphInfoData:
        store = self._get_catalog_store()
        nexus = self._get_nexus_store()
        graph_label = label.strip()
        graph_id = graph_slug(graph_label)
        new_graph_uri = URIRef(self.new_graph_iri(graph_label))
        # Named by its slug alone: one already there (anyone's) is refused, not suffixed.
        if self._graph_taken(store, str(new_graph_uri)):
            raise GraphNameTakenError(
                f"A graph named {graph_id!r} exists already ({new_graph_uri}): choose another name."
            )
        # The kernel's create rule places the graph in the workspace the call
        # names (and refuses a caller who may not create graphs there): the
        # route authorized this user in ``workspace_id`` before getting here.
        with use_call_context(
            replace(current_call_context(), container=_workspace_container(workspace_id))
        ):
            store.create_graph(new_graph_uri)
        normalized_role = _normalize_role_label(role_label)
        try:
            knowledge_graph_role = _get_or_create_knowledge_graph_role(nexus, normalized_role)
            new_graph = KnowledgeGraph(
                _uri=new_graph_uri,
                label=graph_label,
                created=datetime.now(UTC),
                creator=user_id,
                has_knowledge_graph_role=[knowledge_graph_role],
            )
            if description:
                # As typed (spaces, accents): a description is text, not a name.
                new_graph.description = description
            nexus.insert(new_graph.rdf(), graph_name=NEXUS_GRAPH_URI)
        finally:
            # The catalog lists it (``_CATALOG``), here and in the other processes;
            # also when the insert failed late (a timeout may hide a completed write).
            _invalidate_graph_cache(str(new_graph_uri))
        return GraphInfoData(
            id=graph_id,
            uri=str(new_graph_uri),
            label=graph_label,
            role_label=normalized_role,
            can_write=True,
        )

    @workspace_graph_operation(write=True)
    async def discard_new_graph(self, workspace_id: str, graph_uri: str) -> None:
        """Take back a graph this request made in ``workspace_id`` when what followed
        failed (sharing it at creation): the graph, its placement and what Nexus kept of
        it. The caller writes it (a scope read after it was made); dropping it is done as
        ``api``, because its creator may hold no right to drop a graph (a Member)."""
        uri = URIRef(graph_uri)
        if uri in _PROTECTED_URIS:
            raise GraphProtectedError("Schema or Nexus graph cannot be deleted.")

        def discard() -> None:
            with as_service_account("api"):
                self._get_catalog_store().drop_graph(uri)
            self._remove_subject_and_object_triples(self._get_nexus_store(), uri, NEXUS_GRAPH_URI)

        await asyncio.to_thread(discard)
        _invalidate_graph_cache(graph_uri)
        await self._projected(graph_uri, "removed")

    @staticmethod
    def new_graph_iri(label: str) -> str:
        """The IRI a graph labelled ``label`` gets: ``<namespace>graph/<slug>``.

        Raises ``GraphNameInvalidError`` when the label gives no slug.
        """
        slug = graph_slug(label.strip())
        if not slug:
            raise GraphNameInvalidError(
                "The graph name needs a letter or a digit: it names the graph's IRI."
            )
        try:
            return graph_iri(ONTOLOGY_NAMESPACE, slug)
        except InvalidGraphSlugError as exc:
            raise GraphNameInvalidError(str(exc)) from exc

    def _graph_taken(self, store: TripleStoreService, graph_uri: str) -> bool:
        """Whether ``graph_uri`` names a graph already: a system graph, a named graph of
        the store, or a ``KnowledgeGraph`` record. Read as Nexus, whoever asks: a graph
        of a workspace the caller cannot see is taken too."""
        if URIRef(graph_uri) in _PROTECTED_URIS or is_nexus_system_graph(graph_uri):
            return True
        nexus = NexusCatalogStore(store)
        if any(str(raw_uri) == graph_uri for raw_uri in nexus.list_graphs()):
            return True
        query = f"ASK {{ GRAPH <{NEXUS_GRAPH_URI}> {{ <{graph_uri}> ?p ?o . }} }}"
        return bool(nexus.query(query).askAnswer)

    def _graph_exists(self, store: TripleStoreService, graph_uri: str) -> bool:
        """A graph exists if it is a named graph in the store or carries Nexus metadata.

        Matches the leniency of :meth:`list_graphs`, which also surfaces graphs that live
        in the triple store but were never registered as ``KnowledgeGraph`` instances.
        """
        if any(str(raw_uri) == graph_uri for raw_uri in store.list_graphs()):
            return True
        meta_query = f"""
        SELECT ?p WHERE {{
            GRAPH <{NEXUS_GRAPH_URI}> {{ <{graph_uri}> ?p ?o . }}
        }}
        LIMIT 1
        """
        return any(True for _ in self._get_nexus_store().query(meta_query))

    @workspace_graph_operation()
    async def get_graph(self, workspace_id: str, graph_uri: str) -> GraphDetailData:
        """Fetch metadata (label, description, role) for a single graph to pre-fill edits.

        Metadata is readable for any graph authorized by :meth:`list_graphs`, even
        one not registered as a ``KnowledgeGraph`` in the Nexus graph (defaults are used for
        missing fields). Raises ``ValueError`` only when the graph does not exist at all.
        """
        return await asyncio.to_thread(self._get_graph_sync, graph_uri)

    def _get_graph_sync(self, graph_uri: str) -> GraphDetailData:
        store = self._get_catalog_store()
        nexus = self._get_nexus_store()
        query = f"""
        PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
        PREFIX nexus: <http://ontology.naas.ai/nexus/>
        SELECT ?label ?description ?role_label
        WHERE {{
            GRAPH <{NEXUS_GRAPH_URI}> {{
                OPTIONAL {{ <{graph_uri}> rdfs:label ?label . }}
                OPTIONAL {{ <{graph_uri}> nexus:description ?description . }}
                OPTIONAL {{
                    <{graph_uri}> nexus:hasKnowledgeGraphRole ?role_uri .
                    ?role_uri rdfs:label ?role_label .
                }}
            }}
        }}
        LIMIT 1
        """
        graph_id = graph_uri.split("/")[-1]
        label: str | None = None
        description: str | None = None
        role_label: str | None = None
        for row in nexus.query(query):
            assert isinstance(row, ResultRow)
            label = str(row.label) if row.label else None
            description = str(row.description) if row.description else None
            role_label = (
                str(row.role_label).strip().lower() if row.role_label is not None else None
            ) or None
            break

        if not (label or description or role_label) and not self._graph_exists(store, graph_uri):
            raise ValueError(f"Graph not found: {graph_uri}")

        return GraphDetailData(
            id=graph_id,
            uri=graph_uri,
            label=label or graph_id,
            description=description,
            role_label=role_label or "unknown",
        )

    @workspace_graph_operation(write=True)
    async def update_graph(
        self,
        workspace_id: str,
        graph_uri: str,
        label: str,
        description: str | None,
        role_label: str | None = None,
    ) -> GraphDetailData:
        """Update a graph's label, description and role in place.

        The graph URI / id is its identity in the triple store and is never changed —
        only the descriptive metadata held in the Nexus graph is rewritten. Acts as an
        upsert: a graph that exists in the store but was never registered as a
        ``KnowledgeGraph`` in the Nexus graph is registered as part of the edit.
        """
        updated = await asyncio.to_thread(
            self._update_graph_sync, graph_uri, label, description, role_label
        )
        await self._projected(graph_uri, "written")
        return updated

    @workspace_graph_operation()
    async def graph_logo(self, workspace_id: str, graph_uri: str) -> dict[str, str | None]:
        """A graph's logo, as the Nexus graph holds it: a URL (``nexus:logo``) or a
        storage path (``nexus:logo_path``), each ``None`` when unset."""
        nexus = self._get_nexus_store()

        def read() -> dict[str, str | None]:
            found: dict[str, str | None] = {"logo": None, "logo_path": None}
            rows = nexus.query(
                f"""
                SELECT ?p ?o WHERE {{
                    GRAPH <{NEXUS_GRAPH_URI}> {{
                        <{graph_uri}> ?p ?o .
                        FILTER(?p IN (<{GRAPH_LOGO}>, <{GRAPH_LOGO_PATH}>) && isLiteral(?o))
                    }}
                }}
                """
            )
            for row in rows:
                if isinstance(row, ResultRow):
                    key = "logo" if str(row.p) == str(GRAPH_LOGO) else "logo_path"
                    found[key] = found[key] or str(row.o)
            found["logo_src"] = _logo_src(found["logo"])
            return found

        return await asyncio.to_thread(read)

    def _graph_logos_sync(self) -> dict[str, dict[str, str | None]]:
        """Every graph's logo the Nexus graph holds: ``{graph IRI: {logo, logo_path}}``."""
        found: dict[str, dict[str, str | None]] = {}
        rows = self._get_nexus_store().query(
            f"""
            SELECT ?g ?p ?o WHERE {{
                GRAPH <{NEXUS_GRAPH_URI}> {{
                    ?g ?p ?o .
                    FILTER(?p IN (<{GRAPH_LOGO}>, <{GRAPH_LOGO_PATH}>) && isLiteral(?o))
                }}
            }}
            """
        )
        for row in rows:
            if isinstance(row, ResultRow):
                entry = found.setdefault(str(row.g), {"logo": None, "logo_path": None})
                key = "logo" if str(row.p) == str(GRAPH_LOGO) else "logo_path"
                entry[key] = entry[key] or str(row.o)
        for entry in found.values():
            entry["logo_src"] = _logo_src(entry["logo"])
        return found

    @workspace_graph_operation(write=True)
    async def set_graph_logo(
        self, workspace_id: str, graph_uri: str, kind: str | None, value: str
    ) -> dict[str, str | None]:
        """Set a graph's logo in the Nexus graph: ``kind="url"`` holds ``value`` as its
        ``nexus:logo``, ``"path"`` as its ``nexus:logo_path``, ``None`` removes it. A
        graph has one logo: setting one removes the other."""
        uri = URIRef(graph_uri)
        if uri in _PROTECTED_URIS:
            raise GraphProtectedError("Schema or Nexus graph cannot be edited.")
        if kind not in (None, "url", "path"):
            raise ValueError(f"Unknown logo kind: {kind}")
        clean = value.strip()
        if kind and not clean:
            raise ValueError("A logo needs a URL or a path.")
        if kind == "path" and (".." in clean.split("/") or clean.startswith("/")):
            raise ValueError("Not a storage path.")
        nexus = self._get_nexus_store()

        def write() -> None:
            current = Graph()
            for row in nexus.query(
                f"""
                SELECT ?p ?o WHERE {{
                    GRAPH <{NEXUS_GRAPH_URI}> {{
                        <{graph_uri}> ?p ?o .
                        FILTER(?p IN (<{GRAPH_LOGO}>, <{GRAPH_LOGO_PATH}>))
                    }}
                }}
                """
            ):
                if isinstance(row, ResultRow):
                    current.add((uri, row.p, row.o))
            if len(current):
                nexus.remove(current, graph_name=NEXUS_GRAPH_URI)
            if kind:
                added = Graph()
                added.add((uri, GRAPH_LOGO if kind == "url" else GRAPH_LOGO_PATH, Literal(clean)))
                nexus.insert(added, graph_name=NEXUS_GRAPH_URI)

        await asyncio.to_thread(write)
        # The logo is no figure of the graph's: no recount (a write's projection would
        # count the whole graph again).
        return {
            "logo": clean if kind == "url" else None,
            "logo_path": clean if kind == "path" else None,
            "logo_src": _logo_src(clean) if kind == "url" else None,
        }

    @workspace_graph_operation()
    async def graph_holds_logo_path(self, workspace_id: str, graph_uri: str, path: str) -> bool:
        """Whether ``path`` is the graph's own logo_path: the only file its logo serves."""
        return (await self.graph_logo(workspace_id=workspace_id, graph_uri=graph_uri)).get(
            "logo_path"
        ) == path

    def _update_graph_sync(
        self,
        graph_uri: str,
        label: str,
        description: str | None,
        role_label: str | None = None,
    ) -> GraphDetailData:
        uri = URIRef(graph_uri)
        if uri in _PROTECTED_URIS:
            raise GraphProtectedError("Schema or Nexus graph cannot be edited.")
        store = self._get_catalog_store()
        nexus = self._get_nexus_store()

        description_uri = URIRef("http://ontology.naas.ai/nexus/description")
        role_link_uri = URIRef("http://ontology.naas.ai/nexus/hasKnowledgeGraphRole")
        graph_label = label.strip()
        if not graph_label:
            raise ValueError("Label is required.")
        normalized_role = _normalize_role_label(role_label)

        if not self._graph_exists(store, graph_uri):
            raise ValueError(f"Graph not found: {graph_uri}")

        # Replace only the predicates we manage (and when it changed), leaving creator /
        # created intact.
        to_remove = Graph()
        current_query = f"""
        PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
        SELECT ?p ?o
        WHERE {{
            GRAPH <{NEXUS_GRAPH_URI}> {{
                <{graph_uri}> ?p ?o .
                FILTER(?p IN (rdfs:label, <{description_uri}>, <{role_link_uri}>,
                              <{DCTERMS_MODIFIED}>))
            }}
        }}
        """
        for row in nexus.query(current_query):
            assert isinstance(row, ResultRow)
            to_remove.add((uri, row.p, row.o))
        clean_description = (description or "").strip()
        try:
            if len(to_remove) > 0:
                nexus.remove(to_remove, graph_name=NEXUS_GRAPH_URI)

            knowledge_graph_role = _get_or_create_knowledge_graph_role(nexus, normalized_role)
            to_add = Graph()
            # Ensure the graph is registered as a KnowledgeGraph (idempotent for
            # already-typed graphs; upgrades stray store-only graphs so list_graphs
            # shows the chosen role).
            to_add.add((uri, RDF.type, URIRef(KnowledgeGraph._class_uri)))
            to_add.add((uri, RDF.type, OWL.NamedIndividual))
            to_add.add((uri, RDFS.label, Literal(graph_label)))
            if clean_description:
                to_add.add((uri, description_uri, Literal(clean_description)))
            to_add.add((uri, role_link_uri, URIRef(str(knowledge_graph_role._uri))))
            to_add.add((uri, DCTERMS_MODIFIED, Literal(datetime.now(UTC), datatype=XSD.dateTime)))
            nexus.insert(to_add, graph_name=NEXUS_GRAPH_URI)
        finally:
            # Also when the remove landed and the insert did not.
            _invalidate_graph_cache(graph_uri)

        return GraphDetailData(
            id=graph_uri.split("/")[-1],
            uri=graph_uri,
            label=graph_label,
            description=clean_description or None,
            role_label=normalized_role,
        )

    @workspace_graph_operation(write=True)
    async def clear_graph(self, workspace_id: str, graph_uri: str) -> None:
        uri = URIRef(graph_uri)
        if uri in _PROTECTED_URIS:
            raise GraphProtectedError("Schema or Nexus graph cannot be cleared.")
        await asyncio.to_thread(self._get_triple_store().clear_graph, uri)
        _invalidate_graph_cache(graph_uri)
        await self._projected(graph_uri, "data")

    def _remove_subject_and_object_triples(
        self,
        store: Any,
        uri: URIRef,
        named_graph: URIRef,
    ) -> None:
        """Remove every triple in *named_graph* where *uri* appears as subject or object."""
        triples = Graph()
        forward_query = f"""
        SELECT ?p ?o
        WHERE {{
            GRAPH <{named_graph}> {{
                <{uri}> ?p ?o .
            }}
        }}
        """
        for row in store.query(forward_query):
            assert isinstance(row, ResultRow)
            triples.add((uri, row.p, row.o))
        inverse_query = f"""
        SELECT ?s ?p
        WHERE {{
            GRAPH <{named_graph}> {{
                ?s ?p <{uri}> .
            }}
        }}
        """
        for row in store.query(inverse_query):
            assert isinstance(row, ResultRow)
            triples.add((row.s, row.p, uri))
        if len(triples) > 0:
            store.remove(triples, graph_name=named_graph)

    @workspace_graph_operation(write=True)
    async def delete_graph(self, workspace_id: str, graph_uri: str) -> None:
        uri = URIRef(graph_uri)
        if uri in _PROTECTED_URIS:
            raise GraphProtectedError("Schema or Nexus graph cannot be deleted.")
        # The kernel drops the graph and its placement; what Nexus kept about it goes too.
        await asyncio.to_thread(self._get_catalog_store().drop_graph, uri)
        try:
            await asyncio.to_thread(
                self._remove_subject_and_object_triples,
                self._get_nexus_store(),
                uri,
                NEXUS_GRAPH_URI,
            )
        finally:
            _invalidate_graph_cache(graph_uri)
        await self._projected(graph_uri, "removed")

    @workspace_graph_operation(write=True)
    async def create_individual(
        self,
        workspace_id: str,
        graph_uri: str,
        label: str,
        class_uri: str | None,
        properties: dict[str, str] | None = None,
        relations: list[tuple[str, str]] | None = None,
    ) -> GraphNodeData:
        normalized_label = label.strip()
        if not normalized_label:
            raise ValueError("Individual label must not be empty.")
        target_graph = URIRef(graph_uri)
        if target_graph in _PROTECTED_URIS:
            raise GraphProtectedError(
                "Individuals cannot be inserted into the Schema or Nexus graph."
            )
        store = self._get_triple_store()
        individual_uri = URIRef(f"{graph_uri.rstrip('/')}/{uuid.uuid4()}")
        triples = Graph()
        triples.add((individual_uri, RDF.type, OWL.NamedIndividual))
        if class_uri:
            triples.add((individual_uri, RDF.type, URIRef(class_uri)))
        triples.add((individual_uri, RDFS.label, Literal(normalized_label)))
        inserted_properties: dict[str, str] = {str(RDFS.label): normalized_label}
        for prop_uri, raw_value in (properties or {}).items():
            normalized_prop = prop_uri.strip()
            normalized_value = raw_value.strip()
            if not normalized_prop or not normalized_value:
                continue
            if normalized_prop in _LABEL_PROPERTY_URIS:
                continue
            triples.add((individual_uri, URIRef(normalized_prop), Literal(normalized_value)))
            inserted_properties[normalized_prop] = normalized_value
        for predicate_uri, other_uri in relations or []:
            normalized_pred = predicate_uri.strip()
            normalized_other = other_uri.strip()
            if not normalized_pred or not normalized_other:
                continue
            triples.add((individual_uri, URIRef(normalized_pred), URIRef(normalized_other)))
        store.insert(triples, graph_name=target_graph)
        _invalidate_graph_cache(graph_uri)
        type_label = _get_ontology_label(store, class_uri) if class_uri else "owl:NamedIndividual"
        await self._projected(graph_uri, "data")
        return GraphNodeData(
            id=str(individual_uri),
            workspace_id=workspace_id,
            type=type_label,
            label=normalized_label,
            properties=inserted_properties,
        )

    @workspace_graph_operation(write=True)
    async def delete_individual(
        self,
        workspace_id: str,
        graph_uri: str,
        individual_uri: str,
        expected_triples: int | None = None,
    ) -> None:
        """Remove every triple of ``graph_uri`` the individual is in. With
        ``expected_triples`` (Remove instance's typed count), only when that many are
        there still; else ``GraphConflictError``."""
        target_graph = URIRef(graph_uri)
        if target_graph in _PROTECTED_URIS:
            raise GraphProtectedError(
                "Individuals cannot be deleted from the Schema or Nexus graph."
            )
        store = self._get_triple_store()
        _require_iri(individual_uri)
        if expected_triples is not None:
            found = await asyncio.to_thread(
                _individual_triples, store, URIRef(individual_uri), target_graph
            )
            if len(found) != expected_triples:
                raise GraphConflictError(
                    f"The instance is in {len(found)} triples now, not {expected_triples}: "
                    "review them again before removing it."
                )
        self._remove_subject_and_object_triples(
            store=store,
            uri=URIRef(individual_uri),
            named_graph=target_graph,
        )
        _invalidate_graph_cache(graph_uri)
        await self._projected(graph_uri, "data")

    @workspace_graph_operation()
    async def individual_triples(
        self, workspace_id: str, graph_uri: str, individual_uri: str
    ) -> list[IndividualTriple]:
        """Every triple of ``graph_uri`` the individual is in, as subject or as object:
        what removing it deletes."""
        _require_iri(individual_uri)
        _require_iri(graph_uri)
        store = self._get_triple_store()
        found = await asyncio.to_thread(
            _individual_triples, store, URIRef(individual_uri), URIRef(graph_uri)
        )
        return [
            IndividualTriple(
                subject=str(s),
                predicate=str(p),
                object=str(o),
                object_kind="literal" if isinstance(o, Literal) else "iri",
            )
            for s, p, o in found
        ]

    @workspace_graph_operation()
    async def term_definitions(
        self, workspace_id: str, graph_uri: str, iris: list[str]
    ) -> dict[str, str]:
        """The definitions the schema graph gives the terms an instance of ``graph_uri``
        uses (its properties, its class): what its page shows under a field's name."""
        from naas_abi.apps.nexus.apps.api.app.services.graph.explorer import (
            term_definitions,
        )

        _require_iri(graph_uri)
        for iri in iris:
            _require_iri(iri)
        store = self._get_catalog_store()
        return await asyncio.to_thread(term_definitions, store, list(iris), str(SCHEMA_GRAPH_URI))

    @workspace_graph_operation()
    async def term_examples(
        self, workspace_id: str, graph_uri: str, iris: list[str]
    ) -> dict[str, list[str]]:
        """The examples the schema graph gives the terms an instance of ``graph_uri``
        uses: shown with their definition."""
        from naas_abi.apps.nexus.apps.api.app.services.graph.explorer import term_examples

        _require_iri(graph_uri)
        for iri in iris:
            _require_iri(iri)
        store = self._get_catalog_store()
        return await asyncio.to_thread(term_examples, store, list(iris), str(SCHEMA_GRAPH_URI))

    @workspace_graph_operation()
    async def individual_holds_path(
        self, workspace_id: str, graph_uri: str, individual_uri: str, path: str
    ) -> bool:
        """Whether the individual has ``path`` as the value of one of its ``…path``
        properties (``logo_path``, ``logo storage path``) in ``graph_uri``: the one
        file of the storage its page may show (its logo)."""
        _require_iri(individual_uri)
        _require_iri(graph_uri)
        store = self._get_triple_store()
        found = await asyncio.to_thread(
            _individual_objects, store, URIRef(individual_uri), URIRef(graph_uri)
        )
        return any(
            isinstance(o, Literal)
            and str(o) == path
            and re.search(r"path$", str(p).rsplit("/", 1)[-1].rsplit("#", 1)[-1], re.I)
            for p, o in found
        )

    @workspace_graph_operation(write=True)
    async def save_individual(
        self,
        workspace_id: str,
        graph_uri: str,
        individual_uri: str,
        remove: list[IndividualValue],
        add: list[IndividualValue],
    ) -> dict[str, int]:
        """Save an individual's page: remove the triples ``(individual, p, o)`` of
        ``remove`` and insert those of ``add``, in its graph, through the triple store
        (one remove, one insert). An incoming relation (``direction="in"``) is the
        triple ``(o, p, individual)``. An edited literal keeps the datatype and language of
        the value it replaces. Raises ``GraphConflictError`` when a value to remove is
        no longer there (edited elsewhere since the page read it)."""
        target_graph = URIRef(graph_uri)
        if target_graph in _PROTECTED_URIS:
            raise GraphProtectedError("Individuals cannot be edited in the Schema or Nexus graph.")
        _require_iri(individual_uri)
        _require_iri(graph_uri)
        for change in [*remove, *add]:
            _require_iri(change.predicate_uri)
            if change.kind not in ("literal", "iri"):
                raise ValueError(f"Unknown value kind: {change.kind}")
            if change.direction not in ("out", "in"):
                raise ValueError(f"Unknown direction: {change.direction}")
            if change.direction == "in" and change.kind != "iri":
                raise ValueError("An incoming relation links an instance (an IRI).")
            if change.kind == "iri":
                _require_iri(change.value)
        outgoing_remove = [change for change in remove if change.direction == "out"]
        outgoing_add = [change for change in add if change.direction == "out"]
        incoming_remove = [change for change in remove if change.direction == "in"]
        incoming_add = [change for change in add if change.direction == "in"]
        subject = URIRef(individual_uri)
        store = self._get_triple_store()

        def write() -> dict[str, int]:
            current = _individual_objects(store, subject, target_graph)
            removed = Graph()
            replaced: dict[str, Literal] = {}
            for change in outgoing_remove:
                matches = [
                    o
                    for p, o in current
                    if str(p) == change.predicate_uri
                    and str(o) == change.value
                    and isinstance(o, Literal) == (change.kind == "literal")
                ]
                if not matches:
                    raise GraphConflictError(
                        "This instance changed since the page was opened: reload it."
                    )
                for o in matches:
                    removed.add((subject, URIRef(change.predicate_uri), o))
                    if isinstance(o, Literal):
                        replaced.setdefault(change.predicate_uri, o)
            kept = {(str(p), str(o)) for p, o in current} - {
                (str(p), str(o)) for _, p, o in removed
            }
            added = Graph()
            # Incoming relations: (other, p, individual).
            if incoming_remove or incoming_add:
                rows = store.query(
                    f"SELECT ?s ?p WHERE {{ GRAPH <{target_graph}> {{ ?s ?p <{subject}> }} }}"
                )
                pointing = {
                    (str(row.s), str(row.p))
                    for row in rows
                    if isinstance(row, ResultRow) and isinstance(row.s, URIRef)
                }
                for change in incoming_remove:
                    if (change.value, change.predicate_uri) not in pointing:
                        raise GraphConflictError(
                            "This instance changed since the page was opened: reload it."
                        )
                    removed.add((URIRef(change.value), URIRef(change.predicate_uri), subject))
                    pointing.discard((change.value, change.predicate_uri))
                for change in incoming_add:
                    if (change.value, change.predicate_uri) in pointing:
                        continue
                    added.add((URIRef(change.value), URIRef(change.predicate_uri), subject))
            for change in outgoing_add:
                if not change.value.strip() or (change.predicate_uri, change.value) in kept:
                    continue
                if change.kind == "iri":
                    added.add((subject, URIRef(change.predicate_uri), URIRef(change.value)))
                    continue
                like = replaced.get(change.predicate_uri)
                literal = (
                    Literal(change.value, lang=like.language)
                    if like is not None and like.language
                    else Literal(change.value, datatype=like.datatype)
                    if like is not None and like.datatype
                    else Literal(change.value)
                )
                added.add((subject, URIRef(change.predicate_uri), literal))
            if len(removed):
                store.remove(removed, graph_name=target_graph)
            if len(added):
                store.insert(added, graph_name=target_graph)
            return {"removed": len(removed), "added": len(added)}

        counts = await asyncio.to_thread(write)
        _invalidate_graph_cache(graph_uri)
        await self._projected(graph_uri, "data")
        return counts

    @workspace_graph_operation(write=True)
    async def add_data_property(
        self,
        workspace_id: str,
        graph_uri: str,
        individual_uri: str,
        predicate_uri: str,
        value: str,
    ) -> None:
        normalized_value = value.strip()
        if not normalized_value:
            raise ValueError("Data property value must not be empty.")
        target_graph = URIRef(graph_uri)
        if target_graph in _PROTECTED_URIS:
            raise GraphProtectedError("Properties cannot be added to the Schema or Nexus graph.")
        store = self._get_triple_store()
        triples = Graph()
        triples.add((URIRef(individual_uri), URIRef(predicate_uri), Literal(normalized_value)))
        store.insert(triples, graph_name=target_graph)
        _invalidate_graph_cache(graph_uri)
        await self._projected(graph_uri, "data")

    @workspace_graph_operation(write=True)
    async def delete_data_property(
        self,
        workspace_id: str,
        graph_uri: str,
        individual_uri: str,
        predicate_uri: str,
        value: str,
    ) -> None:
        target_graph = URIRef(graph_uri)
        if target_graph in _PROTECTED_URIS:
            raise GraphProtectedError(
                "Properties cannot be deleted from the Schema or Nexus graph."
            )
        store = self._get_triple_store()
        triples = Graph()
        triples.add((URIRef(individual_uri), URIRef(predicate_uri), Literal(value)))
        store.remove(triples, graph_name=target_graph)
        await self._projected(graph_uri, "data")

    @workspace_graph_operation(write=True)
    async def update_data_property(
        self,
        workspace_id: str,
        graph_uri: str,
        individual_uri: str,
        predicate_uri: str,
        old_value: str,
        new_value: str,
    ) -> None:
        target_graph = URIRef(graph_uri)
        if target_graph in _PROTECTED_URIS:
            raise GraphProtectedError("Properties cannot be updated in the Schema or Nexus graph.")
        store = self._get_triple_store()
        subj = URIRef(individual_uri)
        pred = URIRef(predicate_uri)
        old_triples = Graph()
        old_triples.add((subj, pred, Literal(old_value)))
        store.remove(old_triples, graph_name=target_graph)
        new_triples = Graph()
        new_triples.add((subj, pred, Literal(new_value)))
        store.insert(new_triples, graph_name=target_graph)
        await self._projected(graph_uri, "data")

    @workspace_graph_operation(write=True)
    async def add_object_property(
        self,
        workspace_id: str,
        graph_uri: str,
        individual_uri: str,
        predicate_uri: str,
        other_uri: str,
    ) -> None:
        normalized_other = other_uri.strip()
        if not normalized_other:
            raise ValueError("Relation target must not be empty.")
        target_graph = URIRef(graph_uri)
        if target_graph in _PROTECTED_URIS:
            raise GraphProtectedError("Properties cannot be added to the Schema or Nexus graph.")
        store = self._get_triple_store()
        triples = Graph()
        triples.add((URIRef(individual_uri), URIRef(predicate_uri), URIRef(normalized_other)))
        store.insert(triples, graph_name=target_graph)
        _invalidate_graph_cache(graph_uri)
        await self._projected(graph_uri, "data")

    @workspace_graph_operation(write=True)
    async def delete_object_property(
        self,
        workspace_id: str,
        graph_uri: str,
        individual_uri: str,
        predicate_uri: str,
        other_uri: str,
    ) -> None:
        target_graph = URIRef(graph_uri)
        if target_graph in _PROTECTED_URIS:
            raise GraphProtectedError(
                "Properties cannot be deleted from the Schema or Nexus graph."
            )
        store = self._get_triple_store()
        triples = Graph()
        triples.add((URIRef(individual_uri), URIRef(predicate_uri), URIRef(other_uri)))
        store.remove(triples, graph_name=target_graph)
        _invalidate_graph_cache(graph_uri)
        await self._projected(graph_uri, "data")

    @workspace_graph_operation(write=True)
    async def update_object_property(
        self,
        workspace_id: str,
        graph_uri: str,
        individual_uri: str,
        old_predicate_uri: str,
        old_other_uri: str,
        new_predicate_uri: str,
        new_other_uri: str,
    ) -> None:
        normalized_other = new_other_uri.strip()
        if not normalized_other:
            raise ValueError("Relation target must not be empty.")
        target_graph = URIRef(graph_uri)
        if target_graph in _PROTECTED_URIS:
            raise GraphProtectedError("Properties cannot be updated in the Schema or Nexus graph.")
        store = self._get_triple_store()
        subj = URIRef(individual_uri)
        old_triples = Graph()
        old_triples.add((subj, URIRef(old_predicate_uri), URIRef(old_other_uri)))
        store.remove(old_triples, graph_name=target_graph)
        new_triples = Graph()
        new_triples.add((subj, URIRef(new_predicate_uri), URIRef(normalized_other)))
        store.insert(new_triples, graph_name=target_graph)
        _invalidate_graph_cache(graph_uri)
        await self._projected(graph_uri, "data")

    @workspace_graph_operation()
    async def get_graph_kpis(self, workspace_id: str, graph_uri: str) -> GraphKpisData:
        store = self._get_triple_store()
        result, stale = await asyncio.to_thread(
            _read_stale_while_revalidate,
            _scope_cache_key(store, f"graph_kpis_{graph_uri}"),
            _get_graph_kpis,
            triple_store=store,
            graph_uri=graph_uri,
        )
        return GraphKpisData(
            individuals=result["individuals"],
            relations=result["relations"],
            properties=result["properties"],
            classes=result["classes"],
            stale=stale,
        )

    @workspace_graph_operation()
    async def get_network_schema(self, workspace_id: str, graph_uri: str) -> NetworkSchemaData:
        store = self._get_triple_store()
        result, stale = await asyncio.to_thread(
            _read_stale_while_revalidate,
            _scope_cache_key(store, f"network_schema_{graph_uri}"),
            _build_network_schema,
            triple_store=store,
            graph_uri=graph_uri,
        )
        return NetworkSchemaData(
            stale=stale,
            nodes=[
                NetworkSchemaNodeData(
                    class_uri=str(node["class_uri"]),
                    class_label=str(node["class_label"]),
                    count=int(node["count"]),
                    bfo_parent_iri=str(node.get("bfo_parent_iri") or ""),
                )
                for node in result.get("nodes", [])
            ],
            edges=[
                NetworkSchemaEdgeData(
                    source_class_uri=str(edge["source_class_uri"]),
                    target_class_uri=str(edge["target_class_uri"]),
                    relation_uri=str(edge["relation_uri"]),
                    relation_label=str(edge["relation_label"]),
                    count=int(edge["count"]),
                )
                for edge in result.get("edges", [])
            ],
        )

    @workspace_graph_operation()
    async def get_graph_overview(
        self, workspace_id: str, graph_uri: str, limit: int = 500
    ) -> GraphOverviewData:
        store = self._get_triple_store()
        return await asyncio.to_thread(
            _build_graph_overview, triple_store=store, graph_uri=URIRef(graph_uri), limit=limit
        )

    @workspace_graph_operation()
    async def get_graph_network(
        self, workspace_id: str, graph_uri: str, limit: int = 200
    ) -> GraphNetworkData:
        store = self._get_triple_store()
        return await asyncio.to_thread(
            _list_individuals,
            triple_store=store,
            workspace_id=workspace_id,
            graph_names=[graph_uri],
            graph_filters=[],
            limit=limit,
            depth=2,
        )

    @workspace_graph_operation()
    async def list_individuals(
        self,
        workspace_id: str,
        graph_names: list[str],
        graph_filters: list[dict[str, str | None]],
        limit: int = 200,
        depth: int = 2,
    ) -> GraphNetworkData:
        return await asyncio.to_thread(
            _list_individuals,
            triple_store=self._get_triple_store(),
            workspace_id=workspace_id,
            graph_names=graph_names,
            graph_filters=graph_filters,
            limit=limit,
            depth=depth,
        )

    @workspace_graph_operation()
    async def search_network(
        self,
        workspace_id: str,
        graph_uri: str,
        search_query: str,
        limit: int = 200,
    ) -> GraphNetworkData:
        return await asyncio.to_thread(
            _search_individuals,
            triple_store=self._get_triple_store(),
            workspace_id=workspace_id,
            graph_names=[graph_uri],
            search_query=search_query,
            limit=limit,
            depth=2,
        )

    @workspace_graph_operation()
    async def export_graph(
        self,
        workspace_id: str,
        graph_uri: str,
        format: str = "turtle",
    ) -> GraphExportData:
        """Export one named graph as ``turtle``, ``nt`` or ``xml`` (RDF/XML).

        The counts are read first (COUNT queries); the document is produced as
        ``chunks`` is iterated, from the store's ``export`` on one thread (some
        backends bind a result to the thread that opened it). N-Triples and
        Turtle stream one triple per line; RDF/XML needs the whole graph.
        """
        store = self._get_triple_store()
        triple_count, individuals = await asyncio.to_thread(_export_counts, store, graph_uri)
        return GraphExportData(
            triple_count=triple_count,
            named_individual_count=individuals,
            chunks=read_ahead(thread_frames(partial(_produce_export, store, graph_uri, format))),
        )

    async def analyze_graph_file(
        self,
        content: bytes,
        fmt: str,
    ) -> GraphAnalysisData:
        """Parse *content* as an RDF file and count subjects + triples per OWL type category.

        Each subject is assigned to exactly one category based on its highest-priority
        rdf:type (NamedIndividual > Class > Object/DatatypeProperty > Restriction > Unknown).
        The sum of all per-category triple counts equals total_triples; likewise for subjects.
        Parsing runs in a child process with a time limit, off the event loop, and
        loads no remote document.
        """
        return await asyncio.to_thread(_analyze_upload, content, fmt)

    @workspace_graph_operation(write=True)
    async def import_individuals_to_graph(
        self,
        workspace_id: str,
        content: bytes,
        fmt: str,
        graph_uri: str,
    ) -> int:
        """Parse *content* and insert all OWL NamedIndividual triples into *graph_uri*.

        Returns the number of triples inserted. Parsing runs as in
        ``analyze_graph_file``.
        """
        individual_graph = await asyncio.to_thread(_individuals_of_upload, content, fmt)
        store = self._get_triple_store()
        await asyncio.to_thread(store.insert, individual_graph, graph_name=URIRef(graph_uri))
        _invalidate_graph_cache(graph_uri)
        await self._projected(graph_uri, "data")
        return len(individual_graph)

    @workspace_graph_operation()
    async def get_network_parents(
        self,
        workspace_id: str,
        graph_names: list[str],
        node_iris: list[str],
    ) -> GraphNetworkData:
        """Return parent class nodes for the given frontier node IRIs.

        For each IRI the endpoint detects whether it is an individual or a class:
        - Individual (owl:NamedIndividual in data graph) → returns its rdf:type class + rdf:type edge.
        - Class (owl:Class in schema graph) → returns its rdfs:subClassOf parents + edges.

        One call per progressive level; the frontend advances the frontier.
        """
        if not node_iris:
            return GraphNetworkData(nodes=[], edges=[])
        return await asyncio.to_thread(
            self._get_network_parents_sync, workspace_id, graph_names, node_iris
        )

    def _get_network_parents_sync(
        self,
        workspace_id: str,
        graph_names: list[str],
        node_iris: list[str],
    ) -> GraphNetworkData:
        store = self._get_triple_store()

        iris_values = " ".join(f"<{iri}>" for iri in node_iris)
        graph_values = " ".join(f"<{name}>" for name in graph_names)

        new_nodes: dict[str, GraphNodeData] = {}
        new_edges: dict[str, GraphEdgeData] = {}

        # ── Case 1: individuals → fetch rdf:type from data graphs ────────────
        if graph_values:
            type_query = f"""
            PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
            PREFIX owl: <http://www.w3.org/2002/07/owl#>
            SELECT DISTINCT ?individual ?classType WHERE {{
                VALUES ?individual {{ {iris_values} }}
                VALUES ?g {{ {graph_values} }}
                GRAPH ?g {{
                    ?individual rdf:type ?classType .
                    FILTER(?classType != owl:NamedIndividual)
                    FILTER(isIRI(?classType))
                }}
            }}
            """
            individual_label_cache: dict[str, str] = {}
            for row in store.query(type_query):
                assert isinstance(row, ResultRow)
                ind_iri = str(row.individual)
                cls_iri = str(row.classType)

                # Class node
                if cls_iri not in new_nodes:
                    cls_label = _get_ontology_label(store, cls_iri)
                    bfo_parent = _get_bfo_parent_for_class(store, cls_iri)
                    new_nodes[cls_iri] = GraphNodeData(
                        id=cls_iri,
                        workspace_id=workspace_id,
                        type="Class",
                        label=cls_label,
                        properties={"bfo_parent_iri": bfo_parent or "", "is_class": True},
                    )

                # rdf:type edge: individual → class
                edge_id = f"{ind_iri}|rdf_type|{cls_iri}"
                if edge_id not in new_edges:
                    ind_label = individual_label_cache.get(ind_iri)
                    if ind_label is None:
                        ind_label = _get_ontology_label(store, ind_iri)
                        individual_label_cache[ind_iri] = ind_label
                    new_edges[edge_id] = GraphEdgeData(
                        id=edge_id,
                        workspace_id=workspace_id,
                        source_id=ind_iri,
                        target_id=cls_iri,
                        source_label=ind_label,
                        target_label=new_nodes[cls_iri].label,
                        type="rdf:type",
                        properties={"relation_kind": "is_a"},
                    )

        # ── Case 2: classes → fetch rdfs:subClassOf from schema graph ─────────
        parent_query = f"""
        PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
        SELECT DISTINCT ?subClass ?superClass WHERE {{
            GRAPH <{SCHEMA_GRAPH_URI}> {{
                VALUES ?subClass {{ {iris_values} }}
                ?subClass rdfs:subClassOf ?superClass .
                FILTER(isIRI(?superClass))
            }}
        }}
        """
        for row in store.query(parent_query):
            assert isinstance(row, ResultRow)
            sub_iri = str(row.subClass) if row.subClass else None
            super_iri = str(row.superClass) if row.superClass else None
            if not sub_iri or not super_iri:
                continue

            for iri in (sub_iri, super_iri):
                if iri not in new_nodes:
                    lbl = _get_ontology_label(store, iri)
                    bfo_parent = _get_bfo_parent_for_class(store, iri)
                    new_nodes[iri] = GraphNodeData(
                        id=iri,
                        workspace_id=workspace_id,
                        type="Class",
                        label=lbl,
                        properties={"bfo_parent_iri": bfo_parent or "", "is_class": True},
                    )

            edge_id = f"{sub_iri}|is_a|{super_iri}"
            if edge_id not in new_edges:
                new_edges[edge_id] = GraphEdgeData(
                    id=edge_id,
                    workspace_id=workspace_id,
                    source_id=sub_iri,
                    target_id=super_iri,
                    source_label=new_nodes[sub_iri].label,
                    target_label=new_nodes[super_iri].label,
                    type="is a",
                    properties={"relation_kind": "is_a"},
                )

        return GraphNetworkData(nodes=list(new_nodes.values()), edges=list(new_edges.values()))

    # ── Discovery ─────────────────────────────────────────────────────────────

    @workspace_graph_operation()
    async def discover_classes(self, workspace_id: str, graph_uri: str) -> list[DiscoveryClassData]:
        store = self._get_triple_store()
        rows = await asyncio.to_thread(
            _discover_classes_data, triple_store=store, graph_uri=graph_uri
        )
        return [
            DiscoveryClassData(
                uri=str(row["uri"]),
                label=str(row["label"]),
                count=int(row["count"]),
            )
            for row in rows
        ]

    @workspace_graph_operation()
    async def discover_all_classes(self, workspace_id: str) -> list[DiscoveryClassData]:
        store = self._get_triple_store()
        packs = await self.list_graphs(workspace_id)
        merged: dict[str, dict[str, Any]] = {}
        for pack in packs:
            for graph in pack.graphs:
                rows = await asyncio.to_thread(
                    _discover_classes_data, triple_store=store, graph_uri=graph.uri
                )
                for row in rows:
                    class_uri = str(row["uri"])
                    if not class_uri:
                        continue
                    if class_uri not in merged:
                        merged[class_uri] = {
                            "uri": class_uri,
                            "label": str(row["label"]),
                            "count": 0,
                        }
                    merged[class_uri]["count"] += int(row["count"])
        return [
            DiscoveryClassData(
                uri=item["uri"],
                label=item["label"],
                count=int(item["count"]),
            )
            for item in sorted(merged.values(), key=lambda row: str(row["label"]).lower())
        ]

    @workspace_graph_operation()
    async def discover_class_meta(
        self, workspace_id: str, class_uri: str
    ) -> DiscoveryClassMetaData:
        store = self._get_triple_store()
        normalized_uri = class_uri.strip()
        class_label = _get_ontology_label(store, normalized_uri) if normalized_uri else ""
        bfo_parent_iri = (
            _get_bfo_parent_for_class(store, normalized_uri) or "" if normalized_uri else ""
        )
        bfo_parent_label = (
            _get_ontology_label(store, bfo_parent_iri) or _uri_fragment(bfo_parent_iri)
            if bfo_parent_iri
            else ""
        )
        return DiscoveryClassMetaData(
            class_uri=normalized_uri,
            class_label=class_label,
            bfo_parent_iri=bfo_parent_iri,
            bfo_parent_label=bfo_parent_label,
        )

    @workspace_graph_operation()
    async def discover_class_datatype_properties(
        self, workspace_id: str, class_uri: str
    ) -> list[DiscoveryPropertyData]:
        store = self._get_triple_store()
        return await asyncio.to_thread(
            _discover_class_datatype_properties_sync, triple_store=store, class_uri=class_uri
        )

    @workspace_graph_operation()
    async def discover_class_object_properties(
        self, workspace_id: str, class_uri: str
    ) -> list[DiscoveryClassObjectPropertyData]:
        store = self._get_triple_store()
        return await asyncio.to_thread(
            _discover_class_object_properties_sync, triple_store=store, class_uri=class_uri
        )

    @workspace_graph_operation()
    async def discover_relation_targets(
        self,
        workspace_id: str,
        graph_uri: str,
        range_class_uris: list[str],
        individual_uris: list[str],
        search: str = "",
        limit: int = 200,
    ) -> list[DiscoveryRelationTargetData]:
        store = self._get_triple_store()
        return await asyncio.to_thread(
            _discover_relation_targets_sync,
            triple_store=store,
            graph_uri=graph_uri,
            range_class_uris=range_class_uris,
            individual_uris=individual_uris,
            search=search,
            limit=limit,
        )

    @workspace_graph_operation()
    async def discover_properties(
        self,
        workspace_id: str,
        graph_uri: str,
        class_uris: list[str],
    ) -> list[DiscoveryPropertyData]:
        return await asyncio.to_thread(
            self._discover_properties_sync, workspace_id, graph_uri, class_uris
        )

    def _discover_properties_sync(
        self,
        workspace_id: str,
        graph_uri: str,
        class_uris: list[str],
    ) -> list[DiscoveryPropertyData]:
        store = self._get_triple_store()
        if class_uris:
            values = " ".join(f"<{uri}>" for uri in class_uris)
            class_filter = f"VALUES ?cls {{ {values} }} ?s rdf:type ?cls ."
        else:
            class_filter = "?s rdf:type ?cls . FILTER(?cls != owl:NamedIndividual && isIRI(?cls))"
        query = f"""
        PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
        PREFIX owl: <http://www.w3.org/2002/07/owl#>
        SELECT DISTINCT ?p WHERE {{
            VALUES ?g {{ <{graph_uri}> }}
            GRAPH ?g {{
                {class_filter}
                ?s ?p ?o .
                FILTER(isLiteral(?o))
                FILTER(?p != rdf:type)
            }}
        }}
        """
        prop_uris: list[str] = []
        try:
            for row in store.query(query):
                if not isinstance(row, ResultRow):
                    continue
                p_value = getattr(row, "p", None)
                if p_value is None:
                    continue
                p_uri = str(p_value)
                if p_uri:
                    prop_uris.append(p_uri)
        except Exception:
            prop_uris = []

        # Always include rdfs:label and skos:prefLabel as canonical defaults
        for canonical in (
            "http://www.w3.org/2000/01/rdf-schema#label",
            "http://www.w3.org/2004/02/skos/core#prefLabel",
        ):
            if canonical not in prop_uris:
                prop_uris.append(canonical)

        results: list[DiscoveryPropertyData] = []
        seen: set[str] = set()
        for uri in prop_uris:
            if uri in seen:
                continue
            seen.add(uri)
            label = _get_ontology_label(store, uri)
            kind = _classify_property(store, uri)
            results.append(DiscoveryPropertyData(uri=uri, label=label, kind=kind))
        results.sort(key=lambda d: d.label.lower())
        return results

    @workspace_graph_operation()
    async def discover_instances(
        self,
        workspace_id: str,
        graph_uri: str,
        class_uris: list[str],
        property_uris: list[str],
        search: str,
        limit: int | None = None,
        offset: int = 0,
        enrich: bool = True,
    ) -> list[DiscoveryInstanceData]:
        return await asyncio.to_thread(
            self._discover_instances_sync,
            workspace_id,
            graph_uri,
            class_uris,
            property_uris,
            search,
            limit,
            offset,
            enrich,
        )

    def _discover_instances_sync(
        self,
        workspace_id: str,
        graph_uri: str,
        class_uris: list[str],
        property_uris: list[str],
        search: str,
        limit: int | None,
        offset: int,
        enrich: bool,
    ) -> list[DiscoveryInstanceData]:
        store = self._get_triple_store()
        pagination_clause = ""
        if limit is not None:
            effective_limit = int(limit)
            effective_offset = max(0, int(offset))
            pagination_clause = f"ORDER BY ?s\nLIMIT {effective_limit}"
            if effective_offset > 0:
                pagination_clause += f"\nOFFSET {effective_offset}"

        if class_uris:
            values = " ".join(f"<{uri}>" for uri in class_uris)
            class_filter = f"VALUES ?cls {{ {values} }} ?s rdf:type ?cls ."
        else:
            class_filter = "?s rdf:type ?cls ."

        search_clause = ""
        if search and search.strip():
            escaped = _escape_sparql_string(search.strip().lower())
            search_props = property_uris or ["http://www.w3.org/2000/01/rdf-schema#label"]
            search_values = " ".join(f"<{uri}>" for uri in search_props)
            search_clause = f"""
            {{
                ?s ?searchProp ?searchVal .
                VALUES ?searchProp {{ {search_values} }}
                FILTER(CONTAINS(LCASE(STR(?searchVal)), "{escaped}"))
            }}
            """

        query = f"""
        PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
        PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
        PREFIX owl: <http://www.w3.org/2002/07/owl#>
        SELECT DISTINCT ?s ?cls WHERE {{
            VALUES ?g {{ <{graph_uri}> }}
            GRAPH ?g {{
                {class_filter}
                FILTER(isIRI(?cls))
                FILTER(?cls != owl:NamedIndividual)
                FILTER(isIRI(?s))
                {search_clause}
            }}
        }}
        {pagination_clause}
        """

        instances: list[tuple[str, str]] = []
        seen_subjects: set[str] = set()
        try:
            for row in store.query(query):
                if not isinstance(row, ResultRow):
                    continue
                subject_value = getattr(row, "s", None)
                cls_value = getattr(row, "cls", None)
                if subject_value is None or cls_value is None:
                    continue
                subject_uri = str(subject_value)
                if not subject_uri or subject_uri in seen_subjects:
                    continue
                seen_subjects.add(subject_uri)
                instances.append((subject_uri, str(cls_value)))
        except Exception:
            instances = []

        if not instances:
            return []

        subject_uris = [subject for subject, _class in instances]
        requested_props = property_uris or ["http://www.w3.org/2000/01/rdf-schema#label"]

        object_prop_values: dict[str, dict[str, dict[str, str]]] = {}
        domain_counts: dict[str, int] = {}
        range_counts: dict[str, int] = {}
        data_property_counts: dict[str, int] = {}
        if enrich:
            # All five queries are independent reads — run them concurrently. The
            # Fuseki/TDB2 adapter documents that read queries are not serialised
            # by its write-lock (see ApacheJenaTDB2._post_query).
            with ThreadPoolExecutor(max_workers=5) as _pool:
                # Each read runs as the caller (a context is entered by one thread at a time).
                def _go(fn: Callable[..., Any], *args: Any) -> Future[Any]:
                    return _pool.submit(contextvars.copy_context().run, fn, *args)

                f_props = _go(
                    _fetch_property_values, store, graph_uri, subject_uris, requested_props
                )
                f_obj = _go(_fetch_object_property_values, store, graph_uri, subject_uris)
                f_domain = _go(_fetch_relation_counts, store, graph_uri, subject_uris)
                f_range = _go(_fetch_range_relation_counts, store, graph_uri, subject_uris)
                f_data = _go(_fetch_data_property_counts, store, graph_uri, subject_uris)
                prop_values = f_props.result()
                object_prop_values = f_obj.result()
                domain_counts = f_domain.result()
                range_counts = f_range.result()
                data_property_counts = f_data.result()
        else:
            prop_values = _fetch_property_values(store, graph_uri, subject_uris, requested_props)

        unique_classes = {class_uri for _subject, class_uri in instances}
        class_labels = {
            class_uri: _get_ontology_label(store, class_uri) or _uri_fragment(class_uri)
            for class_uri in unique_classes
        }
        bfo_by_class = {
            class_uri: _get_bfo_parent_for_class(store, class_uri) or ""
            for class_uri in unique_classes
        }
        bfo_labels = {
            class_uri: (
                _get_ontology_label(store, bfo_uri) or _uri_fragment(bfo_uri) if bfo_uri else ""
            )
            for class_uri, bfo_uri in bfo_by_class.items()
        }

        results: list[DiscoveryInstanceData] = []
        for subject_uri, class_uri in instances:
            label_value = prop_values.get(subject_uri, {}).get(
                "http://www.w3.org/2000/01/rdf-schema#label"
            )
            label = label_value or _uri_fragment(subject_uri)
            bfo_bucket_uri = bfo_by_class.get(class_uri, "") if enrich else ""
            results.append(
                DiscoveryInstanceData(
                    uri=subject_uri,
                    label=label,
                    class_uri=class_uri,
                    class_label=class_labels.get(class_uri, _uri_fragment(class_uri)),
                    properties=prop_values.get(subject_uri, {}),
                    object_properties=object_prop_values.get(subject_uri, {}),
                    domain_relations_count=domain_counts.get(subject_uri, 0),
                    range_relations_count=range_counts.get(subject_uri, 0),
                    properties_count=data_property_counts.get(subject_uri, 0),
                    bfo_bucket_uri=bfo_bucket_uri,
                    bfo_bucket_label=bfo_labels.get(class_uri, "") if enrich else "",
                )
            )
        results.sort(key=lambda item: item.label.lower())
        return results

    @workspace_graph_operation()
    async def discover_instance_detail(
        self,
        workspace_id: str,
        graph_uris: list[str],
        instance_uri: str,
    ) -> DiscoveryInstanceDetailData:
        return await asyncio.to_thread(
            self._discover_instance_detail_sync, workspace_id, graph_uris, instance_uri
        )

    def _discover_instance_detail_sync(
        self,
        workspace_id: str,
        graph_uris: list[str],
        instance_uri: str,
    ) -> DiscoveryInstanceDetailData:
        store = self._get_triple_store()

        # The instance's triples may be spread across several named graphs, so every
        # sub-query below ranges over all selected graphs via this VALUES list.
        graph_values = " ".join(f"<{g}>" for g in graph_uris)

        # Label and class
        label = _get_ontology_label(store, instance_uri) or _uri_fragment(instance_uri)
        class_uri = ""
        class_label = ""
        class_query = f"""
        PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
        PREFIX owl: <http://www.w3.org/2002/07/owl#>
        SELECT ?cls WHERE {{
            VALUES ?g {{ {graph_values} }}
            GRAPH ?g {{
                <{instance_uri}> rdf:type ?cls .
                FILTER(isIRI(?cls))
                FILTER(?cls != owl:NamedIndividual)
            }}
        }}
        LIMIT 1
        """
        try:
            for row in store.query(class_query):
                if not isinstance(row, ResultRow):
                    continue
                cls = getattr(row, "cls", None)
                if cls:
                    class_uri = str(cls)
                    class_label = _get_ontology_label(store, class_uri) or _uri_fragment(class_uri)
                    break
        except Exception:
            pass

        # All literal (data) properties — one entry per distinct (predicate, value) triple
        data_properties: list[DiscoveryDataProperty] = []
        seen_data_triples: set[tuple[str, str]] = set()
        dp_query = f"""
        SELECT ?p ?o WHERE {{
            VALUES ?g {{ {graph_values} }}
            GRAPH ?g {{
                <{instance_uri}> ?p ?o .
                FILTER(isLiteral(?o))
            }}
        }}
        ORDER BY ?p ?o
        """
        try:
            for row in store.query(dp_query):
                if not isinstance(row, ResultRow):
                    continue
                p = getattr(row, "p", None)
                o = getattr(row, "o", None)
                if p is None or o is None:
                    continue
                pred_uri = str(p)
                value = str(o)
                triple_key = (pred_uri, value)
                if triple_key in seen_data_triples:
                    continue
                seen_data_triples.add(triple_key)
                pred_label = _get_ontology_label(store, pred_uri) or _uri_fragment(pred_uri)
                data_properties.append(
                    DiscoveryDataProperty(
                        predicate_uri=pred_uri,
                        predicate_label=pred_label,
                        value=value,
                    )
                )
        except Exception:
            pass

        # Outgoing relations (instance is domain/subject)
        inspector_relations: list[DiscoveryInspectorRelation] = []
        seen_relations: set[tuple[str, str, str]] = set()
        # A property's name is the schema graph's label, as a data property's is.
        predicate_names: dict[str, str] = {}

        def predicate_name(pred_uri: str, found: object) -> str:
            if found is not None:
                return str(found)
            if pred_uri not in predicate_names:
                try:
                    predicate_names[pred_uri] = _get_ontology_label(store, pred_uri)
                except Exception:
                    predicate_names[pred_uri] = _uri_fragment(pred_uri)
            return predicate_names[pred_uri]

        out_query = f"""
        PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
        PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
        SELECT ?p ?pLabel ?o ?oLabel WHERE {{
            VALUES ?g {{ {graph_values} }}
            GRAPH ?g {{
                <{instance_uri}> ?p ?o .
                FILTER(?p != rdf:type)
                FILTER(isIRI(?o))
            }}
            OPTIONAL {{ ?p rdfs:label ?pLabel . }}
            OPTIONAL {{ ?o rdfs:label ?oLabel . }}
        }}
        """
        try:
            for row in store.query(out_query):
                if not isinstance(row, ResultRow):
                    continue
                p = getattr(row, "p", None)
                o = getattr(row, "o", None)
                if p is None or o is None:
                    continue
                pred_uri = str(p)
                other_uri = str(o)
                rel_key = ("domain", pred_uri, other_uri)
                if rel_key in seen_relations:
                    continue
                seen_relations.add(rel_key)
                p_label_val = getattr(row, "pLabel", None)
                o_label_val = getattr(row, "oLabel", None)
                inspector_relations.append(
                    DiscoveryInspectorRelation(
                        role="domain",
                        predicate_uri=pred_uri,
                        predicate_label=predicate_name(pred_uri, p_label_val),
                        other_uri=other_uri,
                        other_label=str(o_label_val)
                        if o_label_val is not None
                        else _uri_fragment(other_uri),
                    )
                )
        except Exception:
            pass

        # Incoming relations (instance is range/object)
        in_query = f"""
        PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
        PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
        SELECT ?s ?sLabel ?p ?pLabel WHERE {{
            VALUES ?g {{ {graph_values} }}
            GRAPH ?g {{
                ?s ?p <{instance_uri}> .
                FILTER(?p != rdf:type)
                FILTER(isIRI(?s))
            }}
            OPTIONAL {{ ?p rdfs:label ?pLabel . }}
            OPTIONAL {{ ?s rdfs:label ?sLabel . }}
        }}
        """
        try:
            for row in store.query(in_query):
                if not isinstance(row, ResultRow):
                    continue
                s = getattr(row, "s", None)
                p = getattr(row, "p", None)
                if s is None or p is None:
                    continue
                pred_uri = str(p)
                other_uri = str(s)
                rel_key = ("range", pred_uri, other_uri)
                if rel_key in seen_relations:
                    continue
                seen_relations.add(rel_key)
                p_label_val = getattr(row, "pLabel", None)
                s_label_val = getattr(row, "sLabel", None)
                inspector_relations.append(
                    DiscoveryInspectorRelation(
                        role="range",
                        predicate_uri=pred_uri,
                        predicate_label=predicate_name(pred_uri, p_label_val),
                        other_uri=other_uri,
                        other_label=str(s_label_val)
                        if s_label_val is not None
                        else _uri_fragment(other_uri),
                    )
                )
        except Exception:
            pass

        return DiscoveryInstanceDetailData(
            uri=instance_uri,
            label=label,
            class_uri=class_uri,
            class_label=class_label,
            data_properties=data_properties,
            relations=inspector_relations,
        )

    @workspace_graph_operation()
    async def discover_relation_types(
        self,
        workspace_id: str,
        graph_uri: str,
        instance_uris: list[str],
        graph_level: bool = False,
    ) -> list[DiscoveryRelationTypeData]:
        return await asyncio.to_thread(
            self._discover_relation_types_sync,
            workspace_id,
            graph_uri,
            instance_uris,
            graph_level,
        )

    def _discover_relation_types_graph_level(
        self,
        store: TripleStoreService,
        graph_uri: str,
    ) -> list[DiscoveryRelationTypeData]:
        """Scan the whole graph for relation types — one query, no instance chunking."""
        counts: dict[str, int] = {}
        queries = [
            f"""
            PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
            PREFIX owl: <http://www.w3.org/2002/07/owl#>
            SELECT ?p (COUNT(*) AS ?total)
            WHERE {{
                VALUES ?g {{ <{graph_uri}> }}
                GRAPH ?g {{
                    ?s ?p ?o .
                    ?s a owl:NamedIndividual .
                    ?o a owl:NamedIndividual .
                    FILTER(?p != rdf:type)
                }}
            }}
            GROUP BY ?p
            """,
        ]
        for query in queries:
            try:
                for row in store.query(query):
                    if not isinstance(row, ResultRow):
                        continue
                    p_value = getattr(row, "p", None)
                    if p_value is None:
                        continue
                    total_value = getattr(row, "total", None)
                    try:
                        predicate_uri = str(p_value)
                        counts[predicate_uri] = counts.get(predicate_uri, 0) + (
                            int(total_value) if total_value is not None else 1
                        )
                    except (ValueError, TypeError):
                        continue
            except Exception:
                continue
        if not counts:
            try:
                for row in store.query(f"""
                PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
                PREFIX owl: <http://www.w3.org/2002/07/owl#>
                SELECT DISTINCT ?p
                WHERE {{
                    VALUES ?g {{ <{graph_uri}> }}
                    GRAPH ?g {{
                        ?s ?p ?o .
                        ?s a owl:NamedIndividual .
                        ?o a owl:NamedIndividual .
                        FILTER(?p != rdf:type)
                    }}
                }}
                """):
                    if not isinstance(row, ResultRow):
                        continue
                    p_value = getattr(row, "p", None)
                    if p_value is None:
                        continue
                    counts[str(p_value)] = counts.get(str(p_value), 0) + 1
            except Exception:
                pass
        results: list[DiscoveryRelationTypeData] = []
        for uri, count in counts.items():
            try:
                label = _get_ontology_label(store, uri)
            except Exception:
                label = ""
            if not label or label == uri:
                label = _uri_fragment(uri) or uri
            results.append(DiscoveryRelationTypeData(uri=uri, label=label, count=count))
        results.sort(key=lambda d: (-d.count, d.label.lower()))
        return results

    def _discover_relation_types_sync(
        self,
        workspace_id: str,
        graph_uri: str,
        instance_uris: list[str],
        graph_level: bool = False,
    ) -> list[DiscoveryRelationTypeData]:
        store = self._get_triple_store()

        # Graph-level: one COUNT query over the whole graph. Caller opts in
        # explicitly when scoping to a specific instance set is not required
        # (e.g. nothing selected in the UI).
        if graph_level:
            return self._discover_relation_types_graph_level(store, graph_uri)

        if not instance_uris:
            return []

        counts: dict[str, int] = {}

        for instance_chunk in _chunked_uris(instance_uris):
            values = " ".join(f"<{uri}>" for uri in instance_chunk)
            try:
                for row in store.query(f"""
                PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
                PREFIX owl: <http://www.w3.org/2002/07/owl#>
                SELECT ?p (COUNT(*) AS ?total)
                WHERE {{
                    {{
                        SELECT DISTINCT ?s ?p ?o WHERE {{
                            VALUES ?g {{ <{graph_uri}> }}
                            GRAPH ?g {{
                                {{
                                    VALUES ?s {{ {values} }}
                                    ?s ?p ?o .
                                    ?o a owl:NamedIndividual .
                                }}
                                UNION
                                {{
                                    VALUES ?o {{ {values} }}
                                    ?s ?p ?o .
                                    ?s a owl:NamedIndividual .
                                }}
                            }}
                            FILTER(?p != rdf:type)
                        }}
                    }}
                }}
                GROUP BY ?p
                """):
                    if not isinstance(row, ResultRow):
                        continue
                    p_value = getattr(row, "p", None)
                    if p_value is None:
                        continue
                    total_value = getattr(row, "total", None)
                    try:
                        predicate_uri = str(p_value)
                        counts[predicate_uri] = counts.get(predicate_uri, 0) + (
                            int(total_value) if total_value is not None else 0
                        )
                    except (ValueError, TypeError):
                        continue
            except Exception:
                continue

        if not counts:
            for instance_chunk in _chunked_uris(instance_uris):
                values = " ".join(f"<{uri}>" for uri in instance_chunk)
                try:
                    for row in store.query(f"""
                    PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
                    PREFIX owl: <http://www.w3.org/2002/07/owl#>
                    SELECT DISTINCT ?p WHERE {{
                        {{
                            SELECT DISTINCT ?s ?p ?o WHERE {{
                                VALUES ?g {{ <{graph_uri}> }}
                                GRAPH ?g {{
                                    {{
                                        VALUES ?s {{ {values} }}
                                        ?s ?p ?o .
                                        ?o a owl:NamedIndividual .
                                    }}
                                    UNION
                                    {{
                                        VALUES ?o {{ {values} }}
                                        ?s ?p ?o .
                                        ?s a owl:NamedIndividual .
                                    }}
                                }}
                                FILTER(?p != rdf:type)
                            }}
                        }}
                    }}
                    """):
                        if not isinstance(row, ResultRow):
                            continue
                        p_value = getattr(row, "p", None)
                        if p_value is None:
                            continue
                        counts[str(p_value)] = counts.get(str(p_value), 0) + 1
                except Exception:
                    continue

        results: list[DiscoveryRelationTypeData] = []
        for uri, count in counts.items():
            try:
                label = _get_ontology_label(store, uri)
            except Exception:
                label = ""
            if not label or label == uri:
                label = _uri_fragment(uri) or uri
            results.append(DiscoveryRelationTypeData(uri=uri, label=label, count=count))
        results.sort(key=lambda d: (-d.count, d.label.lower()))
        return results

    @workspace_graph_operation()
    async def discover_relations(
        self,
        workspace_id: str,
        graph_uri: str,
        instance_uris: list[str],
        relation_uris: list[str],
        limit: int | None = None,
    ) -> list[DiscoveryRelationRowData]:
        return await asyncio.to_thread(
            self._discover_relations_sync,
            workspace_id,
            graph_uri,
            instance_uris,
            relation_uris,
            limit,
        )

    def _discover_relations_sync(
        self,
        workspace_id: str,
        graph_uri: str,
        instance_uris: list[str],
        relation_uris: list[str],
        limit: int | None,
    ) -> list[DiscoveryRelationRowData]:
        if not instance_uris:
            return []
        store = self._get_triple_store()
        effective_limit = int(limit) if limit is not None else _DEFAULT_RELATIONS_LIMIT
        pred_clause = ""
        if relation_uris:
            pred_values = " ".join(f"<{uri}>" for uri in relation_uris)
            pred_clause = f"VALUES ?p {{ {pred_values} }}"

        def _build_rel_query(
            inst_constraint: str,
            iri_filter: str,
            other_ni_constraint: str,
            chunk_limit: int,
        ) -> str:
            return f"""
            PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
            PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
            PREFIX owl: <http://www.w3.org/2002/07/owl#>
            SELECT ?s ?p ?o ?sLabel ?oLabel ?sClass ?oClass
            WHERE {{
                VALUES ?g {{ <{graph_uri}> }}
                GRAPH ?g {{
                    {inst_constraint}
                    {other_ni_constraint}
                    {pred_clause}
                    ?s ?p ?o .
                    OPTIONAL {{ ?s rdfs:label ?sLabel . }}
                    OPTIONAL {{ ?o rdfs:label ?oLabel . }}
                    OPTIONAL {{
                        ?s rdf:type ?sClass .
                        FILTER(?sClass != owl:NamedIndividual && isIRI(?sClass))
                    }}
                    OPTIONAL {{
                        ?o rdf:type ?oClass .
                        FILTER(?oClass != owl:NamedIndividual && isIRI(?oClass))
                    }}
                }}
                FILTER(?p != rdf:type)
                FILTER({iri_filter})
            }}
            LIMIT {chunk_limit}
            """

        rows: list[DiscoveryRelationRowData] = []
        seen: set[tuple[str, str, str, str]] = set()

        def _build_row(result_row: ResultRow, role: str) -> DiscoveryRelationRowData | None:
            s_value = getattr(result_row, "s", None)
            p_value = getattr(result_row, "p", None)
            o_value = getattr(result_row, "o", None)
            if s_value is None or p_value is None or o_value is None:
                return None
            domain_uri = str(s_value)
            relation_uri = str(p_value)
            range_uri = str(o_value)
            key = (role, domain_uri, relation_uri, range_uri)
            if key in seen:
                return None
            seen.add(key)
            s_label_val = getattr(result_row, "sLabel", None)
            o_label_val = getattr(result_row, "oLabel", None)
            domain_label = str(s_label_val) if s_label_val else _uri_fragment(domain_uri)
            range_label = str(o_label_val) if o_label_val else _uri_fragment(range_uri)
            try:
                relation_label = _get_ontology_label(store, relation_uri)
            except Exception:
                relation_label = ""
            if not relation_label or relation_label == relation_uri:
                relation_label = _uri_fragment(relation_uri) or relation_uri
            s_class_val = getattr(result_row, "sClass", None)
            o_class_val = getattr(result_row, "oClass", None)
            domain_class_uri = str(s_class_val) if s_class_val else ""
            range_class_uri = str(o_class_val) if o_class_val else ""
            domain_class_label = ""
            if domain_class_uri:
                try:
                    domain_class_label = _get_ontology_label(store, domain_class_uri)
                except Exception:
                    domain_class_label = ""
            range_class_label = ""
            if range_class_uri:
                try:
                    range_class_label = _get_ontology_label(store, range_class_uri)
                except Exception:
                    range_class_label = ""
            return DiscoveryRelationRowData(
                relation_uri=relation_uri,
                relation_label=relation_label,
                domain_uri=domain_uri,
                domain_label=domain_label,
                domain_class_uri=domain_class_uri,
                domain_class_label=domain_class_label or _uri_fragment(domain_class_uri),
                range_uri=range_uri,
                range_label=range_label,
                range_class_uri=range_class_uri,
                range_class_label=range_class_label or _uri_fragment(range_class_uri),
                role=role,
            )

        for instance_chunk in _chunked_uris(instance_uris):
            if len(rows) >= effective_limit:
                break
            inst_values = " ".join(f"<{uri}>" for uri in instance_chunk)
            chunk_limit = max(1, effective_limit - len(rows))
            domain_query = _build_rel_query(
                f"VALUES ?s {{ {inst_values} }}",
                "isIRI(?o)",
                "?o a owl:NamedIndividual .",
                chunk_limit,
            )
            range_query = _build_rel_query(
                f"VALUES ?o {{ {inst_values} }}",
                "isIRI(?s)",
                "?s a owl:NamedIndividual .",
                chunk_limit,
            )
            for sparql, role in ((domain_query, "domain"), (range_query, "range")):
                if len(rows) >= effective_limit:
                    break
                try:
                    result_iter = store.query(sparql)
                except Exception:
                    result_iter = []
                for result_row in result_iter:
                    if len(rows) >= effective_limit:
                        break
                    if not isinstance(result_row, ResultRow):
                        continue
                    built = _build_row(result_row, role)
                    if built is not None:
                        rows.append(built)

        return rows


# ── Graph export ─────────────────────────────────────────────────────────────

EXPORT_CHUNK_BYTES = 64 * 1024


def _export_namespaces() -> dict[str, str]:
    namespaces = {
        "rdf": str(RDF),
        "rdfs": str(RDFS),
        "owl": str(OWL),
        "xsd": str(XSD),
        "bfo": "http://purl.obolibrary.org/obo/",
    }
    try:
        namespaces["abi"] = ABIModule.get_instance().configuration.nexus_config.ontology_base_uri
    except Exception:
        pass
    return namespaces


def _export_counts(store: Any, graph_uri: str) -> tuple[int, int]:
    graph = sparql_iri(graph_uri)

    def count(query: str) -> int:
        for row in store.query(query):
            return int(row[0])
        return 0

    return (
        count(f"SELECT (COUNT(*) AS ?n) WHERE {{ GRAPH {graph} {{ ?s ?p ?o }} }}"),
        count(
            f"SELECT (COUNT(DISTINCT ?s) AS ?n) WHERE {{ GRAPH {graph} "
            f"{{ ?s a <{OWL.NamedIndividual}> }} }}"
        ),
    )


def _produce_export(store: Any, graph_uri: str, format: str, emit: Callable[[bytes], bool]) -> None:
    """Emit the export in chunks of about ``EXPORT_CHUNK_BYTES``; stop as soon
    as ``emit`` reports the reader gone, which closes the store's export."""
    namespaces = _export_namespaces()
    if format == "xml":
        graph = Graph()
        for prefix, uri in namespaces.items():
            graph.bind(prefix, Namespace(uri))
        with store.export(URIRef(graph_uri)) as triples:
            for triple in triples:
                graph.add(triple)
        emit(graph.serialize(format="xml").encode("utf-8"))
        return
    buffer = bytearray()
    if format == "turtle":
        # N-Triples lines are valid Turtle; the prefixes serve editors.
        for prefix, uri in namespaces.items():
            buffer += f"@prefix {prefix}: <{uri}> .\n".encode()
        buffer += b"\n"
    with store.export(URIRef(graph_uri)) as triples:
        for triple in triples:
            buffer += nt_line(triple).encode("utf-8")
            if len(buffer) >= EXPORT_CHUNK_BYTES:
                if not emit(bytes(buffer)):
                    return
                buffer.clear()
    if buffer:
        emit(bytes(buffer))


def _workspace_container(workspace_id: str) -> str:
    """The container a graph created for ``workspace_id`` is placed in, as IAM
    registered it (a workspace it does not know, or no IAM at all, names one IAM
    refuses)."""
    from naas_abi.apps.nexus.apps.api.app.services.iam import runtime
    from naas_abi.apps.nexus.apps.api.app.services.iam.names import (
        SERVICE,
        WORKSPACE,
        workspace_container,
    )

    try:
        found = runtime.iam().container(SERVICE, WORKSPACE, workspace_id)
    except runtime.IAMUnavailableError:
        found = None
    return found if found is not None else workspace_container(None, workspace_id)

from __future__ import annotations

import asyncio
import re
import shutil
import traceback
import unicodedata
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import replace
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from naas_abi.apps.nexus.apps.api.app.core.workspace_catalog_seed import (
    filter_ontology_catalog,
    ontology_matches_seed,
    with_platform_ontology,
)
from naas_abi.apps.nexus.apps.api.app.services.coordination.runtime import INVALIDATION
from naas_abi.apps.nexus.apps.api.app.services.graph.graph__schema import GraphQuerySpecError
from naas_abi.apps.nexus.apps.api.app.services.graph.query.sparql_safe import sparql_iri
from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.port import (
    ONTOLOGY,
    GraphStats,
    IGraphReadModelReader,
    OntologyRecord,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.history import OntologyHistory
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology__schema import (
    ONTOLOGY_IMPORT_EXTENSIONS,
    CreatedOntologyData,
    ImportedOntologyData,
    OntologyExportData,
    OntologyFileItemData,
    OntologyImportError,
    OntologyItemData,
    OntologyNameInvalidError,
    OntologyNameTakenError,
    OntologyOverviewAggregateStatsData,
    OntologyOverviewGraphData,
    OntologyOverviewGraphEdgeData,
    OntologyOverviewGraphNodeData,
    OntologyOverviewStatsData,
    OntologyParseError,
    OntologyPathNotFoundError,
    OntologyQueryError,
    OntologyReadOnlyError,
    OntologyServiceUnavailableError,
    OntologyTermNotFoundError,
    OntologyTooLargeError,
    OntologyTypeCountsData,
    TermReferenceData,
    ontology_entry_name,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology_edit import (
    DEFINITION,
    LABEL,
    ONTOLOGY_DESCRIPTION,
    ONTOLOGY_LABEL,
    PROPERTY_KINDS,
    axioms_of,
    date_literal,
    set_links,
    set_text,
    shown_text,
    term_kind,
    term_label,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology_imports import (
    clear_catalog_import_caches,
    load_catalog_import_graph,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology_source import (
    RemoteOntologyReader,
    content_version,
    install_created_store,
    install_reader,
    is_created_id,
    is_remote_id,
    is_store_id,
    load_created_graph,
    load_remote_graph,
    parse_remote_graph,
    parse_remote_id,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology_versions import (
    OntologyVersionData,
    VersionComparison,
    difference,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.port import (
    OntologyGraphs,
    OntologyRegistry,
    OntologyVersions,
)
from naas_abi.apps.nexus.ontology_iri import (
    InvalidOntologyNameError,
    graph_namespace,
    join_iri,
    ontology_iri,
    ontology_name,
)
from naas_abi_core import logger
from naas_abi_core.services.cache.CacheFactory import CacheFactory
from naas_abi_core.services.cache.CachePort import DataType
from naas_abi_core.services.triple_store.TripleStoreService import TripleStoreService
from naas_abi_core.utils import rdf_upload
from rdflib import BNode, Graph, Literal
from rdflib.namespace import DC, DCTERMS, OWL, RDF, RDFS, SKOS
from rdflib.query import ResultRow
from rdflib.term import URIRef

_cache = CacheFactory.CacheFS_find_storage(subpath="nexus/ontology")
# Resolved BFO buckets, by class IRI. Kept across restarts and cache clears: a
# class's bucket does not change once known (abi:Person is WHO). Only specific
# buckets are stored; unresolved and entity-only results are retried each time.
# Cleared one IRI at a time by OntologyService.refresh_bfo_bucket.
_bfo_bucket_cache = CacheFactory.CacheFS_find_storage(subpath="nexus/ontology_bfo_buckets")

# The ontology files one request listed, by catalog refs (``remember_listings``):
# each parses every file it lists, and a request lists the same ones several times.
_listings: ContextVar[dict[tuple[str, ...] | None, list[Any]] | None] = ContextVar(
    "ontology_listings", default=None
)


def remember_listings() -> None:
    """Keep, for the rest of this request (its context), what ``list_ontology_files``
    lists, by its catalog refs: the ontology routes list the workspace's files to
    narrow them, then read them again through the service."""
    _listings.set({})


def remember_listing(catalog_refs: list[str] | None, files: list[Any]) -> None:
    """Record ``files`` as the listing of ``catalog_refs`` for this request."""
    memo = _listings.get()
    if memo is not None:
        memo[None if catalog_refs is None else tuple(catalog_refs)] = list(files)


# In-memory cache for graphs loaded with owl:imports resolved (avoids re-fetching remote ontologies)
_graph_with_imports_cache: dict[str, Graph] = {}


def clear_graph_caches() -> None:
    """Clear every in-memory and filesystem ontology cache.

    Trusted internal reset. HTTP refresh only clears permission-keyed snapshots.
    """
    _clear_memory_caches()
    # Clear the filesystem metadata cache (SPARQL label/definition look-ups).
    for _, adapter in _cache._adapters:
        cache_dir = getattr(adapter, "cache_dir", None)
        if cache_dir and Path(cache_dir).exists():
            shutil.rmtree(cache_dir, ignore_errors=True)
            Path(cache_dir).mkdir(parents=True, exist_ok=True)


def _clear_memory_caches() -> None:
    """This process's ontology caches (the filesystem one is shared by every process)."""
    global _dynamic_uri_map_populated
    clear_catalog_import_caches()
    _graph_with_imports_cache.clear()
    _dynamic_uri_to_path.clear()
    _suffix_to_dynamic_path.clear()
    _dynamic_uri_map_populated = False


# A refresh made in another API process (#1795): ``IMPORTS`` drops the catalog import
# caches, anything else every in-memory one; the remote reader in both cases.
CHANNEL = "ontology.caches"
IMPORTS = "imports"


def _drop_heard(key: str | None) -> None:
    from naas_abi.apps.nexus.apps.api.app.services.ontology import ontology_source

    reader = ontology_source._reader
    if reader is not None:
        reader.clear()
    if key == IMPORTS:
        clear_catalog_import_caches()
    else:
        _clear_memory_caches()


INVALIDATION.on(CHANNEL, _drop_heard)


# ── Pure utility functions ────────────────────────────────────────────────────


def _load_ontology_graph(ontology_path: str) -> Graph:
    """What an ontology path holds: a file's triples, a remote text's, a created
    ontology's named graph, or, for the platform ontology, all of ABI (#2234: the bundle
    of every platform file it imports, shared and read only: copy it to change it)."""
    if is_remote_id(ontology_path):
        # A remote id is a key of the schema graph, never a file to open.
        return load_remote_graph(ontology_path)
    if is_created_id(ontology_path):
        # A created ontology is a named graph at its IRI, never fetched from the web.
        return load_created_graph(ontology_path)
    if _is_platform_ontology_file(ontology_path):
        return _platform_ontology_graph()
    extension = Path(ontology_path).suffix.lower()
    parse_format = {
        ".ttl": "turtle",
        ".owl": "xml",
        ".rdf": "xml",
        ".nt": "nt",
    }.get(extension)

    graph = Graph()
    try:
        graph.parse(ontology_path, format=parse_format)
    except Exception:
        graph.parse(ontology_path)
    return graph


# Known remote import URIs → relative paths under the ontologies/imports/ directory
_IMPORT_URI_TO_LOCAL: dict[str, str] = {
    "http://purl.obolibrary.org/obo/bfo.owl": "top-level/bfo-core.ttl",
    "http://purl.obolibrary.org/obo/bfo/2020/bfo-core.ttl": "top-level/bfo-core.ttl",
    "https://www.commoncoreontologies.org/AgentOntology": "mid-level/AgentOntology.ttl",
    "https://www.commoncoreontologies.org/InformationEntityOntology": "mid-level/InformationEntityOntology.ttl",
    "https://www.commoncoreontologies.org/EventOntology": "mid-level/EventOntology.ttl",
    "https://www.commoncoreontologies.org/ExtendedRelationOntology": "mid-level/ExtendedRelationOntology.ttl",
    "https://www.commoncoreontologies.org/ArtifactOntology": "mid-level/ArtifactOntology.ttl",
    "https://www.commoncoreontologies.org/GeospatialOntology": "mid-level/GeospatialOntology.ttl",
    "https://www.commoncoreontologies.org/QualityOntology": "mid-level/QualityOntology.ttl",
    "https://www.commoncoreontologies.org/TimeOntology": "mid-level/TimeOntology.ttl",
    "https://www.commoncoreontologies.org/FacilityOntology": "mid-level/FacilityOntology.ttl",
    "https://www.commoncoreontologies.org/UnitsOfMeasureOntology": "mid-level/UnitsOfMeasureOntology.ttl",
}

# Public raw tree for bundled imports when the local `imports/` checkout is missing (e.g. minimal deploy).
_IMPORTS_GITHUB_RAW_BASE = (
    "https://raw.githubusercontent.com/jupyter-naas/abi/refs/heads/main/"
    "libs/naas-abi/naas_abi/ontologies/imports/"
)

# Canonical ABI imports directory — used as a fallback when a workspace-local ontology
# (e.g. axi_ai, osint) doesn't have its own imports/ subdirectory.
# service.py lives at: naas_abi/apps/nexus/apps/api/app/services/ontology/service.py
# parents[7] = naas_abi/ package root.
_ABI_IMPORTS_DIR = Path(__file__).parents[7] / "ontologies" / "imports"


@lru_cache(maxsize=1)
def _platform_imports() -> tuple[tuple[str, str], ...]:
    """The platform ontology and what it imports, transitively, by IRI: its file (#2234).
    Every workspace reads the platform ontology, so these resolve in every one, listed or
    not; no other file of the platform does."""
    from naas_abi import PLATFORM_ONTOLOGY_FILE, platform_ontology_files
    from naas_abi_core.utils.onto2py.consolidate import parse_ttl

    parsed = {path: parse_ttl(Path(path)) for path in platform_ontology_files()}
    by_iri = {p.ontology_iri: path for path, p in parsed.items() if p.ontology_iri}
    found: dict[str, str] = {}
    pending = [str(PLATFORM_ONTOLOGY_FILE)]
    while pending:
        path = pending.pop()
        iri = parsed[path].ontology_iri if path in parsed else None
        if iri is None or iri in found:
            continue
        found[iri] = path
        pending.extend(by_iri[i] for i in parsed[path].imports if i in by_iri)
    return tuple(sorted(found.items()))


def _same_file(path: str, target: Path) -> bool:
    return Path(path).resolve() == target


def _is_platform_ontology_file(path: str) -> bool:
    """The platform ontology as the package ships it (``PLATFORM_ONTOLOGY_FILE``): a copy
    elsewhere is a file like any other, read without its bundle."""
    from naas_abi import PLATFORM_ONTOLOGY_FILE

    return _same_file(path, PLATFORM_ONTOLOGY_FILE)


def _platform_ontology_files() -> list[str]:
    """The files the platform ontology is read from: itself and what it imports."""
    return [path for _, path in _platform_imports()]


def _platform_ontology_graph() -> Graph:
    """All of ABI: the platform ontology and every platform file it imports (no BFO or
    CCO, not ABI's), as one ontology, its own header the only one. Built once for every
    workspace (again when one of its files changes), shared and read only."""
    from naas_abi import PLATFORM_ONTOLOGY_FILE

    root = str(PLATFORM_ONTOLOGY_FILE)
    return _bundle(load_catalog_import_graph(root, [root], {}, extra=_platform_imports()))


_PLATFORM_ONTOLOGY = URIRef("http://ontology.naas.ai/abi/PlatformOntology")


@lru_cache(maxsize=1)
def _bundle(closure: Graph) -> Graph:
    """``closure`` with the headers of the ontologies it imports left out: one card, one
    ontology (the IAM ontology and the others are its parts, never listed on their own)."""
    bundle = Graph() + closure
    for header in set(bundle.subjects(RDF.type, OWL.Ontology)) - {_PLATFORM_ONTOLOGY}:
        bundle.remove((header, None, None))
    return bundle


def _import_graph(root: str, paths: list[str]) -> Graph:
    """``root`` and its imports within ``paths``, the bundled BFO/CCO and the platform
    ontology's files (``load_catalog_import_graph``)."""
    return load_catalog_import_graph(
        root,
        paths,
        _IMPORT_URI_TO_LOCAL,
        bundled_dir=str(_ABI_IMPORTS_DIR),
        extra=_platform_imports(),
    )


# Runtime map: owl:Ontology IRI → absolute local file path.
# Populated from registered module ontologies so that workspace-specific
# imports (e.g. http://ontology.naas.ai/abi/Ontology) resolve locally
# instead of triggering a network fetch.
_dynamic_uri_to_path: dict[str, str] = {}
_dynamic_uri_map_populated: bool = False

# Suffix map: "{abi:pythonPackage}/{abi:ontologyResource}" → absolute local file path.
# Handles relative file:// import URIs like <axi_ai/ontologies/modules/UAS_Act_Ontology.ttl>
# which rdflib resolves to file:///some/env-specific/path/axi_ai/ontologies/modules/...
# The resolved path won't exist on a different machine, so we match by suffix instead.
_suffix_to_dynamic_path: dict[str, str] = {}

_ABI_PYTHON_PACKAGE = URIRef("http://ontology.naas.ai/abi/pythonPackage")
_ABI_ONTOLOGY_RESOURCE = URIRef("http://ontology.naas.ai/abi/ontologyResource")

# Paths currently being resolved (cycle guard for recursive cached loads).
_currently_resolving: set[str] = set()


def _parse_format_for_suffix(suffix: str) -> str | None:
    return {
        ".ttl": "turtle",
        ".owl": "xml",
        ".rdf": "xml",
        ".nt": "nt",
    }.get(suffix.lower())


def _populate_dynamic_uri_map(ontology_paths: list[str]) -> None:
    """Map each registered ontology's IRI to its local file path.

    Called once from get_overview_graph so that _resolve_imports_into can
    resolve workspace-specific import URIs (e.g. http://ontology.naas.ai/abi/Ontology)
    to local files instead of attempting a failing network fetch.
    On first discovery of new URIs the import-resolved graph cache is cleared
    so the next load picks up the new mappings.
    """
    global _dynamic_uri_map_populated
    known_paths = set(_dynamic_uri_to_path.values())
    changed = False
    for path in ontology_paths:
        if path in known_paths:
            continue
        try:
            g = Graph()
            g.parse(path, format=_parse_format_for_suffix(Path(path).suffix) or "turtle")
            for subject in g.subjects(RDF.type, OWL.Ontology):
                uri = str(subject)
                if uri and uri not in _dynamic_uri_to_path and uri not in _IMPORT_URI_TO_LOCAL:
                    _dynamic_uri_to_path[uri] = path
                    changed = True
                # Build suffix map so relative file:// imports like
                # <axi_ai/ontologies/modules/UAS_Act_Ontology.ttl> can be resolved
                # even when rdflib expanded them against an environment-specific base path.
                pkg = g.value(subject, _ABI_PYTHON_PACKAGE)
                res = g.value(subject, _ABI_ONTOLOGY_RESOURCE)
                if pkg and res:
                    suffix = f"{pkg}/{res}"
                    if suffix not in _suffix_to_dynamic_path:
                        _suffix_to_dynamic_path[suffix] = path
                        changed = True
        except Exception as exc:
            logger.debug(f"Could not extract ontology IRI from {path}: {exc}")
    if changed:
        _graph_with_imports_cache.clear()
    _dynamic_uri_map_populated = True


def _load_ontology_graph_with_imports_cached(path: str) -> Graph:
    """Load ontology + all owl:imports using local files first; result is in-memory cached."""
    if is_created_id(path):
        # A created ontology changes as classes are added: read again, never cached.
        return _load_ontology_graph(path)
    if path in _graph_with_imports_cache:
        return _graph_with_imports_cache[path]

    # Cycle guard: if this path is already being resolved up the call stack, return empty.
    if path in _currently_resolving:
        return Graph()
    _currently_resolving.add(path)

    try:
        # Derive imports/ directory from the ontology path (e.g. …/ontologies/modules/ → …/ontologies/imports/)
        imports_dir = Path(path).parent.parent / "imports"
        seen: set[str] = set()

        def _resolve_imports_into(target: Graph, source: Graph) -> None:
            for import_uri in list(source.objects(None, OWL.imports)):
                uri_str = str(import_uri)
                if uri_str in seen:
                    continue
                seen.add(uri_str)
                relative = _IMPORT_URI_TO_LOCAL.get(uri_str)
                local_path = imports_dir / relative if relative else None
                # Fallback: canonical ABI imports dir (for workspace ontologies that don't
                # ship their own imports/ directory, e.g. axi_ai, osint, marketplace apps).
                abi_local_path = _ABI_IMPORTS_DIR / relative if relative else None
                dynamic_path = _dynamic_uri_to_path.get(uri_str)
                nested = Graph()
                if local_path and local_path.exists():
                    nested = _load_ontology_graph(str(local_path))
                    target += nested
                    _resolve_imports_into(target, nested)
                elif abi_local_path and abi_local_path.exists():
                    nested = _load_ontology_graph(str(abi_local_path))
                    target += nested
                    _resolve_imports_into(target, nested)
                elif dynamic_path and Path(dynamic_path).exists():
                    # Resolve via the registered module path, using that file's own
                    # imports/ dir so its nested imports (e.g. BFO) also resolve correctly.
                    nested = _load_ontology_graph_with_imports_cached(dynamic_path)
                    target += nested
                elif relative:
                    github_url = f"{_IMPORTS_GITHUB_RAW_BASE}{relative}"
                    parse_format = _parse_format_for_suffix(Path(relative).suffix)
                    try:
                        nested.parse(github_url, format=parse_format)
                        target += nested
                        _resolve_imports_into(target, nested)
                    except Exception as e:
                        logger.error(f"Error loading import {uri_str} from {github_url}: {e}")
                        try:
                            nested = Graph()
                            nested.parse(uri_str)
                            target += nested
                        except Exception as e2:
                            logger.error(f"Error loading import {uri_str}: {e2}")
                elif uri_str.startswith("file://"):
                    # Relative import resolved by rdflib against an environment-specific
                    # base (e.g. Docker /app/src/... vs local /home/.../src/).
                    # Match by the suffix "{pythonPackage}/{ontologyResource}" which is
                    # env-independent and captured in _suffix_to_dynamic_path.
                    uri_file_path = uri_str[len("file://") :]
                    matched_path = next(
                        (
                            dp
                            for sfx, dp in _suffix_to_dynamic_path.items()
                            if uri_file_path.endswith(sfx)
                        ),
                        None,
                    )
                    if matched_path:
                        nested = _load_ontology_graph_with_imports_cached(matched_path)
                        target += nested
                    else:
                        logger.warning(
                            f"Cannot resolve file:// import {uri_str}: no matching module found"
                        )
                else:
                    try:
                        nested.parse(uri_str)
                        target += nested
                    except Exception as e:
                        logger.error(f"Error loading import {uri_str}: {e}")

        # Copy into a fresh graph so the lru_cache'd module-only graph is never mutated.
        # Without this, `graph = _load_ontology_graph(path)` would return an already-
        # polluted object (module + all imports) after the first import resolution, causing
        # the class query to find imported classes (e.g. BFO) as duplicates in the network.
        module_graph = _load_ontology_graph(path)
        g = Graph()
        g += module_graph
        _resolve_imports_into(g, g)
        _graph_with_imports_cache[path] = g
    finally:
        _currently_resolving.discard(path)

    return _graph_with_imports_cache[path]


_BFO_BUCKET_ROOTS = " ".join(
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

# ABI ontology defines owl:equivalentClass aliases for the 7 BFO bucket roots.
# Their rdfs:subClassOf chains do NOT pass through the bucket root IRI (e.g.,
# abi:TemporalRegion rdfs:subClassOf bfo:BFO_0000003, not BFO_0000008), so the
# SPARQL ancestor query misses them without this explicit mapping.
_ABI_NS = "http://ontology.naas.ai/abi/"
_BFO_NS = "http://purl.obolibrary.org/obo/"
_ABI_TO_BFO_BUCKET_ROOT: dict[str, str] = {
    f"{_ABI_NS}{abi_name}": f"{_BFO_NS}{bfo_id}"
    for abi_name, bfo_id in (
        ("MaterialEntity", "BFO_0000040"),  # WHO
        ("Site", "BFO_0000029"),  # WHERE
        ("GenericallyDependentContinuant", "BFO_0000031"),  # HOW WE KNOW
        ("Quality", "BFO_0000019"),  # HOW IT IS
        ("Role", "BFO_0000017"),  # BFO Role ⊆ Realizable (WHY)
        ("Disposition", "BFO_0000017"),  # BFO Disposition ⊆ Realizable (WHY)
        ("Process", "BFO_0000015"),  # WHAT
        ("TemporalRegion", "BFO_0000008"),  # WHEN
        ("TemporalInstant", "BFO_0000008"),  # zero-dim temporal region ⊆ temporal region
    )
}
# Continuant fiat boundaries (points, lines, surfaces) are no site in BFO, yet
# they answer WHERE: abi:GeospatialPosition is a fiat point. The 7 buckets file
# them under Site, as the BFO validator exempts them from the bucket rule.
_FIAT_BOUNDARY_TO_SITE: dict[str, str] = {
    f"{_BFO_NS}{bfo_id}": f"{_BFO_NS}BFO_0000029"
    for bfo_id in ("BFO_0000140", "BFO_0000142", "BFO_0000146", "BFO_0000147")
}
_ABI_TO_BFO_BUCKET_ROOT.update(_FIAT_BOUNDARY_TO_SITE)
_ABI_BUCKET_VALUES = " ".join(f"<{iri}>" for iri in _ABI_TO_BFO_BUCKET_ROOT)


_BFO_ENTITY_IRIS = {
    "BFO_0000001",
    "http://purl.obolibrary.org/obo/BFO_0000001",
}


def _is_bfo_entity_iri(iri: str | None) -> bool:
    """True when iri is BFO:entity (BFO_0000001)."""
    if not iri:
        return False
    if iri in _BFO_ENTITY_IRIS:
        return True
    return iri.rstrip("/") in _BFO_ENTITY_IRIS


def _find_bfo_ancestor(graph: Graph, class_iri: str) -> str | None:
    """Walk rdfs:subClassOf+ to find the nearest BFO bucket-root ancestor, or None."""
    # Direct BFO bucket root (e.g. BFO_0000031 itself).
    if f"<{class_iri}>" in _BFO_BUCKET_ROOTS:
        return class_iri
    # ABI equivalent of a BFO bucket root (e.g. abi:TemporalRegion = BFO_0000008).
    # These classes have rdfs:subClassOf pointing ABOVE the bucket root, so the
    # transitive query below would miss them.
    if class_iri in _ABI_TO_BFO_BUCKET_ROOT:
        return _ABI_TO_BFO_BUCKET_ROOT[class_iri]

    # Walk rdfs:subClassOf+; check both BFO bucket roots and ABI equivalents so
    # that subclasses of ABI wrappers (e.g. MyClass ⊆ abi:TemporalRegion) are found
    # even when BFO itself is not in the graph.
    query = f"""
        PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
        SELECT ?ancestor WHERE {{
            VALUES ?ancestor {{ {_BFO_BUCKET_ROOTS} {_ABI_BUCKET_VALUES} }}
            <{class_iri}> rdfs:subClassOf+ ?ancestor .
        }}
        LIMIT 1
    """
    for row in graph.query(query):
        assert isinstance(row, ResultRow)
        val = getattr(row, "ancestor", None)
        if val:
            ancestor_iri = str(val)
            # If we landed on an ABI equivalent, return its canonical BFO bucket IRI.
            return _ABI_TO_BFO_BUCKET_ROOT.get(ancestor_iri, ancestor_iri)
    return None
    return None


_BFO_BUCKET_ROOT_IRIS = frozenset(re.findall(r"<([^>]+)>", _BFO_BUCKET_ROOTS))


def _bfo_bucket(graph: Graph, class_iri: str) -> str | None:
    """Nearest BFO bucket root of ``class_iri``, walking subClassOf and equivalentClass.

    Breadth-first, so the closest root wins. Equivalences matter: abi:Person is
    only equivalent to CCO Person, whose chain reaches the root. Returns
    bfo:entity when that is the only root reached.
    """
    queue = [URIRef(class_iri)]
    seen: set[URIRef] = set()
    entity: str | None = None
    while queue:
        current = queue.pop(0)
        if current in seen:
            continue
        seen.add(current)
        iri = str(current)
        if iri in _BFO_BUCKET_ROOT_IRIS:
            return iri
        if iri in _ABI_TO_BFO_BUCKET_ROOT:
            return _ABI_TO_BFO_BUCKET_ROOT[iri]
        # bfo:entity is a last resort: a more specific bucket on another
        # branch still wins, but a class that only reaches entity is classified.
        if _is_bfo_entity_iri(iri) or iri == f"{_ABI_NS}Entity":
            entity = f"{_BFO_NS}BFO_0000001"
        for predicate in (RDFS.subClassOf, OWL.equivalentClass):
            queue.extend(o for o in graph.objects(current, predicate) if isinstance(o, URIRef))
    return entity


_BFO_ENTITY_ROOT = f"{_BFO_NS}BFO_0000001"

# Markers onto2py's consolidation writes around the process slices it merges.
_CONSOLIDATED_START = "# >>> onto2py:consolidated-processes >>>"
_CONSOLIDATED_END = "# <<< onto2py:consolidated-processes <<<"


def _class_ancestors(graph: Graph, class_iri: str) -> list[str]:
    """Every class above ``class_iri`` through subClassOf and equivalentClass, nearest first.

    Equivalents count as ancestors, so abi:Person reaches BFO material entity
    through CCO Person, and abi:MaterialEntity (equivalent to it) can be shown
    as its parent even though no subClassOf links the two ABI classes.
    """
    start = URIRef(class_iri)
    queue = [start]
    seen: set[URIRef] = set()
    ancestors: list[str] = []
    while queue:
        current = queue.pop(0)
        if current in seen:
            continue
        seen.add(current)
        if current != start:
            ancestors.append(str(current))
        for predicate in (RDFS.subClassOf, OWL.equivalentClass):
            queue.extend(o for o in graph.objects(current, predicate) if isinstance(o, URIRef))
    return ancestors


def _bfo_bucket_cache_key(class_iri: str) -> str:
    return f"bfo_bucket:{class_iri}"


def _local_name(iri: str) -> str:
    return iri.rsplit("#", 1)[-1].rsplit("/", 1)[-1]


def _term_name(name: str, *, upper: bool) -> str:
    """A new term's local name: ``PascalCase`` for a class, ``camelCase`` for a
    property. Raises ``OntologyNameInvalidError`` when it does not start with a letter."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    words = [w for w in re.split(r"[^A-Za-z0-9]+", ascii_name) if w]
    pascal = "".join(w[0].upper() + w[1:] for w in words)
    if not pascal or not pascal[0].isalpha():
        raise OntologyNameInvalidError(f"{name!r} gives no name: it must start with a letter")
    return pascal if upper else pascal[0].lower() + pascal[1:]


def _checked_iri(value: str) -> str:
    """``value`` when it is an IRI a triple may name (a parent, a domain, a range)."""
    try:
        return sparql_iri(value)[1:-1]
    except GraphQuerySpecError as exc:
        raise OntologyQueryError(f"{value!r} is not an IRI") from exc


class _ImportResolver:
    """Labels and BFO buckets for any IRI the workspace can reach through imports.

    One import graph per catalog file, built lazily and bounded by the same
    catalog plus the bundled BFO/CCO, so a term declared only in an import
    (cco:ont00000468, Office Building) still gets its label and its bucket.
    """

    def __init__(self, paths: list[str]) -> None:
        self._paths = paths
        self._graphs: dict[str, Graph] = {}

    def graph(self, path: str) -> Graph:
        if path not in self._graphs:
            self._graphs[path] = _import_graph(path, self._paths)
        return self._graphs[path]

    def _ordered(self, preferred: list[str]) -> list[Graph]:
        order = [p for p in preferred if p in self._paths]
        order += [p for p in self._paths if p not in order]
        return [self.graph(p) for p in order]

    def label(self, iri: str, preferred: list[str]) -> str | None:
        subject = URIRef(iri)
        for graph in self._ordered(preferred):
            labels = [o for o in graph.objects(subject, RDFS.label) if isinstance(o, Literal)]
            if labels:
                labels.sort(key=lambda v: (v.language not in ("en", None), str(v)))
                return str(labels[0])
        return None

    def bucket(self, iri: str, preferred: list[str]) -> str | None:
        return self.classify(iri, preferred)[0]

    def classify(self, iri: str, preferred: list[str]) -> tuple[str | None, list[str]]:
        """(nearest BFO bucket, ancestors) of ``iri``; specific buckets are cached."""
        key = _bfo_bucket_cache_key(iri)
        try:
            cached = _bfo_bucket_cache.get(key)
            # Entries written before ancestors were stored are resolved again.
            if "ancestors" in cached:
                return str(cached["bucket"]), [str(a) for a in cached["ancestors"]]
        except Exception:
            pass
        entity: tuple[str | None, list[str]] = (None, [])
        for graph in self._ordered(preferred):
            found = _bfo_bucket(graph, iri)
            if found and found != _BFO_ENTITY_ROOT:
                ancestors = _class_ancestors(graph, iri)
                _bfo_bucket_cache.set_json(key, {"bucket": found, "ancestors": ancestors})
                return found, ancestors
            if found and not entity[0]:
                entity = (found, _class_ancestors(graph, iri))
        return entity


def _dictionary_links(item: dict[str, Any]) -> list[tuple[dict[str, Any], bool]]:
    """Every link a dictionary item holds, flagged True when it points at a class."""
    kind = item["type"]
    links: list[tuple[dict[str, Any], bool]] = []
    links += [(link, kind in ("entity", "individual")) for link in item.get("parents") or []]
    links += [(link, True) for link in item.get("equivalents") or []]
    links += [(link, True) for link in item.get("systemViewParents") or []]
    links += [(link, True) for link in item.get("domain") or []]
    links += [(link, kind == "relationship") for link in item.get("range") or []]
    links += [(link, False) for link in item.get("inverse") or []]
    for relation in item.get("relations") or []:
        links.append((relation["property"], False))
        links.append((relation["target"], True))
    return links


def _compute_ontology_stats_for_graph(graph: Graph) -> tuple[int, int, int, int, int]:
    """Return (classes, object_properties, data_properties, named_individuals, imports)."""

    def _count_iri_subjects(rdf_type: URIRef) -> int:
        return len({s for s in graph.subjects(RDF.type, rdf_type) if isinstance(s, URIRef)})

    return (
        _count_iri_subjects(OWL.Class),
        _count_iri_subjects(OWL.ObjectProperty),
        _count_iri_subjects(OWL.DatatypeProperty),
        _count_iri_subjects(OWL.NamedIndividual),
        len(set(graph.objects(None, OWL.imports))),
    )


ONTOLOGY_IMPORT_PARSE_SECONDS = 60.0
# What an ontology import accepts (#2199): the file's extension names its format.
ONTOLOGY_IMPORT_MAX_BYTES = 10_000_000  # 10 MB, as the page says it
_FORMAT_NAMES = {
    "turtle": "Turtle",
    "xml": "RDF/XML",
    "nt": "N-Triples",
    "n3": "N3",
    "json-ld": "JSON-LD",
}


def _ontology_title(graph: Graph) -> str | None:
    """The ontology's title: its ``owl:Ontology`` subject's first, else any one.

    Titles are compared in a fixed order, so the name does not depend on the
    order rdflib returns triples in.
    """

    def titles(subject: URIRef | None) -> list[str]:
        return sorted(
            str(title)
            for predicate in (DC.title, DCTERMS.title)
            for title in graph.objects(subject, predicate)
            if isinstance(title, Literal) and str(title)
        )

    for ontology in sorted(graph.subjects(RDF.type, OWL.Ontology), key=str):
        found = titles(ontology)
        if found:
            return found[0]
    found = titles(None)
    return found[0] if found else None


def _parse_import(data: bytes, filename: str) -> Graph:
    """An ontology file, parsed with rdflib in a child process with a time limit.

    The format comes from the file name, as for graph uploads; an ``.owl`` file, which
    is often written in Turtle, is read as Turtle when it does not parse as RDF/XML.
    Raises ``OntologyParseError`` with what went wrong."""
    formats = [rdf_upload.format_for_filename(filename)]
    if filename.lower().endswith(".owl"):
        formats.append("turtle")
    for fmt in dict.fromkeys(formats):
        try:
            return rdf_upload.parse_upload(data, fmt, timeout=ONTOLOGY_IMPORT_PARSE_SECONDS)
        except rdf_upload.RdfUploadError as exc:
            if str(exc) == rdf_upload.NOT_PARSED and fmt != formats[-1]:
                continue
            said = " or ".join(_FORMAT_NAMES.get(f, f) for f in dict.fromkeys(formats))
            raise OntologyParseError(f"{filename} could not be read as {said}: {exc}.") from exc
    raise OntologyParseError(f"{filename} could not be read.")


def _fresh_blank_nodes(graph: Graph) -> Graph:
    """``graph`` with each blank node given a label of its own (a file's ``_:b0`` is
    not another file's)."""
    labels: dict[BNode, BNode] = {}

    def fresh(node: Any) -> Any:
        if isinstance(node, BNode):
            return labels.setdefault(node, BNode(uuid.uuid4().hex))
        return node

    out = Graph()
    for s, p, o in graph:
        out.add((fresh(s), p, fresh(o)))
    return out


def _declared_ontology(graph: Graph, namespace: str) -> URIRef:
    """The IRI of the one ``owl:Ontology`` a file declares: an http(s) IRI that can name
    a graph, outside the graphs' namespace (``<namespace>graph/``)."""
    declared = sorted(set(graph.subjects(RDF.type, OWL.Ontology)), key=str)
    named = [subject for subject in declared if isinstance(subject, URIRef)]
    if not named:
        raise OntologyImportError(
            "The file declares no ontology: it needs one owl:Ontology named by an IRI."
        )
    if len(named) > 1:
        raise OntologyImportError(
            f"The file declares {len(named)} ontologies ({', '.join(map(str, named))}): "
            "import them one file each."
        )
    iri = str(named[0])
    if not iri.startswith(("http://", "https://")):
        raise OntologyImportError(f"{iri} is not an http(s) IRI: it cannot name the ontology.")
    try:
        sparql_iri(iri)
    except GraphQuerySpecError as exc:
        raise OntologyImportError(f"{iri} is not an IRI a graph can have.") from exc
    if iri.startswith(graph_namespace(namespace)):
        raise OntologyImportError(f"{iri} is in the graphs' namespace: it names a graph.")
    return named[0]


def _class_iri_values(class_iris: list[str]) -> str:
    """``class_iris`` as a SPARQL VALUES list of IRIs, each one validated."""
    try:
        return " ".join(sparql_iri(iri) for iri in class_iris)
    except GraphQuerySpecError as exc:
        raise OntologyQueryError("class_iris must hold IRIs") from exc


# ── Cached triple-store helpers (module-level to keep cache decorator) ────────


def _get_uri_metadata_from_graph(graph: Graph, uri: str) -> dict:
    """Read label/definition/subClassOf etc. directly from an in-memory rdflib Graph."""
    from rdflib import Namespace

    SKOS = Namespace("http://www.w3.org/2004/02/skos/core#")
    subject = URIRef(uri)
    label = next((str(o) for o in graph.objects(subject, RDFS.label)), None)
    definition = next((str(o) for o in graph.objects(subject, SKOS.definition)), None)
    example = next((str(o) for o in graph.objects(subject, SKOS.example)), None)
    comment = next((str(o) for o in graph.objects(subject, RDFS.comment)), None)
    subclass_of = next(
        (str(o) for o in graph.objects(subject, RDFS.subClassOf) if isinstance(o, URIRef)),
        None,
    )
    subproperty_of = next(
        (str(o) for o in graph.objects(subject, RDFS.subPropertyOf) if isinstance(o, URIRef)),
        None,
    )
    return {
        "label": label or uri,
        "definition": definition,
        "example": example,
        "subClassOf": subclass_of,
        "subPropertyOf": subproperty_of,
        "comment": comment,
    }


@_cache(
    lambda triple_store, uri: f"metadata_uri_{uri}",
    DataType.JSON,
    ttl=timedelta(days=1),
)
def _get_uri_metadata(triple_store: TripleStoreService, uri: str) -> dict:
    query = f"""
    PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
    PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
    SELECT ?label ?definition ?example ?subClassOf ?subPropertyOf ?comment
    WHERE {{
        GRAPH <http://ontology.naas.ai/graph/schema> {{
            OPTIONAL {{ <{uri}> rdfs:label ?label . }}
            OPTIONAL {{ <{uri}> skos:definition ?definition . }}
            OPTIONAL {{ <{uri}> skos:example ?example . }}
            OPTIONAL {{ <{uri}> rdfs:comment ?comment . }}
            OPTIONAL {{
                <{uri}> rdfs:subClassOf ?subClassOf .
                FILTER(isIRI(?subClassOf))
            }}
            OPTIONAL {{
                <{uri}> rdfs:subPropertyOf ?subPropertyOf .
                FILTER(isIRI(?subPropertyOf))
            }}
        }}
    }}
    """
    result: dict = {}
    for row in triple_store.query(query):
        assert isinstance(row, ResultRow)
        result = {
            "label": str(row.label) if row.label else uri,
            "definition": str(row.definition) if row.definition else None,
            "example": str(row.example) if row.example else None,
            "subClassOf": str(row.subClassOf) if row.subClassOf else None,
            "subPropertyOf": str(row.subPropertyOf) if row.subPropertyOf else None,
            "comment": str(row.comment) if row.comment else None,
        }
    return result


def _get_ontology_metadata(triple_store: TripleStoreService, ontology_iri: str) -> dict:
    query = f"""
    PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
    PREFIX owl: <http://www.w3.org/2002/07/owl#>
    PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
    PREFIX dc: <http://purl.org/dc/terms/>
    PREFIX dc11: <http://purl.org/dc/elements/1.1/>
    SELECT ?label ?comment ?versionInfo ?title ?description ?license ?date
    WHERE {{
        GRAPH <http://ontology.naas.ai/graph/schema> {{
            <{ontology_iri}> rdf:type owl:Ontology .
            OPTIONAL {{ <{ontology_iri}> rdfs:label ?label . }}
            OPTIONAL {{ <{ontology_iri}> rdfs:comment ?comment . }}
            OPTIONAL {{ <{ontology_iri}> owl:versionInfo ?versionInfo . }}
            OPTIONAL {{ <{ontology_iri}> dc:title ?title . }}
            OPTIONAL {{ <{ontology_iri}> dc:description ?description . }}
            OPTIONAL {{ <{ontology_iri}> dc:license ?license . }}
            OPTIONAL {{ <{ontology_iri}> dc11:date ?date . }}
        }}
    }}
    """
    result: dict = {}
    for row in triple_store.query(query):
        assert isinstance(row, ResultRow)
        result.update(
            {
                "label": str(row.label) if getattr(row, "label", None) else None,
                "comment": str(row.comment) if getattr(row, "comment", None) else None,
                "versionInfo": str(row.versionInfo) if getattr(row, "versionInfo", None) else None,
                "title": str(row.title) if getattr(row, "title", None) else None,
                "description": str(row.description) if getattr(row, "description", None) else None,
                "license": str(row.license) if getattr(row, "license", None) else None,
                "date": str(row.date) if getattr(row, "date", None) else None,
            }
        )
    return result


# ── Service ───────────────────────────────────────────────────────────────────


def _items_of_records(
    records: list[OntologyRecord], catalog_refs: list[str] | None
) -> list[OntologyFileItemData]:
    """The read model's rows as the live listing gives them, narrowed the same way: a
    module's or a remote module's by the seed, a created one by its IRI, then the
    catalog filter."""
    wanted = None if catalog_refs is None else set(catalog_refs)
    items: list[OntologyFileItemData] = []
    for record in records:
        if wanted is not None:
            if record.source == "workspace":
                if record.path not in wanted:
                    continue
            elif not ontology_matches_seed(record.path, record.module_key, catalog_refs or []):
                continue
        items.append(
            OntologyFileItemData(
                name=record.name,
                path=record.path,
                module_name=record.module_name,
                description=record.description,
                license=record.license,
                contributors=list(record.contributors),
                date=record.date,
                imports=list(record.imports),
                source=record.source,
                iri=record.iri,
                workspace_id=record.workspace_id,
            )
        )
    items.sort(key=lambda item: (item.module_name.lower(), item.name.lower()))
    return filter_ontology_catalog(items, catalog_refs)


class OntologyService:
    def __init__(
        self,
        triple_store_getter: Callable[[], TripleStoreService] | None = None,
        abi_module_getter: Callable[[], Any] | None = None,
        *,
        registry: OntologyRegistry | None = None,
        graphs: OntologyGraphs | None = None,
        read_model: IGraphReadModelReader | None = None,
        versions: OntologyVersions | None = None,
    ) -> None:
        self._triple_store_getter = triple_store_getter
        # The graph read model (#1737): the ontologies' list and stats, read from Nexus's
        # tables once built. None: listed from the modules and the registry each time.
        self.read_model = read_model
        self._abi_module_getter = abi_module_getter
        # Remote modules' ontologies live in the schema graph of the engine's
        # triple store; the module-level graph loaders read them through this.
        self._remote = RemoteOntologyReader(self._get_triple_store)
        install_reader(self._remote)
        # Ontologies created in a workspace (#1718), through their ports only: the
        # registry entries and the content (a named graph each), which the module-level
        # graph loaders read through this. Not given, the factory's: both in the
        # engine's triple store, the only source of truth.
        if registry is None or graphs is None:
            from naas_abi.apps.nexus.apps.api.app.services.ontology.factory import (
                triple_store_ontology_ports,
            )

            default_registry, default_graphs = triple_store_ontology_ports(self._get_triple_store)
            registry = registry or default_registry
            graphs = graphs or default_graphs
        self._registry: OntologyRegistry = registry
        self._graphs: OntologyGraphs = graphs
        install_created_store(self._graphs)
        # The version history of each (#2200), in Nexus's database. None: no history kept
        # (tests of other things).
        self.history: OntologyHistory | None = (
            OntologyHistory(versions, lambda iri: asyncio.to_thread(self._graphs.graph, iri))
            if versions is not None
            else None
        )
        # The listing row of each remote file, by id, for the content it was
        # built from: a file nobody changed is not parsed again.
        self._remote_items: dict[str, tuple[tuple[int, int], OntologyFileItemData | None]] = {}

    # ── Internal ──────────────────────────────────────────────────────────────

    def _get_triple_store(self) -> TripleStoreService:
        if self._triple_store_getter is not None:
            return self._triple_store_getter()
        try:
            from naas_abi import ABIModule

            return ABIModule.get_instance().engine.services.triple_store
        except Exception as exc:
            raise OntologyServiceUnavailableError(
                "Triple store is not initialized. Load API through naas_abi.ABIModule."
            ) from exc

    def _get_abi_module(self) -> Any:
        if self._abi_module_getter is not None:
            return self._abi_module_getter()
        try:
            from naas_abi import ABIModule

            return ABIModule.get_instance()
        except Exception as exc:
            raise OntologyServiceUnavailableError("ABIModule is not initialized.") from exc

    def _resolve_ontology_paths(
        self, ontology_path: str | None, ontologies: list[OntologyFileItemData]
    ) -> list[str]:
        all_paths = [item.path for item in ontologies]
        if ontology_path:
            if ontology_path not in all_paths:
                raise OntologyPathNotFoundError(f"Ontology path not found: {ontology_path}")
            return [ontology_path]
        return all_paths

    # ── Public API ────────────────────────────────────────────────────────────

    async def clear_cache(self, catalog_refs: list[str] | None = None) -> None:
        """Workspace refresh only invalidates permission-keyed graph snapshots."""
        self._remote.clear()
        self._remote_items = {}
        if catalog_refs is not None:
            clear_catalog_import_caches()
            INVALIDATION.tell_others(CHANNEL, IMPORTS)
        else:
            clear_graph_caches()
            INVALIDATION.tell_others(CHANNEL)

    async def list_items(self, catalog_refs: list[str] | None = None) -> list[OntologyItemData]:
        """List all ontology items (OWL Classes and Object Properties)."""
        classes = await self.list_classes(ontology_path=None, catalog_refs=catalog_refs)
        relations = await self.list_relations(ontology_path=None, catalog_refs=catalog_refs)
        return [*classes, *relations]

    async def workspace_dictionary(self, catalog_refs: list[str] | None) -> dict[str, Any]:
        """Project only the files admitted by the workspace ontology catalog."""
        from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology_dictionary import (
            build_workspace_dictionary,
        )

        files = await self.list_ontology_files(catalog_refs=catalog_refs)
        sources = []
        errors = []
        for file in files:
            source = {"path": file.path, "name": file.name, "moduleName": file.module_name}
            try:
                # A file's own triples, imports never followed (imported files must be
                # visible on their own); the platform ontology is read whole (#2234).
                sources.append((source, _load_ontology_graph(file.path)))
            except Exception:
                logger.exception("Could not read dictionary source %s", file.path)
                errors.append(
                    {
                        "path": file.path,
                        "name": file.name,
                        "message": "Could not read this ontology file.",
                    }
                )
        declarations = build_workspace_dictionary(sources, include_ontologies=True)
        # The dictionary itself never follows imports, but a class's BFO bucket
        # and the label of a class it points at usually sit beyond them
        # (abi:Person -> CCO -> BFO; cco:ont00000468 is "Office Building").
        resolver = _ImportResolver([file.path for file in files])
        declared = {item["id"] for item in declarations if item["type"] == "entity"}
        for item in declarations:
            preferred = [source["path"] for source in item["sources"]]
            if item["type"] == "entity":
                item["bfoBucket"], item["bfoAncestors"] = resolver.classify(item["id"], preferred)
            for link, is_class in _dictionary_links(item):
                if link["id"] in declared:
                    continue
                if link["name"] == _local_name(link["id"]):
                    link["name"] = resolver.label(link["id"], preferred) or link["name"]
                if is_class:
                    link["bfoBucket"], link["bfoAncestors"] = resolver.classify(
                        link["id"], preferred
                    )
        return {
            "items": [item for item in declarations if item["type"] != "ontology"],
            "ontologies": [item for item in declarations if item["type"] == "ontology"],
            "file_count": len(files),
            "loaded_file_count": len(sources),
            "errors": errors,
            "complete": not errors,
        }

    async def process_slices(
        self, path: str, catalog_refs: list[str] | None
    ) -> list[dict[str, Any]]:
        """Process slices consolidated into ``path``, with what each one states.

        A module ontology carries its processes verbatim in the onto2py
        consolidated region, whose comments name each slice and its source file.
        The slice files themselves are never listed as ontologies, so they are
        read here only for a file the workspace admits, to tell which classes
        and restrictions came from which process.
        """
        files = await self.list_ontology_files(catalog_refs=catalog_refs)
        if path not in {file.path for file in files}:
            return []
        if is_store_id(path):
            # The slice files of a remote module stay in the module; a created
            # ontology has none.
            return []
        try:
            content = Path(path).read_text(encoding="utf-8")
        except OSError:
            return []
        start = content.find(_CONSOLIDATED_START)
        end = content.find(_CONSOLIDATED_END, start)
        if start < 0 or end < 0:
            return []
        module_root = Path(path).resolve().parents[2]
        slices = []
        for source in re.findall(r"^\s*#\s*Source:\s*(\S+\.ttl)\s*$", content[start:end], re.M):
            slice_path = (module_root / source).resolve()
            if module_root not in slice_path.parents or not slice_path.is_file():
                continue
            try:
                graph = Graph().parse(slice_path, format="turtle")
            except Exception:
                logger.exception("Could not read process slice %s", slice_path)
                continue
            header = next(
                (s for s in graph.subjects(RDF.type, OWL.Ontology) if isinstance(s, URIRef)), None
            )
            title = header and (
                graph.value(header, DCTERMS.title) or graph.value(header, RDFS.label)
            )
            classes = {
                subject
                for subject in graph.subjects(RDFS.subClassOf, None)
                if isinstance(subject, URIRef)
            } | {
                subject
                for subject in graph.subjects(RDF.type, OWL.Class)
                if isinstance(subject, URIRef)
            }
            restrictions = []
            for subject in sorted(classes, key=str):
                for restriction in graph.objects(subject, RDFS.subClassOf):
                    prop = graph.value(restriction, OWL.onProperty)
                    for predicate in (
                        OWL.someValuesFrom,
                        OWL.allValuesFrom,
                        OWL.onClass,
                        OWL.hasValue,
                    ):
                        target = graph.value(restriction, predicate)
                        if isinstance(prop, URIRef) and isinstance(target, URIRef):
                            restrictions.append(
                                {
                                    "subject": str(subject),
                                    "property": str(prop),
                                    "target": str(target),
                                }
                            )
            slices.append(
                {
                    "id": str(header) if header else slice_path.stem,
                    "name": str(title) if title else slice_path.stem,
                    "path": str(slice_path),
                    "classes": sorted(str(item) for item in classes),
                    "restrictions": restrictions,
                }
            )
        return slices

    async def refresh_bfo_bucket(self, iri: str, catalog_refs: list[str] | None) -> str | None:
        """Forget the cached bucket of ``iri`` and resolve it again."""
        key = _bfo_bucket_cache_key(iri)
        if _bfo_bucket_cache.exists(key):
            _bfo_bucket_cache.delete(key)
        files = await self.list_ontology_files(catalog_refs=catalog_refs)
        clear_catalog_import_caches()
        INVALIDATION.tell_others(CHANNEL, IMPORTS)
        return _ImportResolver([file.path for file in files]).bucket(iri, [])

    async def list_classes(
        self,
        ontology_path: str | None,
        catalog_refs: list[str] | None = None,
    ) -> list[OntologyItemData]:
        """List ontology classes (owl:Class) across registered ontology files."""
        ontologies = await self.list_ontology_files(catalog_refs=catalog_refs)
        target_paths = self._resolve_ontology_paths(ontology_path, ontologies)
        by_iri: dict[str, OntologyItemData] = {}

        query = """
            PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
            PREFIX owl: <http://www.w3.org/2002/07/owl#>
            SELECT ?s WHERE {
                ?s rdf:type owl:Class .
                FILTER(isIRI(?s))
            }
        """
        for path in target_paths:
            graph = _load_ontology_graph(path)
            for row in graph.query(query):
                assert isinstance(row, ResultRow)
                iri = str(row.get("s"))
                if iri in by_iri:
                    continue
                data = _get_uri_metadata_from_graph(graph, iri)
                label = data.get("label", "Unknown")
                definition = data.get("definition")
                comment = data.get("comment", "Unknown")
                example = data.get("example", "Unknown")
                parent_id = data.get("subClassOf", "Unknown")
                parent_data = _get_uri_metadata_from_graph(graph, parent_id) if parent_id else None
                parent_label = parent_data.get("label", "Unknown") if parent_data else None
                if _is_bfo_entity_iri(iri):
                    parent_id = None
                    parent_label = None
                by_iri[iri] = OntologyItemData(
                    id=iri,
                    name=label,
                    type="Class",
                    description=str(definition) if definition else str(comment),
                    example=str(example),
                    parent_id=str(parent_id) if parent_id is not None else None,
                    parent_name=str(parent_label) if parent_label is not None else None,
                )
        return sorted(by_iri.values(), key=lambda item: item.name.lower())

    async def list_relations(
        self,
        ontology_path: str | None,
        catalog_refs: list[str] | None = None,
    ) -> list[OntologyItemData]:
        """List ontology object properties (owl:ObjectProperty) across registered ontology files."""
        ontologies = await self.list_ontology_files(catalog_refs=catalog_refs)
        target_paths = self._resolve_ontology_paths(ontology_path, ontologies)
        by_iri: dict[str, OntologyItemData] = {}

        query = """
            PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
            PREFIX owl: <http://www.w3.org/2002/07/owl#>
            SELECT ?s WHERE {
                ?s rdf:type owl:ObjectProperty .
                FILTER(isIRI(?s))
            }
        """
        for path in target_paths:
            graph = _load_ontology_graph(path)
            for row in graph.query(query):
                assert isinstance(row, ResultRow)
                iri = str(row.get("s"))
                if iri in by_iri:
                    continue
                data = _get_uri_metadata_from_graph(graph, iri)
                label = data.get("label", "Unknown")
                definition = data.get("definition", "Unknown")
                comment = data.get("comment", "Unknown")
                parent_id = data.get("subPropertyOf", "Unknown")
                parent_data = _get_uri_metadata_from_graph(graph, parent_id) if parent_id else None
                parent_label = parent_data.get("label", "Unknown") if parent_data else None
                by_iri[iri] = OntologyItemData(
                    id=iri,
                    name=label,
                    type="Object Property",
                    description=str(definition) if definition else str(comment),
                    parent_id=str(parent_id),
                    parent_name=str(parent_label),
                )
        return sorted(by_iri.values(), key=lambda item: item.name.lower())

    @staticmethod
    def _file_item(graph: Graph, path: str, module_name: str) -> OntologyFileItemData | None:
        """The catalog row of an ontology graph, or None without an ``owl:Ontology``."""
        ontology_uri = next(graph.subjects(RDF.type, OWL.Ontology), None)
        if ontology_uri is None:
            return None
        subject = URIRef(str(ontology_uri))
        title = graph.value(subject, DCTERMS.title)
        label = graph.value(subject, RDFS.label)
        description = graph.value(subject, DCTERMS.description)
        license_val = graph.value(subject, DCTERMS.license)
        contributors = list(graph.objects(subject, DCTERMS.contributor))
        date = graph.value(subject, DCTERMS.date)
        imports = list(graph.objects(subject, OWL.imports))
        return OntologyFileItemData(
            name=str(title) if title else str(label),
            description=str(description) if description else None,
            license=str(license_val) if license_val else None,
            contributors=[str(c) for c in contributors],
            date=str(date) if date else None,
            path=path,
            module_name=module_name,
            submodule_name=None,
            imports=[str(i) for i in imports],
            iri=str(ontology_uri),
        )

    def _list_remote_ontology_files(
        self, catalog_refs: list[str] | None
    ) -> list[OntologyFileItemData]:
        """Ontologies remote modules pushed to the engine's schema graph.

        Same filters as the in-engine files: an ``owl:Ontology`` is required and
        ``sandbox`` and ``processes`` slices are skipped. ``module_name`` is the
        remote module id. The schema graph being unreachable never hides the
        in-engine ontologies.
        """
        try:
            files = self._remote.files()
        except Exception as exc:
            logger.warning(f"Could not list remote module ontologies: {exc}")
            return []
        known = self._remote_items
        current: dict[str, tuple[tuple[int, int], OntologyFileItemData | None]] = {}
        items: list[OntologyFileItemData] = []
        for source, text in files:
            parsed = parse_remote_id(source)
            if parsed is None:
                continue
            module_id, relative = parsed
            folders = {part.lower() for part in relative.split("/")}
            if "sandbox" in relative.lower() or "processes" in folders:
                continue
            if catalog_refs is not None and not ontology_matches_seed(
                source, module_id, catalog_refs
            ):
                continue
            version = content_version(text)
            cached = known.get(source)
            if cached is not None and cached[0] == version:
                item = cached[1]
            else:
                try:
                    item = self._file_item(parse_remote_graph(source, text), source, module_id)
                except Exception as exc:
                    logger.warning(f"Skipping unreadable remote ontology {source}: {exc}")
                    continue
            current[source] = (version, item)
            if item is not None:
                items.append(item)
        # Rows a seed filter skipped this time stay; those of removed files go.
        present = {source for source, _ in files}
        self._remote_items = {
            **{source: row for source, row in known.items() if source in present},
            **current,
        }
        return items

    def _list_created_ontology_files(
        self, catalog_refs: list[str] | None
    ) -> list[OntologyFileItemData]:
        """The ontologies created in workspaces (``source: workspace``), as the registry
        lists them, each named by its IRI: one a workspace's offer names (its ref is the
        IRI itself), or all of them for a trusted enumeration (``catalog_refs`` None).
        The registry being unreachable never hides the module ontologies."""
        wanted = None if catalog_refs is None else set(catalog_refs)
        try:
            entries = [e for e in self._registry.list() if wanted is None or e.iri in wanted]
        except Exception as exc:
            logger.warning(f"Could not list the created ontologies: {exc}")
            return []
        return [
            OntologyFileItemData(
                name=entry.label,
                path=entry.iri,
                module_name="Workspace",
                description=entry.description,
                contributors=[entry.creator] if entry.creator else [],
                date=(entry.updated or entry.created).date().isoformat(),
                source="workspace",
                iri=entry.iri,
                workspace_id=entry.workspace_id,
            )
            for entry in entries
        ]

    async def list_ontology_files(
        self, catalog_refs: list[str] | None = None
    ) -> list[OntologyFileItemData]:
        """List ontology files from registered modules, optionally seed-filtered (and the
        platform ontology, every workspace's); once per request and catalog refs after
        ``remember_listings``."""
        memo = _listings.get()
        key = None if catalog_refs is None else tuple(catalog_refs)
        if memo is not None and key in memo:
            return list(memo[key])
        # Every workspace reads the platform ontology (#2234), whatever names its scope (an
        # offer, a stored list, a seed): no scope leaves it out.
        files = await self._list_ontology_files(
            None if catalog_refs is None else with_platform_ontology(catalog_refs)
        )
        if memo is not None:
            memo[key] = list(files)
        return files

    async def _list_ontology_files(
        self, catalog_refs: list[str] | None
    ) -> list[OntologyFileItemData]:
        if self.read_model is not None:
            records = await self.read_model.ontology_catalog()
            if records is not None:
                return _items_of_records(records, catalog_refs)
        return await self.list_ontology_files_live(catalog_refs)

    async def ontology_stats(self, paths: list[str]) -> dict[str, GraphStats]:
        """The read model's stats of these ontologies (declarations and their label,
        definition and example coverage); none without a read model. Missing ones are
        counted in the background."""
        if self.read_model is None or not paths:
            return {}
        return await self.read_model.stats(paths, ONTOLOGY)

    async def list_ontology_files_live(
        self, catalog_refs: list[str] | None
    ) -> list[OntologyFileItemData]:
        """The ontologies as the modules, the schema graph and the registry list them
        now: what the read model is built from."""
        from naas_abi import IAM_ONTOLOGY_FILE

        try:
            abi_module = self._get_abi_module()
            abi_ontologies: list[str] = list(abi_module.ontologies)
            for module in abi_module.engine.modules.values():
                abi_ontologies.extend(module.ontologies)

            ontology_files: list[OntologyFileItemData] = []
            seen: set[str] = set()

            for ontology in abi_ontologies:
                if ontology in seen:
                    continue
                seen.add(ontology)

                # An in-engine path is a file. What looks like a remote id is
                # never opened as one: remote files are listed below.
                if is_remote_id(ontology):
                    continue

                # Only ontologies are listed: any ontologies/**/*.ttl declaring
                # owl:Ontology (checked below), except process slices. Slices are
                # consolidated into ontologies/modules/<Module>Ontology.ttl, which
                # carries their classes and process-ledger declarations.
                catalog_folders = {part.lower() for part in Path(ontology).parts}
                if (
                    "sandbox" in ontology.lower()
                    or "ontologies" not in catalog_folders
                    or "processes" in catalog_folders
                    # The IAM ontology is read through the platform ontology's card (#2234).
                    or _same_file(ontology, IAM_ONTOLOGY_FILE)
                ):
                    continue

                parts = ontology.split("/")
                try:
                    idx = parts.index("ontologies")
                    module_name = parts[idx - 1] if idx > 0 else ""
                except ValueError:
                    module_name = parts[0] if parts else ""
                if catalog_refs is not None and not ontology_matches_seed(
                    ontology, module_name, catalog_refs
                ):
                    continue

                # The module lists its files at boot: one moved, deleted or broken
                # since is skipped, so it cannot hide every other ontology.
                ontology_graph = Graph()
                try:
                    ontology_graph.parse(ontology, format="turtle")
                except Exception as exc:
                    logger.warning(f"Skipping unreadable ontology file {ontology}: {exc}")
                    continue

                item = self._file_item(ontology_graph, ontology, module_name.replace("_", " "))
                if item is not None:
                    ontology_files.append(item)

            # Blocking triple store reads and Turtle parsing: off the event loop.
            ontology_files.extend(
                await asyncio.to_thread(self._list_remote_ontology_files, catalog_refs)
            )
            ontology_files.extend(
                await asyncio.to_thread(self._list_created_ontology_files, catalog_refs)
            )
            ontology_files.sort(key=lambda item: (item.module_name.lower(), item.name.lower()))
            return filter_ontology_catalog(ontology_files, catalog_refs)
        except OntologyServiceUnavailableError:
            raise
        except Exception as exc:
            raise OntologyServiceUnavailableError("Failed to list ontology files") from exc

    async def get_overview_stats(self, ontology_path: str) -> OntologyOverviewStatsData:
        """Return element counts for a specific ontology file."""
        try:
            graph = _load_ontology_graph(ontology_path)
            classes, obj_props, data_props, named_ind, imports = _compute_ontology_stats_for_graph(
                graph
            )
            return OntologyOverviewStatsData(
                name=Path(ontology_path).name,
                path=ontology_path,
                total_items=classes + obj_props + data_props + named_ind,
                classes=classes,
                object_properties=obj_props,
                data_properties=data_props,
                named_individuals=named_ind,
                imports=imports,
            )
        except Exception as exc:
            raise OntologyServiceUnavailableError(
                "Failed to compute ontology overview stats"
            ) from exc

    async def get_all_overview_stats(
        self, catalog_refs: list[str] | None = None
    ) -> OntologyOverviewAggregateStatsData:
        """Return consolidated stats across all registered ontology files."""
        try:
            ontologies = await self.list_ontology_files(catalog_refs=catalog_refs)
            totals = [0, 0, 0, 0, 0]  # classes, obj_props, data_props, named_ind, imports
            for item in ontologies:
                try:
                    graph = _load_ontology_graph(item.path)
                    counts = _compute_ontology_stats_for_graph(graph)
                    for i, v in enumerate(counts):
                        totals[i] += v
                except Exception:
                    continue
            return OntologyOverviewAggregateStatsData(
                name="All ontologies",
                path="*",
                ontologies_count=len(ontologies),
                total_items=totals[0] + totals[1] + totals[2] + totals[3],
                classes=totals[0],
                object_properties=totals[1],
                data_properties=totals[2],
                named_individuals=totals[3],
                imports=totals[4],
            )
        except OntologyServiceUnavailableError:
            raise
        except Exception as exc:
            raise OntologyServiceUnavailableError(
                "Failed to compute aggregate ontology stats"
            ) from exc

    async def get_type_counts(
        self,
        ontology_path: str | None,
        catalog_refs: list[str] | None = None,
    ) -> OntologyTypeCountsData:
        """Return NamedIndividual and DatatypeProperty counts."""
        try:
            ontologies = await self.list_ontology_files(catalog_refs=catalog_refs)
            target_paths = self._resolve_ontology_paths(ontology_path, ontologies)
            named_individuals = 0
            data_properties = 0
            for path in target_paths:
                graph = _load_ontology_graph(path)
                named_individuals += len(set(graph.subjects(RDF.type, OWL.NamedIndividual)))
                data_properties += len(set(graph.subjects(RDF.type, OWL.DatatypeProperty)))
            return OntologyTypeCountsData(
                name=Path(ontology_path).name if ontology_path else "All ontologies",
                path=ontology_path or "*",
                data_properties=data_properties,
                named_individuals=named_individuals,
            )
        except (OntologyPathNotFoundError, OntologyServiceUnavailableError):
            raise
        except Exception as exc:
            raise OntologyServiceUnavailableError("Failed to compute ontology type counts") from exc

    async def get_overview_graph(
        self,
        ontology_path: str | None,
        catalog_refs: list[str] | None = None,
    ) -> OntologyOverviewGraphData:
        """Return ontology dependency/class graph."""
        try:
            ontologies = await self.list_ontology_files(catalog_refs=catalog_refs)
            target_paths = self._resolve_ontology_paths(ontology_path, ontologies)

            if ontology_path:
                # Single ontology: show classes + object properties
                classes_by_iri: dict[str, OntologyOverviewGraphNodeData] = {}
                edges_by_id: dict[str, OntologyOverviewGraphEdgeData] = {}
                collected_prefixes: dict[str, str] = {}

                class_query = """
                    PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
                    PREFIX owl: <http://www.w3.org/2002/07/owl#>
                    PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
                    SELECT ?classIri WHERE {
                        ?classIri rdf:type owl:Class .
                        FILTER(isIRI(?classIri))
                    }
                """
                relation_query = """
                    PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
                    PREFIX owl: <http://www.w3.org/2002/07/owl#>
                    PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
                    PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
                    SELECT DISTINCT ?propertyIri ?propertyLabel ?propertyDefinition ?domain ?range ?parentPropertyIri WHERE {
                        ?propertyIri rdf:type owl:ObjectProperty .
                        FILTER(isIRI(?propertyIri))
                        OPTIONAL { ?propertyIri rdfs:label ?propertyLabel . }
                        OPTIONAL { ?propertyIri skos:definition ?propertyDefinition . }
                        OPTIONAL {
                            {
                                ?propertyIri rdfs:domain ?domain .
                                FILTER(isIRI(?domain))
                            }
                            UNION
                            {
                                ?propertyIri rdfs:domain ?domainUnion .
                                ?domainUnion owl:unionOf/rdf:rest*/rdf:first ?domain .
                                FILTER(isIRI(?domain))
                            }
                        }
                        OPTIONAL {
                            {
                                ?propertyIri rdfs:range ?range .
                                FILTER(isIRI(?range))
                            }
                            UNION
                            {
                                ?propertyIri rdfs:range ?rangeUnion .
                                ?rangeUnion owl:unionOf/rdf:rest*/rdf:first ?range .
                                FILTER(isIRI(?range))
                            }
                        }
                        OPTIONAL {
                            ?propertyIri rdfs:subPropertyOf ?parentPropertyIri .
                            FILTER(isIRI(?parentPropertyIri))
                        }
                    }
                """

                for path in target_paths:
                    # the ontology's graph (``_load_ontology_graph``): used for all queries
                    graph = _load_ontology_graph(path)
                    # imports graph: used only for BFO ancestor resolution — not for queries
                    ancestor_graph = _import_graph(path, [item.path for item in ontologies])

                    for prefix, namespace in graph.namespaces():
                        p = str(prefix)
                        if p and p not in collected_prefixes:
                            collected_prefixes[p] = str(namespace)

                    for row in graph.query(class_query):
                        assert isinstance(row, ResultRow)
                        class_iri = str(row.get("classIri"))
                        if not class_iri or class_iri in classes_by_iri:
                            continue
                        data = _get_uri_metadata_from_graph(ancestor_graph, class_iri)
                        class_label = data.get("label", "Unknown")
                        definition = data.get("definition")
                        comment = data.get("comment", "Unknown")
                        parent_iri = data.get("subClassOf", "Unknown")
                        parent_data = (
                            _get_uri_metadata_from_graph(ancestor_graph, parent_iri)
                            if parent_iri
                            else None
                        )
                        parent_label = parent_data.get("label", "Unknown") if parent_data else None
                        if _is_bfo_entity_iri(class_iri):
                            parent_iri = class_iri
                            parent_label = "entity"
                        bfo_ancestor = _find_bfo_ancestor(ancestor_graph, class_iri)
                        classes_by_iri[class_iri] = OntologyOverviewGraphNodeData(
                            id=class_iri,
                            label=class_label,
                            type=parent_label,
                            properties={
                                "iri": class_iri,
                                "definition": str(definition) if definition else str(comment),
                                "comment": str(comment),
                                "parent_iri": str(parent_iri),
                                "parent_label": str(parent_label),
                                "bfo_parent_iri": bfo_ancestor or "",
                                "is_primary": True,
                            },
                        )

                    restriction_query = """
                        PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
                        PREFIX owl: <http://www.w3.org/2002/07/owl#>
                        PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
                        PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
                        SELECT DISTINCT ?classIri ?propertyIri ?propertyLabel ?targetIri WHERE {
                            ?classIri rdfs:subClassOf ?restriction .
                            ?restriction a owl:Restriction ;
                                         owl:onProperty ?propertyIri .
                            {
                                { ?restriction owl:someValuesFrom ?targetIri . FILTER(isIRI(?targetIri)) }
                                UNION
                                { ?restriction owl:allValuesFrom ?targetIri . FILTER(isIRI(?targetIri)) }
                                UNION
                                { ?restriction owl:hasValue ?targetIri . FILTER(isIRI(?targetIri)) }
                                UNION
                                { ?restriction owl:someValuesFrom ?unionClass . ?unionClass owl:unionOf/rdf:rest*/rdf:first ?targetIri . FILTER(isIRI(?targetIri)) }
                                UNION
                                { ?restriction owl:allValuesFrom ?unionClass . ?unionClass owl:unionOf/rdf:rest*/rdf:first ?targetIri . FILTER(isIRI(?targetIri)) }
                            }
                            OPTIONAL { ?propertyIri rdfs:label ?propertyLabel . }
                            FILTER(isIRI(?classIri))
                            FILTER(isIRI(?propertyIri))
                        }
                    """

                    def _make_node(
                        iri: str, _ag: Graph = ancestor_graph
                    ) -> OntologyOverviewGraphNodeData:
                        d = _get_uri_metadata_from_graph(_ag, iri)
                        lbl = d.get("label", "Unknown")
                        typ = d.get("subClassOf")
                        typ_lbl = (
                            _get_uri_metadata_from_graph(_ag, typ).get("label", "Unknown")
                            if typ
                            else None
                        )
                        if _is_bfo_entity_iri(iri):
                            typ = iri
                            typ_lbl = "entity"
                        defn = d.get("definition")
                        cmnt = d.get("comment")
                        bfo_ancestor = _find_bfo_ancestor(_ag, iri)
                        return OntologyOverviewGraphNodeData(
                            id=iri,
                            label=str(lbl),
                            type=typ_lbl,
                            properties={
                                "iri": iri,
                                "definition": str(defn) if defn else str(cmnt),
                                "parent_iri": str(typ),
                                "parent_label": str(typ_lbl),
                                "bfo_parent_iri": bfo_ancestor or "",
                                "is_primary": False,
                            },
                        )

                    for row in graph.query(relation_query):
                        assert isinstance(row, ResultRow)
                        property_iri = str(row.get("propertyIri"))
                        if not property_iri:
                            continue
                        source_iri = str(row.get("domain")) if row.get("domain") else None
                        target_iri = str(row.get("range")) if row.get("range") else None
                        if not source_iri or not target_iri:
                            continue
                        if source_iri not in classes_by_iri:
                            classes_by_iri[source_iri] = _make_node(source_iri)
                        if target_iri not in classes_by_iri:
                            classes_by_iri[target_iri] = _make_node(target_iri)

                        property_label = (
                            str(row.get("propertyLabel"))
                            if row.get("propertyLabel")
                            else property_iri.split("/")[-1]
                        )
                        edge_id = f"{source_iri}|{property_iri}|{target_iri}"
                        if edge_id in edges_by_id:
                            continue
                        property_definition = (
                            str(row.get("propertyDefinition"))
                            if row.get("propertyDefinition")
                            else ""
                        )
                        parent_property_iri = (
                            str(row.get("parentPropertyIri"))
                            if row.get("parentPropertyIri")
                            else ""
                        )
                        edges_by_id[edge_id] = OntologyOverviewGraphEdgeData(
                            id=edge_id,
                            source=source_iri,
                            target=target_iri,
                            type=property_label,
                            label=property_label,
                            properties={
                                "relation_kind": "object_property",
                                "iri": property_iri,
                                "definition": property_definition,
                                "parent_property_iri": parent_property_iri,
                            },
                        )

                    for row in graph.query(restriction_query):
                        assert isinstance(row, ResultRow)
                        class_iri = str(row.get("classIri")) if row.get("classIri") else None
                        property_iri = (
                            str(row.get("propertyIri")) if row.get("propertyIri") else None
                        )
                        target_iri = str(row.get("targetIri")) if row.get("targetIri") else None
                        if not class_iri or not property_iri or not target_iri:
                            continue

                        if class_iri not in classes_by_iri:
                            classes_by_iri[class_iri] = _make_node(class_iri)
                        if target_iri not in classes_by_iri:
                            classes_by_iri[target_iri] = _make_node(target_iri)

                        property_label = (
                            str(row.get("propertyLabel"))
                            if row.get("propertyLabel")
                            else property_iri.split("/")[-1]
                        )
                        edge_id = f"{class_iri}|restriction|{property_iri}|{target_iri}"
                        if edge_id in edges_by_id:
                            continue
                        prop_data = _get_uri_metadata_from_graph(ancestor_graph, property_iri)
                        prop_definition = prop_data.get("definition", "")
                        edges_by_id[edge_id] = OntologyOverviewGraphEdgeData(
                            id=edge_id,
                            source=class_iri,
                            target=target_iri,
                            type="Restriction",
                            label=property_label,
                            properties={
                                "relation_kind": "restriction",
                                "iri": property_iri,
                                "definition": str(prop_definition) if prop_definition else "",
                                "parent_property_iri": "",
                            },
                        )

                # Dedup owl:equivalentClass pairs — both the ABI wrapper and its BFO
                # counterpart may appear as separate nodes when e.g. abi:Agent has
                # rdfs:subClassOf bfo:BFO_0000040 while abi:MaterialEntity is the
                # canonical equivalent. Keep the ABI IRI; remap any edges.
                equiv_map: dict[str, str] = {}
                for sg, _, og in graph.triples((None, OWL.equivalentClass, None)):
                    if not isinstance(sg, URIRef) or not isinstance(og, URIRef):
                        continue
                    s_str, o_str = str(sg), str(og)
                    if s_str not in classes_by_iri or o_str not in classes_by_iri:
                        continue
                    non_canon, canon = (
                        (o_str, s_str) if s_str.startswith(_ABI_NS) else (s_str, o_str)
                    )
                    equiv_map[non_canon] = canon

                for non_canon in list(equiv_map):
                    classes_by_iri.pop(non_canon, None)

                for eid in list(edges_by_id):
                    edge = edges_by_id[eid]
                    new_src = equiv_map.get(edge.source, edge.source)
                    new_tgt = equiv_map.get(edge.target, edge.target)
                    if new_src != edge.source or new_tgt != edge.target:
                        del edges_by_id[eid]
                        if new_src != new_tgt:
                            new_eid = f"{new_src}|{edge.type}|{new_tgt}"
                            if new_eid not in edges_by_id:
                                edges_by_id[new_eid] = OntologyOverviewGraphEdgeData(
                                    id=new_eid,
                                    source=new_src,
                                    target=new_tgt,
                                    type=edge.type,
                                    label=edge.label,
                                    properties=dict(edge.properties),
                                )

                return OntologyOverviewGraphData(
                    nodes=sorted(classes_by_iri.values(), key=lambda n: n.label.lower()),
                    edges=sorted(edges_by_id.values(), key=lambda e: e.label.lower()),
                    prefixes=collected_prefixes,
                )

            # All ontologies: show import dependency graph
            all_graphs = Graph()
            ontologies_by_iri: dict[str, OntologyOverviewGraphNodeData] = {}
            edges_by_id = {}

            def _label_from_iri(iri: str) -> str:
                if "#" in iri:
                    return iri.rsplit("#", 1)[-1]
                return iri.rstrip("/").rsplit("/", 1)[-1]

            for path in target_paths:
                graph = _load_ontology_graph(path)
                all_graphs += graph

                for subject in graph.subjects(RDF.type, OWL.Ontology):
                    ontology_iri = str(subject)
                    if not ontology_iri or ontology_iri in ontologies_by_iri:
                        continue
                    subject = URIRef(ontology_iri)
                    meta = {
                        key: graph.value(subject, predicate)
                        for key, predicate in {
                            "label": RDFS.label,
                            "comment": RDFS.comment,
                            "versionInfo": OWL.versionInfo,
                            "title": DCTERMS.title,
                            "description": DCTERMS.description,
                            "license": DCTERMS.license,
                            "date": DCTERMS.date,
                        }.items()
                    }
                    meta["date"] = meta["date"] or graph.value(subject, DC.date)
                    title = meta.get("title", "")
                    label = meta.get("label", "")
                    properties: dict[str, str] = {"iri": ontology_iri, "source_path": path}
                    if label:
                        properties["label"] = str(label)
                    elif title:
                        properties["title"] = str(title)
                    for key in ("description", "comment", "versionInfo", "license", "date"):
                        val = meta.get(key)
                        if val:
                            properties[key] = str(val)
                    ontologies_by_iri[ontology_iri] = OntologyOverviewGraphNodeData(
                        id=ontology_iri,
                        label=str(title) if title else str(label),
                        type="Ontology",
                        properties=properties,
                    )

            imports_query = """
                PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
                PREFIX owl: <http://www.w3.org/2002/07/owl#>
                SELECT ?sourceOntology ?targetOntology WHERE {
                    ?sourceOntology rdf:type owl:Ontology .
                    ?sourceOntology owl:imports ?targetOntology .
                    FILTER(isIRI(?sourceOntology) && isIRI(?targetOntology))
                }
            """
            for row in all_graphs.query(imports_query):
                assert isinstance(row, ResultRow)
                source_iri = str(row.get("sourceOntology")) if row.get("sourceOntology") else ""
                target_iri = str(row.get("targetOntology")) if row.get("targetOntology") else ""
                if not source_iri or not target_iri:
                    continue
                for iri in (source_iri, target_iri):
                    if iri not in ontologies_by_iri:
                        ontologies_by_iri[iri] = OntologyOverviewGraphNodeData(
                            id=iri,
                            label=_label_from_iri(iri),
                            type="Imports",
                            properties={"iri": iri},
                        )
                edge_id = f"{source_iri}|imports|{target_iri}"
                if edge_id not in edges_by_id:
                    edges_by_id[edge_id] = OntologyOverviewGraphEdgeData(
                        id=edge_id,
                        source=source_iri,
                        target=target_iri,
                        type="imports",
                        label="imports",
                        properties={
                            "relation_kind": "imports",
                            "iri": str(OWL.imports),
                            "definition": "Ontology import dependency.",
                            "parent_property_iri": "",
                        },
                    )

            all_prefixes: dict[str, str] = {}
            for prefix, namespace in all_graphs.namespaces():
                p = str(prefix)
                if p and p not in all_prefixes:
                    all_prefixes[p] = str(namespace)

            return OntologyOverviewGraphData(
                nodes=sorted(ontologies_by_iri.values(), key=lambda n: n.label.lower()),
                edges=sorted(edges_by_id.values(), key=lambda e: e.label.lower()),
                prefixes=all_prefixes,
            )

        except (OntologyPathNotFoundError, OntologyServiceUnavailableError):
            raise
        except Exception as exc:
            mode = "single_ontology" if ontology_path else "imports_overview"
            raise OntologyServiceUnavailableError(
                f"Failed to compute ontology overview graph ({mode}): "
                f"{type(exc).__name__}: {exc}\n{traceback.format_exc()}"
            ) from exc

    async def get_class_parents(
        self,
        class_iris: list[str],
        ontology_path: str,
        catalog_refs: list[str] | None = None,
    ) -> OntologyOverviewGraphData:
        """Return direct rdfs:subClassOf parents for the given class IRIs.

        Uses the imports-resolved graph so parents from BFO/CCO layers are
        reachable at every level of progressive expansion.
        """
        if not class_iris:
            return OntologyOverviewGraphData(nodes=[], edges=[])
        iris_values = _class_iri_values(class_iris)

        ontologies = await self.list_ontology_files(catalog_refs=catalog_refs)
        self._resolve_ontology_paths(ontology_path, ontologies)
        ancestor_graph = _import_graph(ontology_path, [item.path for item in ontologies])

        # Build equivalence normalisation map: BFO IRI → canonical ABI IRI
        _cp_equiv: dict[str, str] = {}
        for sg, _, og in ancestor_graph.triples((None, OWL.equivalentClass, None)):
            if not isinstance(sg, URIRef) or not isinstance(og, URIRef):
                continue
            s_str, o_str = str(sg), str(og)
            if s_str.startswith(_ABI_NS) and not o_str.startswith(_ABI_NS):
                _cp_equiv[o_str] = s_str
            elif o_str.startswith(_ABI_NS) and not s_str.startswith(_ABI_NS):
                _cp_equiv[s_str] = o_str

        def _cp_canon(iri: str) -> str:
            seen: set[str] = set()
            while iri in _cp_equiv and iri not in seen:
                seen.add(iri)
                iri = _cp_equiv[iri]
            return iri

        new_nodes: dict[str, OntologyOverviewGraphNodeData] = {}
        new_edges: dict[str, OntologyOverviewGraphEdgeData] = {}

        query = f"""
            PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
            SELECT DISTINCT ?subClass ?superClass WHERE {{
                VALUES ?subClass {{ {iris_values} }}
                ?subClass rdfs:subClassOf ?superClass .
                FILTER(isIRI(?superClass))
            }}
        """

        for row in ancestor_graph.query(query):
            assert isinstance(row, ResultRow)
            sub_iri = str(row.get("subClass")) if row.get("subClass") else None
            super_iri = str(row.get("superClass")) if row.get("superClass") else None
            if not sub_iri or not super_iri:
                continue
            sub_iri = _cp_canon(sub_iri)
            super_iri = _cp_canon(super_iri)
            if sub_iri == super_iri:
                continue

            if super_iri not in new_nodes:
                d = _get_uri_metadata_from_graph(ancestor_graph, super_iri)
                raw_lbl = d.get("label")
                lbl = raw_lbl or super_iri.rstrip("/").rsplit("#", 1)[-1].rsplit("/", 1)[-1]
                typ = d.get("subClassOf")
                typ_lbl = (
                    _get_uri_metadata_from_graph(ancestor_graph, typ).get("label", "Unknown")
                    if typ
                    else None
                )
                if _is_bfo_entity_iri(super_iri):
                    typ = super_iri
                    typ_lbl = "entity"
                bfo_anc = _find_bfo_ancestor(ancestor_graph, super_iri)
                new_nodes[super_iri] = OntologyOverviewGraphNodeData(
                    id=super_iri,
                    label=str(lbl),
                    type=typ_lbl,
                    properties={
                        "iri": super_iri,
                        "definition": str(d.get("definition", "")),
                        "parent_iri": str(typ) if typ else "",
                        "parent_label": str(typ_lbl) if typ_lbl else "",
                        "bfo_parent_iri": bfo_anc or "",
                        "is_primary": False,
                    },
                )

            edge_id = f"{sub_iri}|is_a|{super_iri}"
            if edge_id not in new_edges:
                new_edges[edge_id] = OntologyOverviewGraphEdgeData(
                    id=edge_id,
                    source=sub_iri,
                    target=super_iri,
                    type="is a",
                    label="is a",
                    properties={
                        "relation_kind": "is_a",
                        "iri": str(RDFS.subClassOf),
                        "definition": "",
                        "parent_property_iri": "",
                    },
                )

        return OntologyOverviewGraphData(
            nodes=list(new_nodes.values()),
            edges=list(new_edges.values()),
        )

    async def get_subclassof_hierarchy(
        self,
        class_iris: list[str],
        ontology_path: str,
        catalog_refs: list[str] | None = None,
    ) -> OntologyOverviewGraphData:
        """Return the full rdfs:subClassOf hierarchy for the given class IRIs.

        Walks rdfs:subClassOf transitively upward from class_iris and returns
        every (start class + ancestor) node together with every is_a edge
        between them. Each node's ``properties`` dict is annotated with a
        1-based ``level`` key derived from BFS:

          * BFO:entity (BFO_0000001) is level 1.
          * Any other root (no rdfs:subClassOf parent in the closure) is level 1.
          * A child's level is ``min(existing, parent_level + 1)``.

        Cycles and disconnected nodes default to level 1.
        """
        if not class_iris:
            return OntologyOverviewGraphData(nodes=[], edges=[])
        iris_values = _class_iri_values(class_iris)

        ontologies = await self.list_ontology_files(catalog_refs=catalog_refs)
        self._resolve_ontology_paths(ontology_path, ontologies)
        ancestor_graph = _import_graph(ontology_path, [item.path for item in ontologies])

        # 1. Collect every (sub, super) edge in the upward closure with one SPARQL query.
        closure_query = f"""
            PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
            SELECT DISTINCT ?subClass ?superClass WHERE {{
                VALUES ?startClass {{ {iris_values} }}
                ?startClass rdfs:subClassOf* ?subClass .
                ?subClass rdfs:subClassOf ?superClass .
                FILTER(isIRI(?subClass))
                FILTER(isIRI(?superClass))
            }}
        """

        edges_raw: list[tuple[str, str]] = []
        node_iris: set[str] = set(class_iris)
        for row in ancestor_graph.query(closure_query):
            assert isinstance(row, ResultRow)
            sub_iri = str(row.get("subClass")) if row.get("subClass") else None
            super_iri = str(row.get("superClass")) if row.get("superClass") else None
            if not sub_iri or not super_iri:
                continue
            edges_raw.append((sub_iri, super_iri))
            node_iris.add(sub_iri)
            node_iris.add(super_iri)

        # Normalise BFO/foreign IRIs to their ABI owl:equivalentClass counterparts
        # so that e.g. bfo:BFO_0000040 (material entity) and abi:MaterialEntity
        # don't appear as two separate nodes.
        _equiv_norm: dict[str, str] = {}
        for sg, _, og in ancestor_graph.triples((None, OWL.equivalentClass, None)):
            if not isinstance(sg, URIRef) or not isinstance(og, URIRef):
                continue
            s_str, o_str = str(sg), str(og)
            if s_str.startswith(_ABI_NS) and not o_str.startswith(_ABI_NS):
                _equiv_norm[o_str] = s_str
            elif o_str.startswith(_ABI_NS) and not s_str.startswith(_ABI_NS):
                _equiv_norm[s_str] = o_str

        def _canon(iri: str) -> str:
            seen: set[str] = set()
            while iri in _equiv_norm and iri not in seen:
                seen.add(iri)
                iri = _equiv_norm[iri]
            return iri

        edges_raw = [(_canon(s), _canon(t)) for s, t in edges_raw]
        edges_raw = [(s, t) for s, t in edges_raw if s != t]
        node_iris = {_canon(iri) for iri in node_iris}

        # 2. BFS from BFO:entity (and any other roots) to compute levels.
        bfo_entity_iri = "http://purl.obolibrary.org/obo/BFO_0000001"
        parents_by_child: dict[str, set[str]] = {}
        children_by_parent: dict[str, set[str]] = {}
        for sub, sup in edges_raw:
            parents_by_child.setdefault(sub, set()).add(sup)
            children_by_parent.setdefault(sup, set()).add(sub)

        levels: dict[str, int] = {}
        queue: list[tuple[str, int]] = []

        if bfo_entity_iri in node_iris:
            levels[bfo_entity_iri] = 1
            queue.append((bfo_entity_iri, 1))

        for iri in node_iris:
            if iri in levels:
                continue
            if not parents_by_child.get(iri):
                levels[iri] = 1
                queue.append((iri, 1))

        while queue:
            iri, level = queue.pop(0)
            for child in children_by_parent.get(iri, ()):
                next_level = level + 1
                existing = levels.get(child)
                if existing is None or next_level < existing:
                    levels[child] = next_level
                    queue.append((child, next_level))

        # Any cycle/disconnected leftovers default to level 1.
        for iri in node_iris:
            levels.setdefault(iri, 1)

        # 3. Build node + edge result objects.
        primary_iris = set(class_iris)
        result_nodes: dict[str, OntologyOverviewGraphNodeData] = {}
        for iri in node_iris:
            d = _get_uri_metadata_from_graph(ancestor_graph, iri)
            raw_lbl = d.get("label")
            label = raw_lbl or iri.rstrip("/").rsplit("#", 1)[-1].rsplit("/", 1)[-1]
            parent_iri = d.get("subClassOf")
            parent_label = (
                _get_uri_metadata_from_graph(ancestor_graph, parent_iri).get("label", "Unknown")
                if parent_iri
                else None
            )
            if _is_bfo_entity_iri(iri):
                parent_iri = iri
                parent_label = "entity"
            bfo_anc = _find_bfo_ancestor(ancestor_graph, iri)
            result_nodes[iri] = OntologyOverviewGraphNodeData(
                id=iri,
                label=str(label),
                type=parent_label,
                properties={
                    "iri": iri,
                    "definition": str(d.get("definition", "")),
                    "comment": str(d.get("comment", "")),
                    "parent_iri": str(parent_iri) if parent_iri else "",
                    "parent_label": str(parent_label) if parent_label else "",
                    "bfo_parent_iri": bfo_anc or "",
                    "is_primary": iri in primary_iris,
                    "level": levels[iri],
                },
            )

        result_edges: dict[str, OntologyOverviewGraphEdgeData] = {}
        for sub_iri, super_iri in edges_raw:
            edge_id = f"{sub_iri}|is_a|{super_iri}"
            if edge_id in result_edges:
                continue
            result_edges[edge_id] = OntologyOverviewGraphEdgeData(
                id=edge_id,
                source=sub_iri,
                target=super_iri,
                type="is a",
                label="is a",
                properties={
                    "relation_kind": "is_a",
                    "iri": str(RDFS.subClassOf),
                    "definition": "",
                    "parent_property_iri": "",
                },
            )

        return OntologyOverviewGraphData(
            nodes=list(result_nodes.values()),
            edges=list(result_edges.values()),
        )

    # ── Created ontologies (#1718): a named graph at <namespace><Name> ────────────

    @staticmethod
    def new_ontology_iri(namespace: str, name: str) -> str:
        """The IRI an ontology named ``name`` gets: ``<namespace><PascalName>``.

        Raises ``OntologyNameInvalidError`` for a name that does not start with a
        letter, or a reserved one (``Graph``)."""
        try:
            return ontology_iri(namespace, name)
        except InvalidOntologyNameError as exc:
            raise OntologyNameInvalidError(str(exc)) from exc

    async def created_ontology(self, path: str) -> CreatedOntologyData | None:
        """The created ontology ``path`` names, else None (a module's, or none)."""
        if not is_created_id(path):
            return None
        return await asyncio.to_thread(self._registry.get, path)

    async def create_ontology(
        self,
        *,
        namespace: str,
        workspace_id: str,
        user_id: str,
        name: str,
        label: str,
        description: str | None = None,
    ) -> CreatedOntologyData:
        """Create the ontology ``<namespace><Name>`` in ``workspace_id``: its named graph,
        headed by an ``owl:Ontology``, and its registry entry. Nothing is given yet:
        the route gives it to the workspace and the targets (``ontology/sharing``).

        Raises ``OntologyNameInvalidError`` (400) and ``OntologyNameTakenError`` (409):
        an IRI another created ontology, any graph or a module ontology holds."""
        iri = self.new_ontology_iri(namespace, name)
        clean_label = label.strip() or ontology_name(name)
        if await self._iri_taken(iri):
            raise OntologyNameTakenError(
                f"An ontology named {ontology_name(name)!r} exists already ({iri}): "
                "choose another name."
            )
        data = CreatedOntologyData(
            iri=iri,
            name=ontology_name(name),
            label=clean_label,
            workspace_id=workspace_id,
            creator=user_id,
            created=datetime.now(),
            description=(description or "").strip() or None,
        )
        await asyncio.to_thread(self._graphs.write_header, data)
        try:
            await asyncio.to_thread(self._registry.add, data)
        except Exception:
            await asyncio.to_thread(self._graphs.drop, iri)
            raise
        if self.history is not None:
            header = await asyncio.to_thread(self._graphs.graph, iri)
            await self.history.first(data, header, "created")
        return data

    async def _iri_taken(self, iri: str) -> bool:
        """Whether ``iri`` is a created ontology's, any graph's, or a module ontology's."""
        if await asyncio.to_thread(self._registry.exists, iri):
            return True
        if await asyncio.to_thread(self._graphs.has_content, iri):
            return True
        modules = await self.list_ontology_files(catalog_refs=None)
        return any(item.iri == iri for item in modules)

    async def discard_ontology(self, iri: str) -> None:
        """Take back an ontology this request made, when sharing it failed."""
        entry = await asyncio.to_thread(self._registry.get, iri)
        await asyncio.to_thread(self._registry.remove, iri)
        await asyncio.to_thread(self._graphs.drop, iri)
        if entry is not None and self.history is not None:
            await self.history.retire(entry)

    async def editable_ontology(self, path: str | None, workspace_id: str) -> CreatedOntologyData:
        """The created ontology a class or a property goes to, from ``workspace_id``.

        Raises ``OntologyReadOnlyError`` for a module's (a file, read-only), for one
        another workspace made (given here to read), and when none is named."""
        if not path:
            raise OntologyReadOnlyError(
                "Name the ontology to add to: only an ontology created in a workspace "
                "takes new classes and properties."
            )
        record = await self.created_ontology(path)
        if record is None:
            raise OntologyReadOnlyError(
                f"{Path(path).name} is a module ontology: it is read-only. "
                "Create an ontology in the workspace to add classes and properties."
            )
        if record.workspace_id != workspace_id:
            raise OntologyReadOnlyError(
                f"{record.name} was given to this workspace to read: its own workspace changes it."
            )
        return record

    async def add_class(
        self,
        ontology: CreatedOntologyData,
        name: str,
        description: str | None,
        base_class: str | None,
        base_version: int | None = None,
    ) -> OntologyItemData:
        """Add the class ``<ontology IRI>/<PascalName>`` to the created ontology."""
        local = _term_name(name, upper=True)
        triples = self._term(ontology, local, OWL.Class, name, description)
        iri = URIRef(join_iri(ontology.iri, local))
        if base_class:
            triples.add((iri, RDFS.subClassOf, URIRef(_checked_iri(base_class))))
        await self._add_term(ontology, iri, triples, name, base_version)
        return OntologyItemData(
            id=str(iri),
            name=name.strip(),
            type="Class",
            description=description,
            parent_id=base_class,
        )

    async def add_object_property(
        self,
        ontology: CreatedOntologyData,
        name: str,
        description: str | None,
        base_property: str | None,
        domain: str | None = None,
        range_: str | None = None,
        base_version: int | None = None,
    ) -> OntologyItemData:
        """Add the object property ``<ontology IRI>/<camelName>`` to the created
        ontology, with its parent property, domain and range when given."""
        local = _term_name(name, upper=False)
        triples = self._term(ontology, local, OWL.ObjectProperty, name, description)
        iri = URIRef(join_iri(ontology.iri, local))
        for predicate, value in (
            (RDFS.subPropertyOf, base_property),
            (RDFS.domain, domain),
            (RDFS.range, range_),
        ):
            if value:
                triples.add((iri, predicate, URIRef(_checked_iri(value))))
        await self._add_term(ontology, iri, triples, name, base_version)
        return OntologyItemData(
            id=str(iri),
            name=name.strip(),
            type="Object Property",
            description=description,
            parent_id=base_property,
        )

    @staticmethod
    def _term(
        ontology: CreatedOntologyData,
        local: str,
        kind: URIRef,
        label: str,
        description: str | None,
    ) -> Graph:
        iri = URIRef(join_iri(ontology.iri, local))
        triples = Graph()
        triples.add((iri, RDF.type, kind))
        triples.add((iri, RDFS.label, Literal(label.strip())))
        triples.add((iri, RDFS.isDefinedBy, URIRef(ontology.iri)))
        if description and description.strip():
            triples.add((iri, SKOS.definition, Literal(description.strip())))
        return triples

    async def _add_term(
        self,
        ontology: CreatedOntologyData,
        iri: URIRef,
        triples: Graph,
        label: str,
        base_version: int | None,
    ) -> None:
        async with self._writing(ontology, base_version):
            graph = await asyncio.to_thread(self._graphs.graph, ontology.iri)
            if (iri, None, None) in graph:
                raise OntologyNameTakenError(
                    f"{iri.rsplit('/', 1)[-1]} exists already in {ontology.name}: "
                    "choose another name."
                )
            await self._change(
                ontology, graph, Graph(), triples, action="added", subject=iri, label=label.strip()
            )

    @asynccontextmanager
    async def _writing(
        self, ontology: CreatedOntologyData, base_version: int | None
    ) -> AsyncIterator[None]:
        """One save of ``ontology`` at a time, refused when ``base_version`` is not its
        latest version (``OntologyChangedError``); no history kept, nothing held."""
        if self.history is None:
            yield
            return
        async with self.history.writing(ontology, base_version):
            yield

    async def _change(
        self,
        ontology: CreatedOntologyData,
        graph: Graph,
        removed: Graph,
        added: Graph,
        *,
        action: str = "updated",
        subject: URIRef | None = None,
        label: str = "",
        restored_from: int | None = None,
    ) -> bool:
        """Write a change to ``ontology`` (``graph``: its content before it, read in
        ``_writing``); False when there is none. Each change is a version of its history
        (``action``, the term it is about), recorded before the content is written and
        taken back if that fails. The registry says it changed; an ontology made in Nexus
        has its header say so too (``dcterms:modified``), an imported one's header is its
        author's."""
        # Against the change's own triples, never by walking the whole graph.
        kept = Graph()
        for triple in removed:
            if triple in graph and triple not in added:
                kept.add(triple)
        removed = kept
        added = added - graph
        if not len(removed) and not len(added):
            return False
        when = datetime.now()
        if ontology.source_file is None:
            # Exactly what changes: a stamp of the same second is neither removed nor added.
            header, stamp = URIRef(ontology.iri), date_literal(when)
            for stale in graph.objects(header, DCTERMS.modified):
                if stale != stamp:
                    removed.add((header, DCTERMS.modified, stale))
            if (header, DCTERMS.modified, stamp) not in graph:
                added.add((header, DCTERMS.modified, stamp))
        version = (
            await self.history.record(
                ontology,
                graph,
                removed,
                added,
                action=action,
                subject=str(subject) if subject is not None else None,
                label=label,
                restored_from=restored_from,
            )
            if self.history is not None
            else None
        )
        try:
            await asyncio.to_thread(self._graphs.change, ontology.iri, removed, added)
        except Exception:
            if version is not None and self.history is not None:
                await self.history.discard(ontology, version)
            raise
        await asyncio.to_thread(self._registry.touch, ontology.iri, when)
        # What the workspace's dictionary and imports read of it is read again.
        clear_catalog_import_caches()
        return True

    async def ontology_graph(self, ontology: CreatedOntologyData) -> Graph:
        """The content of ``ontology``, its blank nodes as ``change`` takes them back."""
        return await asyncio.to_thread(self._graphs.graph, ontology.iri)

    @staticmethod
    def _declared(graph: Graph, ontology: CreatedOntologyData, iri: str) -> tuple[URIRef, str]:
        """``iri`` and its kind, when ``ontology`` declares it; else
        ``OntologyTermNotFoundError``."""
        subject = URIRef(_checked_iri(iri))
        kind = term_kind(graph, subject)
        if kind is None:
            raise OntologyTermNotFoundError(f"{ontology.label} declares no term {iri}.")
        return subject, kind

    async def update_term(
        self,
        ontology: CreatedOntologyData,
        iri: str,
        *,
        label: str | None = None,
        definition: str | None = None,
        parents: list[str] | None = None,
        domain: list[str] | None = None,
        range_: list[str] | None = None,
        base_version: int | None = None,
    ) -> tuple[OntologyItemData, bool]:
        """Change a term of ``ontology``: what is given (``None``: left as it is). The
        label and the definition are the values the dictionary shows (an empty
        definition removes it); ``parents``, ``domain`` and ``range_`` are the named
        values, anonymous ones kept. Answers the term and whether anything changed.

        Raises ``OntologyTermNotFoundError`` (404) and ``OntologyQueryError`` (400): an
        empty label, a value that is not an IRI, a term its own parent, a domain or a
        range on what is not a property, parents of an individual.
        ``OntologyChangedError`` (409) when ``base_version`` is no longer the latest."""
        async with self._writing(ontology, base_version):
            return await self._update_term(
                ontology,
                iri,
                label=label,
                definition=definition,
                parents=parents,
                domain=domain,
                range_=range_,
            )

    async def _update_term(
        self,
        ontology: CreatedOntologyData,
        iri: str,
        *,
        label: str | None,
        definition: str | None,
        parents: list[str] | None,
        domain: list[str] | None,
        range_: list[str] | None,
    ) -> tuple[OntologyItemData, bool]:
        graph = await self.ontology_graph(ontology)
        subject, kind = self._declared(graph, ontology, iri)
        removed, added = Graph(), Graph()
        if label is not None:
            if not label.strip():
                raise OntologyQueryError("A term's label cannot be empty.")
            set_text(graph, subject, LABEL, label, removed, added)
        if definition is not None:
            set_text(graph, subject, DEFINITION, definition, removed, added)
        parent = RDFS.subClassOf if kind == "entity" else RDFS.subPropertyOf
        if parents is not None:
            if kind == "individual":
                raise OntologyQueryError("An individual's classes are not changed here.")
            checked = [_checked_iri(value) for value in parents]
            if str(subject) in checked:
                raise OntologyQueryError("A term cannot be its own parent.")
            set_links(graph, subject, parent, checked, removed, added)
        for predicate, values in ((RDFS.domain, domain), (RDFS.range, range_)):
            if values is None:
                continue
            if kind not in PROPERTY_KINDS:
                raise OntologyQueryError("Only a property has a domain and a range.")
            checked = [_checked_iri(value) for value in values]
            set_links(graph, subject, predicate, checked, removed, added)
        # The term as it is now: its own triples only, the change applied.
        after = Graph()
        for triple in graph.triples((subject, None, None)):
            after.add(triple)
        after -= removed
        after += added
        changed = await self._change(
            ontology, graph, removed, added, subject=subject, label=term_label(after, subject)
        )
        parent_ids = sorted(str(o) for o in after.objects(subject, parent) if isinstance(o, URIRef))
        item = OntologyItemData(
            id=str(subject),
            name=term_label(after, subject),
            type=kind,
            description=shown_text(after, subject, DEFINITION),
            parent_id=parent_ids[0] if parent_ids else None,
        )
        return item, changed

    async def term_references(
        self, ontology: CreatedOntologyData, iri: str
    ) -> list[TermReferenceData]:
        """The other terms of ``ontology`` that name ``iri``: what deleting it takes from
        them. ``OntologyTermNotFoundError`` when it declares no such term."""
        graph = await self.ontology_graph(ontology)
        subject, _kind = self._declared(graph, ontology, iri)
        _removed, others = axioms_of(graph, subject)
        return self._references(graph, others)

    @staticmethod
    def _references(graph: Graph, others: list[URIRef]) -> list[TermReferenceData]:
        return [
            TermReferenceData(
                iri=str(other),
                label=term_label(graph, other),
                type=term_kind(graph, other) or "term",
            )
            for other in others
        ]

    async def delete_term(
        self, ontology: CreatedOntologyData, iri: str, base_version: int | None = None
    ) -> list[TermReferenceData]:
        """Delete a term of ``ontology`` with every axiom that names it (its triples, the
        ones naming it, the anonymous structures holding it). Answers the other terms it
        took something from. ``OntologyTermNotFoundError`` when it declares no such term:
        nothing changes."""
        async with self._writing(ontology, base_version):
            graph = await self.ontology_graph(ontology)
            subject, _kind = self._declared(graph, ontology, iri)
            removed, others = axioms_of(graph, subject)
            await self._change(
                ontology,
                graph,
                removed,
                Graph(),
                action="deleted",
                subject=subject,
                label=term_label(graph, subject),
            )
            return self._references(graph, others)

    async def update_ontology(
        self,
        ontology: CreatedOntologyData,
        *,
        label: str | None = None,
        description: str | None = None,
        base_version: int | None = None,
    ) -> tuple[CreatedOntologyData, bool]:
        """Change the label or the description of ``ontology`` (``None``: left as it is;
        an empty description removes it): its registry entry and its header (its title
        where it has one, else its ``rdfs:label``). Its name and IRI stay."""
        if label is not None and not label.strip():
            raise OntologyQueryError("An ontology's label cannot be empty.")
        async with self._writing(ontology, base_version):
            return await self._update_ontology(ontology, label, description)

    async def _update_ontology(
        self, ontology: CreatedOntologyData, label: str | None, description: str | None
    ) -> tuple[CreatedOntologyData, bool]:
        graph = await self.ontology_graph(ontology)
        subject = URIRef(ontology.iri)
        removed, added = Graph(), Graph()
        if label is not None:
            set_text(graph, subject, ONTOLOGY_LABEL, label, removed, added, new_on=RDFS.label)
        if description is not None:
            set_text(graph, subject, ONTOLOGY_DESCRIPTION, description, removed, added)
        new_label = label.strip() if label is not None else ontology.label
        new_description = (
            (description.strip() or None) if description is not None else ontology.description
        )
        entry_changed = (new_label, new_description) != (ontology.label, ontology.description)
        changed = await self._change(
            ontology, graph, removed, added, action="renamed", subject=subject, label=new_label
        )
        updated = replace(ontology, label=new_label, description=new_description)
        if entry_changed:
            await asyncio.to_thread(self._registry.update, updated)
        return updated, changed or entry_changed

    async def lost_ontologies(self) -> list[CreatedOntologyData]:
        """The ontologies made in Nexus whose content is still there but whose registry
        entry is not (a platform rebuild removed them before #2199): each as its header
        says it, with no workspace yet."""
        known = {entry.iri for entry in await asyncio.to_thread(self._registry.list)}
        headers = await asyncio.to_thread(self._graphs.nexus_headers)
        return [entry for entry in headers if entry.iri not in known]

    async def restore_entry(self, entry: CreatedOntologyData, workspace_id: str) -> None:
        """Register again a lost ontology (``lost_ontologies``) in ``workspace_id``."""
        await asyncio.to_thread(self._registry.add, replace(entry, workspace_id=workspace_id))
        if entry.updated is not None:
            await asyncio.to_thread(self._registry.touch, entry.iri, entry.updated)
        clear_catalog_import_caches()

    async def delete_ontology(self, ontology: CreatedOntologyData) -> None:
        """Delete ``ontology``: its registry entry (the catalog's) and its content. The
        access given to workspaces is taken back by the caller first (``sharing``)."""
        await asyncio.to_thread(self._registry.remove, ontology.iri)
        await asyncio.to_thread(self._graphs.drop, ontology.iri)
        clear_catalog_import_caches()
        if self.history is not None:
            # Kept, read by nobody, for RETIRED_HISTORY_DAYS days (ADR 20261223).
            await self.history.retire(ontology)

    # ── Version history (#2200) ──────────────────────────────────────────────────────────

    def _kept_history(self) -> OntologyHistory:
        if self.history is None:
            raise OntologyServiceUnavailableError("No version history is kept here.")
        return self.history

    async def list_versions(
        self, ontology: CreatedOntologyData, *, before: int | None = None, limit: int = 50
    ) -> tuple[list[OntologyVersionData], int]:
        """The versions of ``ontology``, newest first, numbered below ``before``; and how
        many it has. One that predates the history gets its first version now."""
        return await self._kept_history().page(ontology, before=before, limit=limit)

    async def head_version(self, ontology: CreatedOntologyData) -> OntologyVersionData | None:
        """The latest version of ``ontology`` (None: no history kept)."""
        return await self.history.head(ontology) if self.history is not None else None

    async def ontology_version(
        self, ontology: CreatedOntologyData, version_id: str
    ) -> OntologyVersionData:
        """``OntologyVersionNotFoundError`` when its history has no ``version_id``."""
        return await self._kept_history().version(ontology, version_id)

    async def version_turtle(
        self, ontology: CreatedOntologyData, version_id: str
    ) -> OntologyExportData:
        """A version of ``ontology`` as Turtle: ``<Name>-v<number>.ttl``."""
        history = self._kept_history()
        version = await history.version(ontology, version_id)
        graph = await history.content(ontology, version)
        for prefix, namespace in (await self.ontology_graph(ontology)).namespaces():
            graph.bind(prefix, namespace, override=False)
        content = graph.serialize(format="turtle")
        return OntologyExportData(
            filename=f"{ontology.name}-v{version.number}.ttl", content=content.encode("utf-8")
        )

    async def compare_versions(
        self, ontology: CreatedOntologyData, target_id: str, base_id: str | None = None
    ) -> VersionComparison:
        """The terms added, removed and changed from ``base_id`` (default: the version
        before) to ``target_id``."""
        return await self._kept_history().compare(ontology, target_id, base_id)

    async def restore_version(
        self, ontology: CreatedOntologyData, version_id: str, base_version: int | None = None
    ) -> tuple[CreatedOntologyData, bool]:
        """Give ``ontology`` the content of ``version_id`` again: a new version, the later
        ones kept. Its catalog entry follows the header restored (label, description). An
        ontology made in Nexus keeps saying when it changed (``dcterms:modified``: now).
        Answers the entry and whether anything changed (nothing: no version)."""
        history = self._kept_history()
        async with self._writing(ontology, base_version):
            version = await history.version(ontology, version_id)
            target = await history.content(ontology, version)
            graph = await self.ontology_graph(ontology)
            removed, added = difference(graph, target)
            header = URIRef(ontology.iri)
            if ontology.source_file is None:
                for side in (removed, added):
                    side.remove((header, DCTERMS.modified, None))
            changed = await self._change(
                ontology,
                graph,
                removed,
                added,
                action="restored",
                restored_from=version.number,
            )
            label = shown_text(target, header, ONTOLOGY_LABEL) or ontology.label
            description = shown_text(target, header, ONTOLOGY_DESCRIPTION)
            updated = replace(ontology, label=label, description=description)
            if (label, description) != (ontology.label, ontology.description):
                await asyncio.to_thread(self._registry.update, updated)
            return updated, changed

    async def purge_histories(self) -> int:
        """Delete the histories of ontologies deleted long enough ago (``history.purge``)."""
        return await self.history.purge() if self.history is not None else 0

    async def ontology_turtle(self, iri: str) -> OntologyExportData:
        """The created ontology ``iri`` as Turtle: ``<Name>.ttl``."""
        record = await self.created_ontology(iri)
        if record is None:
            raise OntologyPathNotFoundError(f"Ontology path not found: {iri}")
        graph = await asyncio.to_thread(self._graphs.graph, iri)
        content = graph.serialize(format="turtle")
        return OntologyExportData(filename=f"{record.name}.ttl", content=content.encode("utf-8"))

    async def import_ontology(
        self,
        *,
        namespace: str,
        workspace_id: str,
        user_id: str,
        content: bytes,
        filename: str,
    ) -> ImportedOntologyData:
        """Import an ontology file into ``workspace_id``: every triple of it, blank nodes
        included, in a named graph at the IRI of the ``owl:Ontology`` it declares, and its
        registry entry (label: its title, else its ``rdfs:label``; ``source_file``: the
        file's name). Nothing is given yet: the route gives it to the workspace.

        Raises ``OntologyImportError`` (400: a format not accepted, no ontology or
        several, an IRI that cannot name it), ``OntologyTooLargeError`` (413),
        ``OntologyParseError`` (400) and ``OntologyNameTakenError`` (409: an IRI another
        ontology, any graph or a module ontology holds). Nothing is saved then."""
        name = filename.strip()
        if not name.lower().endswith(ONTOLOGY_IMPORT_EXTENSIONS):
            raise OntologyImportError(
                f"{name or 'The file'} is not an ontology file: "
                f"import one of {', '.join(ONTOLOGY_IMPORT_EXTENSIONS)}."
            )
        if len(content) > ONTOLOGY_IMPORT_MAX_BYTES:
            raise OntologyTooLargeError(
                f"{name} is larger than {ONTOLOGY_IMPORT_MAX_BYTES // 1_000_000} MB."
            )
        if not content.strip():
            raise OntologyParseError(f"{name} is empty.")
        graph = await asyncio.to_thread(lambda: _fresh_blank_nodes(_parse_import(content, name)))
        subject = _declared_ontology(graph, namespace)
        iri = str(subject)
        if await self._iri_taken(iri):
            raise OntologyNameTakenError(
                f"An ontology or a graph at {iri} exists already: nothing was imported."
            )
        label = (
            _ontology_title(graph)
            or shown_text(graph, subject, (RDFS.label,))
            or ontology_entry_name(iri)
        )
        entry = CreatedOntologyData(
            iri=iri,
            name=ontology_entry_name(iri),
            label=label,
            workspace_id=workspace_id,
            creator=user_id,
            created=datetime.now(),
            description=shown_text(graph, subject, ONTOLOGY_DESCRIPTION),
            source_file=name,
        )
        await asyncio.to_thread(self._graphs.change, iri, Graph(), graph)
        try:
            await asyncio.to_thread(self._registry.add, entry)
        except Exception:
            await asyncio.to_thread(self._graphs.drop, iri)
            raise
        clear_catalog_import_caches()
        if self.history is not None:
            await self.history.first(entry, graph, "imported")

        def declared(rdf_type: URIRef) -> int:
            return len({s for s in graph.subjects(RDF.type, rdf_type) if isinstance(s, URIRef)})

        return ImportedOntologyData(
            entry=entry,
            triples=len(graph),
            classes=declared(OWL.Class),
            properties=declared(OWL.ObjectProperty) + declared(OWL.DatatypeProperty),
        )

    async def export_ontology_file(self, ontology_path: str) -> Path:
        """The file of an in-engine ontology. A remote id is not a file."""
        path = Path(ontology_path)
        if is_remote_id(ontology_path) or not path.exists() or not path.is_file():
            from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology__schema import (
                OntologyFileNotFoundError,
            )

            raise OntologyFileNotFoundError("Ontology file does not exist")
        return path

    async def export_ontology(self, ontology_path: str) -> OntologyExportData:
        """An ontology to download, whichever kind: a file, a remote text, or a created
        ontology serialized as Turtle (``<Name>.ttl``)."""
        if is_created_id(ontology_path):
            return await self.ontology_turtle(ontology_path)
        if _is_platform_ontology_file(ontology_path):
            # What its card shows: all of ABI, its imports included (#2234).
            text = await asyncio.to_thread(
                lambda: _load_ontology_graph(ontology_path).serialize(format="turtle")
            )
            return OntologyExportData(filename=Path(ontology_path).name, content=text.encode())
        if not is_remote_id(ontology_path):
            path = await self.export_ontology_file(ontology_path)
            return OntologyExportData(filename=path.name, path=path)
        try:
            text = self._remote.read(ontology_path)
        except OntologyPathNotFoundError:
            raise
        except Exception as exc:
            raise OntologyServiceUnavailableError("Failed to read the remote ontology") from exc
        return OntologyExportData(filename=Path(ontology_path).name, content=text.encode("utf-8"))

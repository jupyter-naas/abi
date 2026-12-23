"""Resolve local ontology imports strictly inside an admitted catalog snapshot, plus the
platform ontology's own imports (#2234), which every workspace reads."""

import re
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote, urlparse

from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology_source import (
    active_reader,
    content_version,
    graph_version,
    is_created_id,
    is_remote_id,
    is_store_id,
    load_created_graph,
    load_remote_graph,
)
from rdflib import Graph, URIRef
from rdflib.namespace import OWL, RDF

Snapshot = tuple[tuple[str, int, int], ...]
_ABI = "http://ontology.naas.ai/abi/"


def _version(path: str) -> tuple[int, int]:
    """A change token: a file's mtime and size, a remote text's hash and length, or a
    created ontology's triples' (its named graph)."""
    if is_remote_id(path):
        return content_version(active_reader().read(path))
    if is_created_id(path):
        return graph_version(load_created_graph(path))
    stat = Path(path).stat()
    return stat.st_mtime_ns, stat.st_size


def _snapshot(paths: list[str]) -> Snapshot:
    return tuple(sorted((path, *_version(path)) for path in set(paths)))


_FORMATS = {".ttl": "turtle", ".nt": "nt", ".owl": "xml", ".rdf": "xml"}


def _parse(path: str) -> Graph:
    if is_remote_id(path):
        return load_remote_graph(path)
    if is_created_id(path):
        return load_created_graph(path)
    return Graph().parse(path, format=_FORMATS.get(Path(path).suffix.lower()))


@lru_cache(maxsize=8)
def _catalog_graphs(snapshot: Snapshot) -> dict[str, Graph]:
    return {path: _parse(path) for path, _, _ in snapshot}


@lru_cache(maxsize=64)
def _bundled_graph(path: str, mtime_ns: int) -> Graph:
    return Graph().parse(path, format=_FORMATS.get(Path(path).suffix.lower()))


_ONTOLOGY_HEADER = re.compile(r"^(\S+)\s+(?:a|rdf:type)\s+owl:Ontology\b", re.M)
_PREFIX = re.compile(r"^@prefix\s+([\w-]*):\s*<([^>]*)>", re.M)
_IMPORTS = re.compile(r"owl:imports\s+((?:<[^>]+>\s*,\s*)*<[^>]+>)")


def _header(path: str) -> tuple[str | None, tuple[str, ...]]:
    """The IRI a Turtle file declares as its ``owl:Ontology`` and the IRIs it imports,
    read from its text (nothing parsed until an import names it)."""
    text = Path(path).read_text(encoding="utf-8")
    imports = tuple(
        iri for group in _IMPORTS.findall(text) for iri in re.findall(r"<([^>]+)>", group)
    )
    match = _ONTOLOGY_HEADER.search(text)
    if match is None:
        return None, imports
    name = match.group(1)
    if name.startswith("<") and name.endswith(">"):
        return name[1:-1], imports
    prefix, _, local = name.partition(":")
    namespace = dict(_PREFIX.findall(text)).get(prefix)
    return (None if namespace is None else namespace + local), imports


@lru_cache(maxsize=1)
def _platform_ontologies() -> tuple[tuple[str, str], ...]:
    """The platform ontology and what it imports, transitively, by IRI: its file (#2234).
    Every workspace reads the platform ontology, so these resolve in every one; no other
    file of the platform does."""
    from naas_abi import PLATFORM_ONTOLOGY_FILE, platform_ontology_files

    headers = {path: _header(path) for path in platform_ontology_files()}
    by_iri = {iri: path for path, (iri, _) in headers.items() if iri is not None}
    found: dict[str, str] = {}
    pending = [str(PLATFORM_ONTOLOGY_FILE)]
    while pending:
        path = pending.pop()
        iri, imports = headers.get(path, (None, ()))
        if iri is None or iri in found:
            continue
        found[iri] = path
        pending.extend(by_iri[i] for i in imports if i in by_iri)
    return tuple(found.items())


@lru_cache(maxsize=32)
def _resolve(
    root: str,
    snapshot: Snapshot,
    aliases: tuple[tuple[str, str], ...],
    bundled_dir: str | None = None,
) -> Graph:
    graphs = dict(_catalog_graphs(snapshot))
    by_iri: dict[str, set[str]] = {}
    suffixes: dict[str, set[str]] = {}
    for path, graph in graphs.items():
        if not is_store_id(path):
            by_iri.setdefault(Path(path).resolve().as_uri(), set()).add(path)
        for subject in graph.subjects(RDF.type, OWL.Ontology):
            by_iri.setdefault(str(subject), set()).add(path)
            package = graph.value(subject, URIRef(_ABI + "pythonPackage"))
            resource = graph.value(subject, URIRef(_ABI + "ontologyResource"))
            if package and resource:
                suffixes.setdefault(f"{package}/{resource}", set()).add(path)
        for uri, relative in aliases:
            if Path(path).name == Path(relative).name:
                by_iri.setdefault(uri, set()).add(path)
    # Standard upper ontologies (BFO, CCO) ship with the package rather than in
    # any workspace catalog. Only explicitly aliased IRIs may reach them, and
    # only when no catalog file already answers for that IRI.
    if bundled_dir:
        for uri, relative in aliases:
            bundled = Path(bundled_dir) / relative
            if uri not in by_iri and bundled.is_file():
                by_iri[uri] = {str(bundled)}
    # The platform ontology's imports (#2234): read from the platform's files, only when
    # no catalog file answers for the IRI, and parsed only when imported.
    for uri, platform_file in _platform_ontologies():
        by_iri.setdefault(uri, {platform_file})

    result = Graph()
    pending = [root]
    visited: set[str] = set()
    while pending:
        path = pending.pop()
        if path in visited:
            continue
        visited.add(path)
        if path not in graphs:
            graphs[path] = _bundled_graph(path, Path(path).stat().st_mtime_ns)
        source = graphs[path]
        result += source
        for prefix, namespace in source.namespaces():
            result.bind(prefix, namespace)
        for imported in source.objects(None, OWL.imports):
            uri = str(imported)
            targets = set(by_iri.get(uri, ()))
            if uri.startswith("file://"):
                imported_path = unquote(urlparse(uri).path)
                for suffix, candidates in suffixes.items():
                    if imported_path.endswith("/" + suffix):
                        targets.update(candidates)
            # An unresolved import stays a reference. Never fetch or consult a global map.
            pending.extend(sorted(targets - visited))
    return result


def load_catalog_import_graph(
    root: str,
    paths: list[str],
    aliases: dict[str, str],
    bundled_dir: str | None = None,
) -> Graph:
    """Graph of ``root`` plus its transitive imports within the catalog.

    ``bundled_dir`` holds the package's own copies of the aliased standard
    ontologies; an aliased import with no catalog match is read from there. An import
    of an ontology of the platform (``platform_ontology_files``) with no catalog match is
    read from its file: every workspace reads the platform ontology.
    """
    if root not in paths:
        raise ValueError("Ontology is outside the admitted catalog")
    return _resolve(root, _snapshot(paths), tuple(sorted(aliases.items())), bundled_dir)


def clear_catalog_import_caches() -> None:
    _resolve.cache_clear()
    _catalog_graphs.cache_clear()
    _bundled_graph.cache_clear()

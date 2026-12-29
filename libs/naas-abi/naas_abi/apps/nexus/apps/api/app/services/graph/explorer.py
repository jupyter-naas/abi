"""Read-only projections for the Explorer. Composer query execution stays separate."""

from __future__ import annotations

import contextvars
import logging
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Protocol

from naas_abi.apps.nexus.apps.api.app.services.graph.graph__schema import (
    GraphAccessError,
    GraphPackData,
    GraphQuerySpecError,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.query.sparql_safe import (
    sparql_iri,
    sparql_is_permission,
    sparql_string_literal,
)
from naas_abi.apps.nexus.graph_policy_config import SCHEMA_GRAPH, is_platform_graph
from naas_abi_core.services.iam.action_types import is_permission
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError, ResourceNotFoundError
from naas_abi_core.services.triple_store.TripleStorePorts import Exceptions as TripleStoreErrors

logger = logging.getLogger(__name__)

# Fuseki rejects very large VALUES blocks (HTTP 400); hierarchy is best-effort only.
_CATALOG_ENRICH_CLASS_LIMIT = 250
_CATALOG_LABEL_BATCH = 80
# A graph that does not exist, or that the caller does not read.
_NOT_THERE = (TripleStoreErrors.GraphNotFoundError, PermissionDeniedError, ResourceNotFoundError)

PREFIXES = """
PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX owl: <http://www.w3.org/2002/07/owl#>
"""
NAMED = "http://www.w3.org/2002/07/owl#NamedIndividual"
# An individual's picture: a logo or a portrait URL the graph holds (an absolute path the API
# serves, or a web URL). Read for the individuals a page draws, so the graph can show them.
IMAGE_PATTERN = """{ ?s ?imageProperty ?image .
  FILTER(isLiteral(?image) && REGEX(STR(?imageProperty), "(logo|portrait)_url$")
    && (STRSTARTS(STR(?image), "/") || STRSTARTS(STR(?image), "http"))) }"""
# A typed IRI is an instance, except resources declaring schema constructs.
INSTANCE = """
?s a ?instanceType . FILTER(isIRI(?s) && isIRI(?instanceType))
FILTER(?instanceType NOT IN (owl:Class, rdfs:Class, owl:Ontology,
 owl:ObjectProperty, owl:DatatypeProperty, owl:AnnotationProperty,
 rdf:Property, rdfs:Datatype, owl:Restriction, owl:Axiom))
MINUS { ?s a ?schemaType .
 VALUES ?schemaType { owl:Class rdfs:Class owl:Ontology owl:ObjectProperty
 owl:DatatypeProperty owl:AnnotationProperty rdf:Property rdfs:Datatype owl:Restriction owl:Axiom } }
"""


class QueryStore(Protocol):
    def query(self, query: str, /) -> Iterable[Any]: ...


def rows(store: QueryStore, query: str) -> list[dict[str, Any]]:
    # Propagate failures: a failed query must not masquerade as an empty graph.
    return [row.asdict() for row in store.query(PREFIXES + query)]


def _try_rows(store: QueryStore, query: str) -> list[dict[str, Any]]:
    try:
        return rows(store, query)
    except Exception as exc:
        logger.debug("Explorer optional SPARQL skipped: %s", exc)
        return []


def resolve_graphs(packs: list[GraphPackData], requested: list[str]) -> list[str]:
    allowed = {g.uri for pack in packs for g in pack.graphs}
    for uri in requested:
        sparql_iri(uri)
    if set(requested) - allowed:
        raise GraphAccessError("One or more selected graphs are unavailable.")
    return sorted(set(requested) if requested else allowed)


def values(graphs: list[str]) -> str:
    return "VALUES ?g { " + " ".join(map(sparql_iri, graphs)) + " }"


def local_name(uri: str) -> str:
    return uri.rsplit("#", 1)[-1].rsplit("/", 1)[-1] or uri


def _catalog_class_counts_combined(
    store: QueryStore, graphs: list[str]
) -> dict[str, dict[str, Any]]:
    scope = values(graphs)
    return {
        str(row["cls"]): {
            "uri": str(row["cls"]),
            "label": local_name(str(row["cls"])),
            "count": int(row["total"]),
            "parents": [],
        }
        for row in rows(
            store,
            f"""
          SELECT ?cls (COUNT(DISTINCT ?s) AS ?total) WHERE {{
            {scope} GRAPH ?g {{ {INSTANCE} BIND(?instanceType AS ?cls)
              FILTER(?cls != owl:NamedIndividual) }}
          }} GROUP BY ?cls
        """,
        )
    }


def _catalog_class_counts_one_graph(store: QueryStore, graph_uri: str) -> dict[str, dict[str, Any]]:
    batch = rows(
        store,
        f"""
          SELECT ?cls (COUNT(DISTINCT ?s) AS ?total) WHERE {{
            GRAPH {sparql_iri(graph_uri)} {{ {INSTANCE} BIND(?instanceType AS ?cls)
              FILTER(?cls != owl:NamedIndividual) }}
          }} GROUP BY ?cls
        """,
    )
    return {
        str(row["cls"]): {
            "uri": str(row["cls"]),
            "label": local_name(str(row["cls"])),
            "count": int(row["total"]),
            "parents": [],
        }
        for row in batch
    }


def _catalog_class_counts_per_graph(
    store: QueryStore, graphs: list[str]
) -> dict[str, dict[str, Any]]:
    """One COUNT query per graph; sums may over-count cross-graph instances."""
    classes: dict[str, dict[str, Any]] = {}
    for graph_uri in graphs:
        try:
            batch = _catalog_class_counts_one_graph(store, graph_uri)
        except Exception:
            continue
        for uri, row in batch.items():
            if uri in classes:
                classes[uri]["count"] += row["count"]
            else:
                classes[uri] = dict(row)
    return classes


def _catalog_class_counts(store: QueryStore, graphs: list[str]) -> dict[str, dict[str, Any]]:
    if graphs:
        try:
            return _catalog_class_counts_combined(store, graphs)
        except Exception:
            pass
    return _catalog_class_counts_per_graph(store, graphs)


def _defining_graphs(graphs: list[str], schema_uri: str) -> list[str]:
    """Where the classes of ``graphs`` are defined: the schema graph, and the platform's
    graphs among them, which define their own terms (an organization's admin reads that
    one and not the schema graph, #2235)."""
    return [schema_uri, *(graph for graph in graphs if is_platform_graph(graph))]


def _enrich_catalog_classes(
    store: QueryStore,
    classes: dict[str, dict[str, Any]],
    graphs: list[str],
    schema_uri: str,
) -> bool:
    """Label ``classes``, link them to their superclasses and describe them. False when a
    label or the hierarchy could not be read: they are then of no known name or bucket."""
    ranked = sorted(
        classes.values(),
        key=lambda c: (-int(c["count"]), c["label"].lower(), c["uri"]),
    )[:_CATALOG_ENRICH_CLASS_LIMIT]
    if not ranked:
        return True
    class_values = " ".join(map(sparql_iri, (c["uri"] for c in ranked)))
    defining = _defining_graphs(graphs, schema_uri)
    # Up the hierarchy through superclasses and equivalent classes alike (either way
    # round): `abi:Quality owl:equivalentClass bfo:BFO_0000019` is how many reach BFO.
    step = "(rdfs:subClassOf|owl:equivalentClass|^owl:equivalentClass)"
    hierarchy: list[dict[str, Any]] = []
    complete = True
    # One graph at a time: over two, the store walks the path from every class of both and
    # runs out of time. The same by ``VALUES ?g``, even over one.
    for graph in defining:
        try:
            hierarchy += rows(
                store,
                f"""
          SELECT DISTINCT ?child ?kind ?parent WHERE {{
            VALUES ?cls {{ {class_values} }}
            GRAPH {sparql_iri(graph)} {{ ?cls {step}* ?child .
              {{ ?child rdfs:subClassOf ?parent . BIND("sub" AS ?kind) }}
              UNION {{ ?child owl:equivalentClass ?parent . BIND("eq" AS ?kind) }}
              UNION {{ ?parent owl:equivalentClass ?child . BIND("eq" AS ?kind) }}
              FILTER(isIRI(?child) && isIRI(?parent) && ?child != ?parent) }}
          }}
        """,
            )
        except _NOT_THERE:
            continue
        except Exception as exc:  # noqa: BLE001 - the page still lists the classes
            logger.warning("The hierarchy of the classes of %s was not read: %r", graph, exc)
            complete = False
    for row in hierarchy:
        child, parent = str(row["child"]), str(row["parent"])
        for uri in (child, parent):
            classes.setdefault(
                uri,
                {"uri": uri, "label": local_name(uri), "count": 0, "parents": []},
            )
        key = "equivalents" if str(row["kind"]) == "eq" else "parents"
        linked = classes[child].setdefault(key, [])
        if parent not in linked:
            linked.append(parent)
    label_scope = values(sorted(set(graphs + [schema_uri])))
    uris = [c["uri"] for c in classes.values()]
    for offset in range(0, len(uris), _CATALOG_LABEL_BATCH):
        batch = uris[offset : offset + _CATALOG_LABEL_BATCH]
        label_values = " ".join(map(sparql_iri, batch))
        try:
            labels = rows(
                store,
                f"""
          SELECT ?cls (MIN(STR(?rawLabel)) AS ?label) WHERE {{
            VALUES ?cls {{ {label_values} }} {label_scope}
            GRAPH ?g {{ ?cls rdfs:label ?rawLabel . FILTER(isLiteral(?rawLabel)) }}
          }} GROUP BY ?cls
        """,
            )
        except Exception as exc:  # noqa: BLE001 - the page still lists the classes
            logger.warning("The labels of the graphs' classes were not read: %r", exc)
            labels, complete = [], False
        for row in labels:
            classes[str(row["cls"])]["label"] = str(row["label"])
    # Their description, where the schema graph gives one: what a class picker shows.
    for uri, description in term_definitions(store, uris, *defining).items():
        classes[uri]["description"] = description
    return complete


_DEFINITION_PREDICATES = (
    "http://www.w3.org/2004/02/skos/core#definition",
    "http://purl.obolibrary.org/obo/IAO_0000115",
    "http://www.w3.org/2000/01/rdf-schema#comment",
)


def term_definitions(store: QueryStore, iris: list[str], *schema_uris: str) -> dict[str, str]:
    """``{IRI: definition}`` for the terms the schema graphs define: their
    ``skos:definition``, else IAO's definition, else their ``rdfs:comment``. A term it
    does not define is left out; a failed read defines none."""
    found: dict[str, tuple[int, str]] = {}
    schema = values(list(schema_uris))
    predicates = " ".join(map(sparql_iri, _DEFINITION_PREDICATES))
    unique = sorted(set(iris))
    for offset in range(0, len(unique), _CATALOG_LABEL_BATCH):
        batch = " ".join(map(sparql_iri, unique[offset : offset + _CATALOG_LABEL_BATCH]))
        for row in _try_rows(
            store,
            f"""
          SELECT ?term ?p (MIN(STR(?raw)) AS ?definition) WHERE {{
            VALUES ?term {{ {batch} }} VALUES ?p {{ {predicates} }} {schema}
            GRAPH ?g {{
              ?term ?p ?raw .
              FILTER(isLiteral(?raw) && STRLEN(STR(?raw)) > 0)
            }}
          }} GROUP BY ?term ?p
        """,
        ):
            if row.get("definition") is None:
                continue
            term, rank = str(row["term"]), _DEFINITION_PREDICATES.index(str(row["p"]))
            if term not in found or rank < found[term][0]:
                found[term] = (rank, str(row["definition"]))
    return {term: definition for term, (_, definition) in found.items()}


_EXAMPLE_PREDICATES = (
    "http://www.w3.org/2004/02/skos/core#example",
    "http://purl.obolibrary.org/obo/IAO_0000112",
)


def term_examples(store: QueryStore, iris: list[str], schema_uri: str) -> dict[str, list[str]]:
    """``{IRI: [example, ...]}`` for the terms the schema graph gives examples of: their
    ``skos:example`` and IAO's example of usage, sorted. A term without one is left out; a
    failed read gives none."""
    found: dict[str, set[str]] = {}
    schema = values([schema_uri])
    predicates = " ".join(map(sparql_iri, _EXAMPLE_PREDICATES))
    unique = sorted(set(iris))
    for offset in range(0, len(unique), _CATALOG_LABEL_BATCH):
        batch = " ".join(map(sparql_iri, unique[offset : offset + _CATALOG_LABEL_BATCH]))
        for row in _try_rows(
            store,
            f"""
          SELECT DISTINCT ?term (STR(?raw) AS ?example) WHERE {{
            VALUES ?term {{ {batch} }} VALUES ?p {{ {predicates} }} {schema}
            GRAPH ?g {{
              ?term ?p ?raw .
              FILTER(isLiteral(?raw) && STRLEN(STR(?raw)) > 0)
            }}
          }}
        """,
        ):
            if row.get("example") is None:
                continue
            found.setdefault(str(row["term"]), set()).add(str(row["example"]))
    return {term: sorted(examples) for term, examples in found.items()}


def catalog(
    store: QueryStore,
    packs: list[GraphPackData],
    graphs: list[str],
    schema_uri: str,
    *,
    class_counts: dict[str, int] | None = None,
    classes: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Sidebar metadata only; opening an instance view must not require dashboard totals.

    ``class_counts`` (class URI -> instances) lets the caller supply counts from
    per-graph snapshots instead of scanning every selected graph again here.
    ``classes`` (a previous answer's, kept by the caller) skips the store entirely.
    ``complete`` is False when the classes are not to be kept: a label or their hierarchy was not read.
    """
    graph_catalog = {
        g.uri: {
            "uri": g.uri,
            "id": g.id,
            "label": g.label,
            "role_label": pack.role_label,
            "can_write": g.can_write,
        }
        for pack in packs
        for g in pack.graphs
    }
    if not graphs:
        return {
            "graphs": list(graph_catalog.values()),
            "selected_graphs": [],
            "classes": [],
            "complete": True,
        }
    if classes is not None:
        return {
            "graphs": list(graph_catalog.values()),
            "selected_graphs": graphs,
            "classes": classes,
            "complete": True,
        }
    if class_counts is None:
        found = _catalog_class_counts(store, graphs)
    else:
        found = {
            uri: {"uri": uri, "label": local_name(uri), "count": count, "parents": []}
            for uri, count in class_counts.items()
        }
    complete = _enrich_catalog_classes(store, found, graphs, schema_uri)
    return {
        "graphs": list(graph_catalog.values()),
        "selected_graphs": graphs,
        "classes": sorted(found.values(), key=lambda c: (c["label"].lower(), c["uri"])),
        "complete": complete,
    }


# Dashboard metrics a snapshot may fail to compute independently of the others.
SNAPSHOT_METRICS = (
    "predicates",
    "relations",
    "literal_values",
    "instances",
    "named_individuals",
    "labeled_instances",
    "classes",
)
KPI_KEYS = (
    "triples",
    "instances",
    "named_individuals",
    "labeled_instances",
    "classes",
    "predicates",
    "relations",
    "literal_values",
)


def _is_transient(exc: Exception) -> bool:
    """Store outages (connection reset, 502-504) as opposed to data errors.

    A timeout is not transient: the query is too heavy for the store and would
    time out again on the next refresh, so it is remembered like a data error.
    """
    if any("Timeout" in cls.__name__ for cls in type(exc).__mro__):
        return False
    if isinstance(exc, OSError):  # requests' transport errors subclass OSError
        return True
    return getattr(exc, "status_code", None) in (502, 503, 504)


def _snapshot_metric(snapshot: dict[str, Any], metric: str, graph_uri: str, compute: Any) -> None:
    """Store one metric, or record it as unavailable instead of failing the dashboard.

    A store that cannot decode some nodes (e.g. a damaged TDB2 node table) fails
    every query that materialises them, while cheaper counts still succeed.
    """
    try:
        compute()
    except Exception as exc:
        logger.warning("Explorer metric %r unavailable for %s: %s", metric, graph_uri, exc)
        snapshot["unavailable"].append(metric)
        if _is_transient(exc):
            snapshot["transient"].append(metric)


# Types that make a subject a schema construct rather than an instance.
SCHEMA_TYPES = """VALUES ?schemaType { owl:Class rdfs:Class owl:Ontology
 owl:ObjectProperty owl:DatatypeProperty owl:AnnotationProperty rdf:Property
 rdfs:Datatype owl:Restriction owl:Axiom }"""
_SCHEMA_TYPE_URIS = {
    "http://www.w3.org/2002/07/owl#" + name
    for name in (
        "Class",
        "Ontology",
        "ObjectProperty",
        "DatatypeProperty",
        "AnnotationProperty",
        "Restriction",
        "Axiom",
    )
} | {
    "http://www.w3.org/2000/01/rdf-schema#Class",
    "http://www.w3.org/2000/01/rdf-schema#Datatype",
    "http://www.w3.org/1999/02/22-rdf-syntax-ns#Property",
}
RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"


def graph_snapshot(store: QueryStore, graph_uri: str, skip: Iterable[str] = ()) -> dict[str, Any]:
    """Dashboard statistics for one named graph, as JSON-serialisable data.

    Queries are shaped for TDB2 on multi-million-triple graphs: each is an index
    scan with no per-row EXISTS probe. "Instance" keeps the Explorer definition
    (typed IRI with no schema type), computed as ``typed - schema-typed`` since
    the schema-typed side is a cheap index lookup and usually empty.

    Object statistics run per predicate: an unreadable value (e.g. a damaged
    TDB2 node table) then only drops that predicate, listed in
    ``unreadable_predicates``, instead of the whole metric.

    Metrics in ``skip`` are reported unavailable without querying: the caller
    uses it to avoid re-running scans that recently failed or timed out.

    The triple count is the reachability probe: if it fails the store is down and
    the error propagates, so a failed query never masquerades as an empty graph.
    Every other metric is computed by its own query and becomes ``None`` on failure.
    """
    scope = f"GRAPH {sparql_iri(graph_uri)}"
    snapshot: dict[str, Any] = {
        "graph_uri": graph_uri,
        "triples": int(
            rows(store, f"SELECT (COUNT(*) AS ?n) WHERE {{ {scope} {{ ?s ?p ?o }} }}")[0]["n"]
        ),
        **dict.fromkeys(SNAPSHOT_METRICS),
        "unreadable_predicates": [],
        # The graph's composition (#2024): IRI-object triples per predicate and the
        # links between classes. `None` until computed; never a KPI.
        "relation_counts": None,
        "class_links": None,
        # What dates the graph carries (#2028, ``timeline.temporal_inventory``).
        "temporal": None,
        "composition_unavailable": [],
        "unavailable": [],
        # Failed because the store was unreachable, not because of the data.
        "transient": [],
    }
    predicate_counts: dict[str, int] = {}

    def subject_iris(pattern: str) -> set[str]:
        return {
            str(row["s"])
            for row in rows(store, f"SELECT DISTINCT ?s WHERE {{ {scope} {{ {pattern} }} }}")
            if row.get("s") is not None
        }

    def count(pattern: str) -> int:
        return int(
            rows(
                store,
                f"SELECT (COUNT(DISTINCT ?s) AS ?n) WHERE {{ {scope} {{ {pattern} }} }}",
            )[0]["n"]
        )

    def predicates() -> None:
        for row in rows(
            store,
            f"SELECT ?p (COUNT(*) AS ?n) WHERE {{ {scope} {{ ?s ?p ?o }} }} GROUP BY ?p",
        ):
            predicate_counts[str(row["p"])] = int(row["n"])
        snapshot["predicates"] = sorted(predicate_counts)

    def objects() -> None:
        if snapshot["predicates"] is None:
            raise ValueError("predicate list unavailable")
        relations = literal_values = 0
        readable = 0
        relation_counts: dict[str, int] = {}
        for predicate in snapshot["predicates"]:
            if predicate == RDF_TYPE:
                continue  # never a relation; typed objects are IRIs
            try:
                row = rows(
                    store,
                    f"""
          SELECT (SUM(IF(isIRI(?o), 1, 0)) AS ?iris)
            (SUM(IF(isLiteral(?o), 1, 0)) AS ?literals)
          WHERE {{ {scope} {{ ?s {sparql_iri(predicate)} ?o }} }}
        """,
                )[0]
                # An unbound SUM means an expression raised: Jena reports
                # unreadable nodes this way, so it is not a count of zero.
                if row.get("iris") is None or row.get("literals") is None:
                    raise ValueError("object aggregate unbound")
            except Exception as exc:
                if _is_transient(exc):
                    raise
                logger.warning(
                    "Explorer: unreadable objects for %s in %s: %s",
                    predicate,
                    graph_uri,
                    exc,
                )
                snapshot["unreadable_predicates"].append(predicate)
                continue
            readable += 1
            if int(row["iris"]):
                relation_counts[predicate] = int(row["iris"])
            relations += int(row["iris"])
            literal_values += int(row["literals"])
        if not readable and snapshot["unreadable_predicates"]:
            raise ValueError("no predicate has readable objects")
        snapshot["relations"] = relations
        snapshot["literal_values"] = literal_values
        snapshot["relation_counts"] = relation_counts

    def instance_counts() -> None:
        schema_typed = f"{SCHEMA_TYPES} ?s a ?schemaType"
        snapshot["instances"] = count("?s a ?instanceType . FILTER(isIRI(?s))") - count(
            f"{schema_typed} FILTER(isIRI(?s))"
        )
        # The IRIs, not only the count: a selection unions them, so one resource
        # declared in several graphs counts once.
        named = subject_iris("?s a owl:NamedIndividual . FILTER(isIRI(?s))")
        schema_named = subject_iris(
            f"{schema_typed} . ?s a owl:NamedIndividual . FILTER(isIRI(?s))"
        )
        distinct = named - schema_named
        snapshot["named_individuals"] = len(distinct)
        snapshot["named_individual_iris"] = sorted(distinct)

    def labeled() -> None:
        label = "?s rdfs:label ?label . FILTER(isIRI(?s) && isLiteral(?label) && STRLEN(STR(?label)) > 0)"
        snapshot["labeled_instances"] = count(f"{label} FILTER EXISTS {{ ?s a ?anyType }}") - count(
            f"{SCHEMA_TYPES} ?s a ?schemaType . {label}"
        )

    def classes() -> None:
        overlap = {
            str(row["cls"]): int(row["n"])
            for row in rows(
                store,
                f"""
          SELECT ?cls (COUNT(DISTINCT ?s) AS ?n) WHERE {{ {scope} {{
            {SCHEMA_TYPES} ?s a ?schemaType . ?s a ?cls }} }} GROUP BY ?cls
        """,
            )
        }
        counts: dict[str, int] = {}
        for row in rows(
            store,
            f"""
          SELECT ?cls (COUNT(DISTINCT ?s) AS ?n) WHERE {{ {scope} {{
            ?s a ?cls . FILTER(isIRI(?s)) }} }} GROUP BY ?cls
        """,
        ):
            uri = str(row["cls"])
            if (
                row["cls"] is None
                or not uri.startswith(("http://", "https://", "urn:"))
                or uri in _SCHEMA_TYPE_URIS
                or uri == NAMED
            ):
                continue
            n = int(row["n"]) - overlap.get(uri, 0)
            if n > 0:
                counts[uri] = n
        snapshot["classes"] = counts

    def class_links() -> None:
        snapshot["class_links"] = graph_class_links(store, graph_uri)

    def temporal() -> None:
        # ``timeline`` reads through this module: imported when used.
        from naas_abi.apps.nexus.apps.api.app.services.graph import timeline

        snapshot["temporal"] = timeline.temporal_inventory(store, graph_uri, SCHEMA_GRAPH)

    skipped = set(skip)
    for metric, compute, companion in (
        ("predicates", predicates, None),
        ("relations", objects, "literal_values"),
        ("instances", instance_counts, "named_individuals"),
        ("labeled_instances", labeled, None),
        ("classes", classes, None),
    ):
        if metric in skipped:
            snapshot["unavailable"].append(metric)
        else:
            _snapshot_metric(snapshot, metric, graph_uri, compute)
        if companion and metric in snapshot["unavailable"]:
            snapshot["unavailable"].append(companion)
            if metric in snapshot["transient"]:
                snapshot["transient"].append(companion)
    # The composition is a nicety of the Overview: a failure leaves it unknown, never
    # the graph's figures unavailable.
    for part, compute in (("class_links", class_links), ("temporal", temporal)):
        if part in skipped:
            snapshot["composition_unavailable"].append(part)
            continue
        try:
            compute()
        except Exception as exc:
            if _is_transient(exc):
                raise
            logger.warning("Explorer: %s unavailable for %s: %s", part, graph_uri, exc)
            snapshot["composition_unavailable"].append(part)
    return snapshot


# The links between classes a snapshot keeps: the heaviest first.
CLASS_LINK_LIMIT = 500


def graph_class_links(
    store: QueryStore, graph_uri: str, limit: int = CLASS_LINK_LIMIT
) -> list[dict[str, Any]]:
    """The relations of one graph aggregated by the classes of their ends: for each
    (subject class, object class), the IRI-object triples joining them, `rdf:type` and
    schema constructs aside. An individual of several classes counts in each pair, so
    the counts say how strongly two classes are linked, not how many triples there are."""
    found: list[dict[str, Any]] = []
    for row in rows(
        store,
        f"""
      SELECT ?sc ?oc (COUNT(*) AS ?n) WHERE {{ GRAPH {sparql_iri(graph_uri)} {{
        ?s ?p ?o . FILTER(isIRI(?o) && ?p != rdf:type)
        ?s a ?sc . ?o a ?oc .
        FILTER(isIRI(?sc) && isIRI(?oc))
      }} }} GROUP BY ?sc ?oc ORDER BY DESC(?n) ?sc ?oc LIMIT {int(limit) * 2}
    """,
    ):
        source, target = str(row["sc"]), str(row["oc"])
        if {source, target} & (_SCHEMA_TYPE_URIS | {NAMED}):
            continue
        found.append({"source": source, "target": target, "count": int(row["n"])})
        if len(found) >= limit:
            break
    return found


def _graph_kpis(snapshot: dict[str, Any]) -> dict[str, int | None]:
    kpis: dict[str, int | None] = {
        key: snapshot[key]
        for key in ("triples", "instances", "named_individuals", "labeled_instances")
    }
    kpis["relations"] = snapshot["relations"]
    kpis["literal_values"] = snapshot["literal_values"]
    kpis["predicates"] = None if snapshot["predicates"] is None else len(snapshot["predicates"])
    kpis["classes"] = (
        None
        if snapshot["classes"] is None
        else sum(count > 0 for count in snapshot["classes"].values())
    )
    return kpis


def consolidate(
    snapshots: list[dict[str, Any]],
) -> tuple[dict[str, int | None], dict[str, list[str]]]:
    """Combine per-graph snapshots into selection KPIs.

    Predicates, classes and named individuals are distinct across graphs (set
    union). Every other count is a per-graph sum, so an instance present in two
    graphs counts twice. A snapshot without the named-individual IRIs (computed
    before they were kept) still contributes its count.
    Graphs that could not compute a metric are left out of it and listed in the
    returned ``excluded`` map; a metric no graph could compute is ``None``.
    """
    kpis: dict[str, int | None] = {}
    excluded: dict[str, list[str]] = {}
    for key in KPI_KEYS:
        available = [s for s in snapshots if s[key] is not None]
        missing = [s["graph_uri"] for s in snapshots if s[key] is None]
        if missing:
            excluded[key] = missing
        if not available and snapshots:
            kpis[key] = None
        elif key == "predicates":
            kpis[key] = len({p for s in available for p in s["predicates"]})
        elif key == "classes":
            kpis[key] = len({uri for s in available for uri, n in s["classes"].items() if n > 0})
        elif key == "named_individuals":
            iris = [s.get("named_individual_iris") for s in available]
            if all(isinstance(item, list) for item in iris):
                kpis[key] = len({uri for item in iris for uri in item})
            else:
                kpis[key] = sum(s[key] for s in available)
        else:
            kpis[key] = sum(s[key] for s in available)
    return kpis, excluded


def snapshot_class_counts(snapshots: list[dict[str, Any]]) -> dict[str, int]:
    """Per-graph class instance counts, summed across snapshots."""
    counts: dict[str, int] = {}
    for item in snapshots:
        for uri, count in (item["classes"] or {}).items():
            counts[uri] = counts.get(uri, 0) + count
    return counts


# Returns ``None`` while a graph's snapshot is still being computed elsewhere.
SnapshotFn = Callable[[QueryStore, str], dict[str, Any] | None]


def overview(
    store: QueryStore,
    packs: list[GraphPackData],
    graphs: list[str],
    schema_uri: str,
    *,
    snapshot: SnapshotFn = graph_snapshot,
    max_workers: int = 1,
) -> dict[str, Any]:
    """Dashboard for the selected graphs, consolidated from one snapshot per graph.

    ``snapshot`` lets the service serve cached per-graph snapshots; it may return
    ``None`` for a graph still being computed, which is listed in ``pending`` and
    makes every consolidated KPI ``None`` until it lands. ``max_workers`` computes
    snapshots concurrently. ``schema_uri`` is kept for API symmetry.
    """
    _ = schema_uri
    graph_catalog = {
        g.uri: {
            "uri": g.uri,
            "id": g.id,
            "label": g.label,
            "role_label": pack.role_label,
            "can_write": g.can_write,
            "updated_at": g.updated_at,
            "description": g.description,
        }
        for pack in packs
        for g in pack.graphs
    }
    zero = dict.fromkeys(KPI_KEYS, 0)
    if not graphs:
        return {
            "graphs": list(graph_catalog.values()),
            "selected_graphs": [],
            "kpis": zero,
            "classes": [],
            "graph_metrics": [{**meta, **zero} for meta in graph_catalog.values()],
            "unavailable": [],
            "excluded": {},
            "unreadable_predicates": {},
            "pending": [],
        }
    if max_workers > 1 and len(graphs) > 1:
        with ThreadPoolExecutor(
            max_workers=min(max_workers, len(graphs)),
            thread_name_prefix="explorer-snapshot",
        ) as pool:
            # Each snapshot reads as the caller (a context is entered by one thread at a time).
            contexts = [contextvars.copy_context() for _ in graphs]
            results = list(
                pool.map(
                    lambda job: job[0].run(snapshot, store, job[1]),
                    zip(contexts, graphs, strict=True),
                )
            )
    else:
        results = [snapshot(store, uri) for uri in graphs]
    pending = [uri for uri, item in zip(graphs, results, strict=True) if item is None]
    snapshots = [item for item in results if item is not None]
    class_counts = snapshot_class_counts(snapshots)
    kpis, excluded = consolidate(snapshots)
    # Totals cover the graphs that are ready; pending ones are listed as excluded
    # until their snapshot lands, so values show up as soon as any graph is done.
    if pending:
        excluded = {key: excluded.get(key, []) + pending for key in KPI_KEYS}
    return {
        "graphs": list(graph_catalog.values()),
        "selected_graphs": graphs,
        "kpis": kpis if snapshots else dict.fromkeys(KPI_KEYS),
        # Metric -> graph URIs left out of that consolidated KPI.
        "excluded": excluded,
        # Graph URI -> predicates whose objects could not be read; relations and
        # literal values of that graph are counted without them.
        "unreadable_predicates": {
            item["graph_uri"]: item["unreadable_predicates"]
            for item in snapshots
            if item.get("unreadable_predicates")
        },
        "classes": sorted(
            (
                {"uri": uri, "label": local_name(uri), "count": count, "parents": []}
                for uri, count in class_counts.items()
            ),
            key=lambda c: (c["label"].lower(), c["uri"]),
        ),
        "graph_metrics": [
            {
                **graph_catalog[uri],
                **_graph_kpis(item),
                "unavailable": item["unavailable"],
                "computed_at": item.get("computed_at"),
            }
            if item is not None
            else {
                **graph_catalog[uri],
                **dict.fromkeys(KPI_KEYS),
                "unavailable": [],
                "computed_at": None,
                "pending": True,
            }
            for uri, item in zip(graphs, results, strict=True)
        ],
        "unavailable": sorted({m for item in snapshots for m in item["unavailable"]}),
        "pending": pending,
        **composition(snapshots),
    }


# What the Overview's composition lists of the relation types.
RELATION_TYPE_LIMIT = 50


def composition(snapshots: list[dict[str, Any]]) -> dict[str, Any]:
    """The selection's composition from its snapshots (#2024): relation types (IRI-object
    triples per predicate, summed), the links between classes (summed per pair) and the
    dates (#2028). `None` when no snapshot has computed it yet (one taken before it existed)."""
    from naas_abi.apps.nexus.apps.api.app.services.graph.timeline import merge_inventories

    counted = [s["relation_counts"] for s in snapshots if s.get("relation_counts") is not None]
    linked = [s["class_links"] for s in snapshots if s.get("class_links") is not None]
    predicates: dict[str, int] = {}
    for item in counted:
        for uri, count in item.items():
            predicates[uri] = predicates.get(uri, 0) + int(count)
    pairs: dict[tuple[str, str], int] = {}
    for links in linked:
        for link in links:
            key = (link["source"], link["target"])
            pairs[key] = pairs.get(key, 0) + int(link["count"])
    return {
        "relation_types": [
            {"uri": uri, "label": local_name(uri), "count": count}
            for uri, count in sorted(predicates.items(), key=lambda item: (-item[1], item[0]))[
                :RELATION_TYPE_LIMIT
            ]
        ]
        if counted
        else None,
        "class_links": [
            {"source": source, "target": target, "count": count}
            for (source, target), count in sorted(
                pairs.items(), key=lambda item: (-item[1], item[0])
            )[:CLASS_LINK_LIMIT]
        ]
        if linked
        else None,
        "temporal": merge_inventories(snapshots),
    }


def with_owners(
    result: dict[str, Any], owners: Mapping[str, str], names: Mapping[str, str]
) -> dict[str, Any]:
    """The overview with each graph's owner workspace (where IAM placed it) and its name.

    ``owners`` maps a graph IRI to its workspace id, ``names`` a workspace id to its
    name; a graph placed nowhere has neither, an unknown workspace keeps its id only.
    """

    def owned(entry: dict[str, Any]) -> dict[str, Any]:
        owner = owners.get(entry["uri"])
        return {
            **entry,
            "owner_workspace_id": owner,
            "owner_workspace_name": names.get(owner) if owner else None,
        }

    return {
        **result,
        "graphs": [owned(g) for g in result.get("graphs", [])],
        "graph_metrics": [owned(g) for g in result.get("graph_metrics", [])],
    }


def catalog_update_dates(store: QueryStore, catalog_graph: str, graph_class: str) -> dict[str, str]:
    """``{graph IRI: last change}`` from the catalog: ``dcterms:modified``, else ``created``.

    A nicety for the graphs' list: a failed read leaves every date unknown.
    """
    query = f"""
    PREFIX dcterms: <http://purl.org/dc/terms/>
    SELECT ?g ?date ?kind WHERE {{
      GRAPH {sparql_iri(catalog_graph)} {{
        ?g a {sparql_iri(graph_class)} .
        {{ ?g dcterms:modified ?date . BIND("m" AS ?kind) }}
        UNION {{ ?g dcterms:created ?date . BIND("c" AS ?kind) }}
      }}
    }}
    """
    found: dict[str, dict[str, str]] = {}
    for row in _try_rows(store, query):
        if row.get("g") is None or row.get("date") is None:
            continue
        kinds = found.setdefault(str(row["g"]), {})
        kind, date = str(row["kind"]), str(row["date"])
        kinds[kind] = max(kinds.get(kind, date), date)
    dates = {graph: kinds.get("m") or kinds["c"] for graph, kinds in found.items()}
    return dates


def _instance_class_filter(class_uris: list[str]) -> str:
    if not class_uris:
        return ""
    return "VALUES ?instanceType { " + " ".join(map(sparql_iri, class_uris)) + " }"


def _instance_search_filter(search: str) -> str:
    if not search.strip():
        return ""
    needle = sparql_string_literal(search.strip().lower())
    return f"""FILTER(CONTAINS(LCASE(STR(?s)), {needle}) ||
      EXISTS {{ ?s rdfs:label ?searchLabel .
                FILTER(CONTAINS(LCASE(STR(?searchLabel)), {needle})) }})"""


# A page of individuals is A-Z, as the term index's, those named by a date (instants) after the
# others, then IAM's permissions (hundreds in a graph of who may do what). The labels are
# joined outside the selection: inside it, 100,000 individuals took over a minute instead of
# half a second.
_NAME = "(MIN(LCASE(COALESCE(STR(?label), STR(?s)))) AS ?name)"
_LABEL = '?s rdfs:label ?label . FILTER(STR(?label) != "")'


def _last(graphs: Iterable[str]) -> str:
    """What sends individuals to the end of a page. Only the platform's graphs hold
    permissions: a large graph is not sorted by them for nothing."""
    dated = 'REGEX(?name, "^[0-9]{4}-[0-9]{2}-[0-9]{2}")'
    return f"{sparql_is_permission('?s')} {dated}" if any(map(is_platform_graph, graphs)) else dated


def _instance_pairs_one_graph(
    store: QueryStore,
    graph_uri: str,
    class_uris: list[str],
    search: str,
    *,
    limit: int,
    offset: int,
    predicate: str = "",
    instance_uris: list[str] | None = None,
) -> list[tuple[str, str]]:
    class_filter = _instance_class_filter(class_uris)
    search_filter = _instance_search_filter(search)
    # Individuals picked by IRI (several, from a composition bar's dialog).
    if instance_uris:
        picked = " ".join(map(sparql_iri, instance_uris))
        class_filter = f"VALUES ?s {{ {picked} }} {class_filter}"
    # A relationship of the composition: the individuals it links from (IRI objects).
    if predicate:
        search_filter += (
            f" FILTER EXISTS {{ ?s {sparql_iri(predicate)} ?linked . FILTER(isIRI(?linked)) }}"
        )
    batch = rows(
        store,
        f"""
      SELECT ?s {_NAME} WHERE {{
        {{ SELECT DISTINCT ?s WHERE {{
          GRAPH {sparql_iri(graph_uri)} {{
            {class_filter} {INSTANCE} {search_filter}
          }}
        }} }}
        OPTIONAL {{ GRAPH {sparql_iri(graph_uri)} {{ {_LABEL} }} }}
      }} GROUP BY ?s ORDER BY {_last([graph_uri])} ?name ?s LIMIT {limit} OFFSET {offset}
    """,
    )
    return [(graph_uri, str(row["s"])) for row in batch]


def _instance_page_pairs(
    store: QueryStore,
    graphs: list[str],
    class_uris: list[str],
    search: str,
    offset: int,
    limit: int,
    predicate: str = "",
    instance_uris: list[str] | None = None,
) -> tuple[list[tuple[str, str]], bool]:
    need = limit + 1
    if len(graphs) == 1:
        pairs = _instance_pairs_one_graph(
            store,
            graphs[0],
            class_uris,
            search,
            limit=need,
            offset=offset,
            predicate=predicate,
            instance_uris=instance_uris,
        )
        return pairs[:limit], len(pairs) > limit
    # Several graphs in one read (``VALUES ?g``), sorted and paged by the store: a read
    # per graph took minutes over the 200 graphs of a workspace.
    class_filter = _instance_class_filter(class_uris)
    search_filter = _instance_search_filter(search)
    if instance_uris:
        picked = " ".join(map(sparql_iri, instance_uris))
        class_filter = f"VALUES ?s {{ {picked} }} {class_filter}"
    if predicate:
        search_filter += (
            f" FILTER EXISTS {{ ?s {sparql_iri(predicate)} ?linked . FILTER(isIRI(?linked)) }}"
        )
    named = " ".join(map(sparql_iri, graphs))
    batch = rows(
        store,
        f"""
      SELECT ?g ?s {_NAME} WHERE {{
        {{ SELECT DISTINCT ?g ?s WHERE {{
          VALUES ?g {{ {named} }}
          GRAPH ?g {{
            {class_filter} {INSTANCE} {search_filter}
          }}
        }} }}
        OPTIONAL {{ GRAPH ?g {{ {_LABEL} }} }}
      }} GROUP BY ?g ?s ORDER BY {_last(graphs)} ?name ?s ?g LIMIT {need} OFFSET {offset}
    """,
    )
    pairs = [(str(row["g"]), str(row["s"])) for row in batch]
    return pairs[:limit], len(pairs) > limit


def instances(
    store: QueryStore,
    graphs: list[str],
    class_uris: list[str],
    search: str,
    offset: int,
    limit: int,
    schema_uri: str,
    *,
    include_counts: bool = True,
    predicate: str = "",
    instance_uris: list[str] | None = None,
    page: tuple[list[tuple[str, str]], bool] | None = None,
) -> dict[str, Any]:
    """One page of the individuals of `graphs`, narrowed to `class_uris`, a `search` and,
    with `predicate`, to those it links to another IRI (a relationship's subjects).
    ``page``: the page's (graph, individual) pairs and whether more follow, found
    elsewhere (the term index): only their details are read here."""
    if not graphs:
        return {"items": [], "has_more": False}
    page_pairs, has_more = page or _instance_page_pairs(
        store, graphs, class_uris, search, offset, limit, predicate, instance_uris
    )
    if not page_pairs:
        return {"items": [], "has_more": has_more}
    page = [{"g": g, "s": s} for g, s in page_pairs]
    pairs = (
        "VALUES (?g ?s) { "
        + " ".join(f"({sparql_iri(str(r['g']))} {sparql_iri(str(r['s']))})" for r in page)
        + " }"
    )
    items: dict[tuple[str, str], dict[str, Any]] = {
        (str(r["g"]), str(r["s"])): {
            "uri": str(r["s"]),
            "graph_uri": str(r["g"]),
            "label": "",
            "class_uri": "",
            "class_label": "",
            "properties": {},
            "domain_relations_count": 0,
            "range_relations_count": 0,
            "properties_count": 0,
        }
        for r in page
    }
    types: dict[tuple[str, str], set[str]] = {}
    # Seeds already passed the instance predicate. Separate types and labels so
    # OPTIONAL joins cannot multiply every type/label row before VALUES is applied.
    for row in rows(
        store,
        f"""
      SELECT ?g ?s ?type ?label ?image WHERE {{
        {pairs} GRAPH ?g {{
          {{ ?s a ?type . FILTER(isIRI(?type)) }}
          UNION {{ ?s rdfs:label ?label . FILTER(isLiteral(?label)) }}
          UNION {IMAGE_PATTERN}
        }}
      }}
    """,
    ):
        key = str(row["g"]), str(row["s"])
        if row.get("image"):
            image = str(row["image"])
            items[key]["image"] = min(items[key].get("image") or image, image)
        if row.get("type"):
            types.setdefault(key, set()).add(str(row["type"]))
        if row.get("label"):
            label = str(row["label"])
            if not items[key]["label"] or label < items[key]["label"]:
                items[key]["label"] = label
    for key, item in items.items():
        candidates = types.get(key, set()) - {NAMED}
        preferred = candidates & set(class_uris)
        item["class_uri"] = min(preferred or candidates or {NAMED})
        item["class_label"] = local_name(item["class_uri"])
    class_values = " ".join(map(sparql_iri, sorted({i["class_uri"] for i in items.values()})))
    for row in _try_rows(
        store,
        f"""
      SELECT ?cls (MIN(STR(?rawLabel)) AS ?label) WHERE {{
        VALUES ?cls {{ {class_values} }} {values(sorted(set(graphs + [schema_uri])))}
        GRAPH ?g {{ ?cls rdfs:label ?rawLabel . FILTER(isLiteral(?rawLabel)) }}
      }} GROUP BY ?cls
    """,
    ):
        for item in items.values():
            if item["class_uri"] == str(row["cls"]):
                item["class_label"] = str(row["label"])
    if include_counts:
        for row in rows(
            store,
            f"""
          SELECT ?g ?s (SUM(IF(isIRI(?o) && ?p != rdf:type, 1, 0)) AS ?outgoing)
          WHERE {{ {pairs} GRAPH ?g {{ ?s ?p ?o }} }} GROUP BY ?g ?s
        """,
        ):
            item = items[str(row["g"]), str(row["s"])]
            item["domain_relations_count"] = int(row["outgoing"])
        for row in rows(
            store,
            f"""
          SELECT ?g ?s (COUNT(DISTINCT ?p) AS ?properties)
          WHERE {{ {pairs} GRAPH ?g {{ ?s ?p ?o . FILTER(isLiteral(?o)) }} }} GROUP BY ?g ?s
        """,
        ):
            items[str(row["g"]), str(row["s"])]["properties_count"] = int(row["properties"])
        for row in rows(
            store,
            f"""
          SELECT ?g ?s (COUNT(*) AS ?incoming)
          WHERE {{ {pairs} GRAPH ?g {{ ?other ?p ?s . FILTER(?p != rdf:type) }} }} GROUP BY ?g ?s
        """,
        ):
            items[str(row["g"]), str(row["s"])]["range_relations_count"] = int(row["incoming"])
    return {"items": list(items.values()), "has_more": has_more}


# The links a page reads of its individuals, to choose the ones it draws.
_LINKS_READ = 2_000


def _links_to_draw(
    links: list[dict[str, Any]], listed: set[tuple[str, str]], limit: int
) -> list[dict[str, Any]]:
    """``limit`` of the links of the individuals ``listed``, when they have more: first those
    that hold them in one piece, through what most of them share; then of each property in
    turn, so that one with hundreds of links hides no other."""
    if len(links) <= limit:
        return links
    ends = [((str(r["g"]), str(r["s"])), (str(r["g"]), str(r["o"]))) for r in links]
    links_of = Counter(end for pair in ends for end in pair)

    def shared(link: int) -> int:
        """How many links meet at its end the page does not list; the most if it lists both."""
        return min((links_of[end] for end in ends[link] if end not in listed), default=len(links))

    joined: dict[tuple[str, str], tuple[str, str]] = {}

    def piece(end: tuple[str, str]) -> tuple[str, str]:
        while end in joined:
            end = joined[end]
        return end

    kept: list[int] = []
    others: list[int] = []
    for link in sorted(range(len(links)), key=shared, reverse=True):
        source, target = map(piece, ends[link])
        if source == target or shared(link) == 1:
            others.append(link)
        else:
            joined[source] = target
            kept.append(link)
    seen: Counter[str] = Counter()
    turns: list[tuple[int, int]] = []
    for link in sorted(others):
        prop = str(links[link]["p"])
        seen[prop] += 1
        turns.append((seen[prop], link))
    kept += [link for _turn, link in sorted(turns)]
    return [links[link] for link in sorted(kept[:limit])]


def network(
    store: QueryStore,
    graphs: list[str],
    class_uris: list[str],
    search: str,
    offset: int,
    limit: int,
    schema_uri: str,
    relation_limit: int = 200,
    instance_uris: list[str] | None = None,
) -> dict[str, Any]:
    """One page of instances and their immediate relationships, retaining graph provenance."""
    page = instances(
        store,
        graphs,
        class_uris,
        search,
        offset,
        limit,
        schema_uri,
        include_counts=False,
        instance_uris=instance_uris,
    )
    if not (class_uris or search.strip() or instance_uris):
        # Opened on the whole graph: who and where, not the first permissions of hundreds.
        # They come last, so nothing else is left after them.
        others = [item for item in page["items"] if not is_permission(item["uri"])]
        whole = len(others) == len(page["items"])
        page = {"items": others, "has_more": page["has_more"] and whole}
    result = {**page, "neighbors": [], "relations": [], "relations_truncated": False}
    if not page["items"]:
        return result
    seeds = (
        "VALUES (?g ?seed) { "
        + " ".join(
            f"({sparql_iri(item['graph_uri'])} {sparql_iri(item['uri'])})" for item in page["items"]
        )
        + " }"
    )
    # A permission the page does not list is left to whoever expands what it links to: a role
    # has hundreds, which would hide who bears it.
    drawn = "" if instance_uris else f"FILTER(!{sparql_is_permission('?other')})"
    relations = rows(
        store,
        f"""
        SELECT DISTINCT ?g ?s ?p ?o WHERE {{
            {seeds}
            GRAPH ?g {{
                {{ ?seed ?p ?o . BIND(?seed AS ?s) BIND(?o AS ?other) }}
                UNION {{ ?s ?p ?seed . BIND(?seed AS ?o) BIND(?s AS ?other) }}
                FILTER(isIRI(?s) && isIRI(?o) && ?p != rdf:type)
                {drawn}
                # Between instances: a graph may define the classes its instances name.
                FILTER NOT EXISTS {{ ?s a owl:Class }}
                FILTER NOT EXISTS {{ ?o a owl:Class }}
            }}
        }} ORDER BY ?g ?s ?p ?o LIMIT {max(relation_limit, _LINKS_READ) + 1}
    """,
    )
    seed_keys = {(item["graph_uri"], item["uri"]) for item in page["items"]}
    result["relations_truncated"] = len(relations) > relation_limit
    relations = _links_to_draw(relations, seed_keys, relation_limit)
    neighbors = {
        (str(row["g"]), str(row[side])) for row in relations for side in ("s", "o")
    } - seed_keys
    resources = describe_resources(store, sorted(neighbors))
    names = term_labels(
        store,
        {str(row["p"]) for row in relations} | _classes_of(resources),
        graphs,
        schema_uri,
    )
    result["neighbors"] = _with_class_labels(resources, names)
    result["relations"] = [
        {
            "graph_uri": str(row["g"]),
            "source": str(row["s"]),
            "target": str(row["o"]),
            "predicate": str(row["p"]),
            "label": names.get(str(row["p"]), local_name(str(row["p"]))),
        }
        for row in relations
    ]
    return result


def describe_resources(
    store: QueryStore, keys: Iterable[tuple[str, str]]
) -> dict[tuple[str, str], dict[str, str]]:
    """`(graph, IRI)` -> the resource as a page lists it: its label (the smallest, else its
    local name) and its class (the smallest typed IRI other than `owl:NamedIndividual`),
    each read in that graph only."""
    resources: dict[tuple[str, str], dict[str, str]] = {
        (graph, uri): {
            "graph_uri": graph,
            "uri": uri,
            "label": local_name(uri),
            "class_uri": "",
            "class_label": "",
        }
        for graph, uri in keys
    }
    if not resources:
        return resources
    pairs = (
        "VALUES (?g ?s) { "
        + " ".join(f"({sparql_iri(g)} {sparql_iri(s)})" for g, s in resources)
        + " }"
    )
    labels: dict[tuple[str, str], str] = {}
    for row in rows(
        store,
        f"""
        SELECT ?g ?s ?label ?type ?image WHERE {{ {pairs} GRAPH ?g {{
            {{ ?s rdfs:label ?label . FILTER(isLiteral(?label) && STRLEN(STR(?label)) > 0) }}
            UNION {{ ?s a ?type . FILTER(isIRI(?type) && ?type != owl:NamedIndividual) }}
            UNION {IMAGE_PATTERN}
        }} }}
    """,
    ):
        key = str(row["g"]), str(row["s"])
        item = resources[key]
        if row.get("image"):
            image = str(row["image"])
            item["image"] = min(item.get("image") or image, image)
        if row.get("label"):
            label = str(row["label"])
            labels[key] = min(labels.get(key, label), label)
            item["label"] = labels[key]
        if row.get("type"):
            kind = str(row["type"])
            item["class_uri"] = min(item["class_uri"] or kind, kind)
            item["class_label"] = local_name(item["class_uri"])
    return resources


def _classes_of(resources: dict[tuple[str, str], dict[str, str]]) -> set[str]:
    return {item["class_uri"] for item in resources.values() if item["class_uri"]}


def _with_class_labels(
    resources: dict[tuple[str, str], dict[str, str]], names: dict[str, str]
) -> list[dict[str, str]]:
    """The described ``resources``, their class named as a page of instances names it."""
    for item in resources.values():
        item["class_label"] = names.get(item["class_uri"], item["class_label"])
    return list(resources.values())


def term_labels(
    store: QueryStore, terms: Iterable[str], graphs: list[str], schema_uri: str
) -> dict[str, str]:
    """The `rdfs:label` of each predicate or class found in the graphs or the schema graph."""
    wanted = sorted(set(terms))
    if not wanted:
        return {}
    return {
        str(row["p"]): str(row["label"])
        for row in rows(
            store,
            f"""
            SELECT ?p (MIN(STR(?rawLabel)) AS ?label) WHERE {{
                VALUES ?p {{ {" ".join(map(sparql_iri, wanted))} }}
                {values(sorted(set(graphs + [schema_uri])))}
                GRAPH ?g {{ ?p rdfs:label ?rawLabel }}
            }} GROUP BY ?p
        """,
        )
    }


NEIGHBOR_DIRECTIONS = ("any", "out", "in")


def neighbors(
    store: QueryStore,
    graphs: list[str],
    instance_uri: str,
    schema_uri: str,
    *,
    direction: str = "any",
    predicate: str = "",
    offset: int = 0,
    limit: int = 50,
) -> dict[str, Any]:
    """One page of an individual's direct neighbours in `graphs` (the caller's readable
    ones), with its distribution first: how many neighbours each (direction, predicate)
    reaches, so a hub of thousands of links shows its groups before any of them (#2025).

    The page follows `direction` (`out`: the individual is the subject; `in`: the
    object) and `predicate`, ordered by direction, predicate and IRI; each neighbour is
    described in one graph that holds the link (its provenance). `rdf:type` and literal
    objects are not relations."""
    if direction not in NEIGHBOR_DIRECTIONS:
        raise GraphQuerySpecError(f"Unknown direction: {direction}")
    result: dict[str, Any] = {
        "uri": instance_uri,
        "distribution": [],
        "items": [],
        "relations": [],
        "total": 0,
        "has_more": False,
    }
    if not graphs:
        return result
    node = sparql_iri(instance_uri)
    out_side = f'{{ {node} ?p ?other . BIND("out" AS ?dir) }}'
    in_side = f'{{ ?other ?p {node} . BIND("in" AS ?dir) }}'

    def body(sides: list[str], extra: str = "") -> str:
        return f"""{values(graphs)} GRAPH ?g {{
            {" UNION ".join(sides)}
            FILTER(isIRI(?other) && ?p != rdf:type) {extra}
        }}"""

    distribution = rows(
        store,
        f"""
        SELECT ?dir ?p (COUNT(DISTINCT ?other) AS ?n) WHERE {{ {body([out_side, in_side])} }}
        GROUP BY ?dir ?p ORDER BY DESC(?n) ?dir ?p
    """,
    )
    sides = (
        [out_side]
        if direction == "out"
        else [in_side]
        if direction == "in"
        else [out_side, in_side]
    )
    narrow = f"FILTER(?p = {sparql_iri(predicate)})" if predicate else ""
    page = rows(
        store,
        f"""
        SELECT ?dir ?p ?other (MIN(STR(?g)) AS ?graph) WHERE {{ {body(sides, narrow)} }}
        GROUP BY ?dir ?p ?other ORDER BY ?dir ?p ?other
        LIMIT {int(limit) + 1} OFFSET {int(offset)}
    """,
    )
    result["has_more"] = len(page) > limit
    page = page[:limit]
    described = describe_resources(
        store, sorted({(str(row["graph"]), str(row["other"])) for row in page})
    )
    names = term_labels(
        store,
        {str(row["p"]) for row in distribution}
        | {str(row["p"]) for row in page}
        | _classes_of(described),
        graphs,
        schema_uri,
    )
    _with_class_labels(described, names)
    result["distribution"] = [
        {
            "direction": str(row["dir"]),
            "predicate": str(row["p"]),
            "label": names.get(str(row["p"]), local_name(str(row["p"]))),
            "count": int(row["n"]),
        }
        for row in distribution
    ]
    result["total"] = sum(
        item["count"]
        for item in result["distribution"]
        if (direction == "any" or item["direction"] == direction)
        and (not predicate or item["predicate"] == predicate)
    )
    seen: set[str] = set()
    for row in page:
        other, graph, kind = str(row["other"]), str(row["graph"]), str(row["p"])
        if other not in seen:
            seen.add(other)
            result["items"].append(described[(graph, other)])
        outgoing = str(row["dir"]) == "out"
        result["relations"].append(
            {
                "graph_uri": graph,
                "source": instance_uri if outgoing else other,
                "target": other if outgoing else instance_uri,
                "predicate": kind,
                "label": names.get(kind, local_name(kind)),
                "direction": str(row["dir"]),
            }
        )
    return result
